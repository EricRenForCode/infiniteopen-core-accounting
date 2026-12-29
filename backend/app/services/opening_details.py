"""Cutover lots are stored once, separate from monthly balance snapshots."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.period import AccountBalance, OpeningDetail, Period
from app.schemas.period import OpeningBalancesResponse, OpeningBalancesUpdate, OpeningDetailRow
from app.services.voucher_validation import AUXILIARIES


def references(detail: OpeningDetail) -> dict[str, UUID]:
    return {
        kind: ref for kind, (attr, _) in AUXILIARIES.items()
        if (ref := getattr(detail, attr + "_id")) is not None
    }


async def detail_rows(
    db: AsyncSession, period_id: UUID,
) -> tuple[dict[UUID, list[OpeningDetailRow]], dict[UUID, dict[UUID, str]]]:
    rows = defaultdict(list)
    used = set()
    for detail in await db.scalars(
        select(OpeningDetail).where(OpeningDetail.period_id == period_id)
        .order_by(OpeningDetail.account_id, OpeningDetail.line_no)
        .execution_options(populate_existing=True)
    ):
        refs = references(detail)
        used.update(refs)
        rows[detail.account_id].append(OpeningDetailRow(
            original_date=detail.original_date, quantity=detail.quantity,
            opening_debit=max(detail.amount, Decimal("0")),
            opening_credit=max(-detail.amount, Decimal("0")),
            auxiliaries=refs,
        ))
    # A report reader can identify the referenced parties, including disabled
    # archives, without being granted access to the whole archive directory.
    labels = defaultdict(dict)
    for kind in used:
        attr, model = AUXILIARIES[kind]
        linked = await db.execute(
            select(OpeningDetail.account_id, model.id, model.code, model.name, model.is_enabled)
            .join(model, model.id == getattr(OpeningDetail, attr + "_id"))
            .where(OpeningDetail.period_id == period_id).distinct()
        )
        for account_id, uid, code, name, enabled in linked:
            label = f"{code} - {name}" if code else name
            labels[account_id][uid] = label if enabled else f"{label}（已停用）"
    return rows, labels


async def unallocated_accounts(
    db: AsyncSession, as_of: date, account_id: UUID | None = None,
) -> list[Account]:
    """Only the first period can have missing lots. Later openings are roll-forwards."""
    first = select(Period.id).order_by(Period.year, Period.month).limit(1).scalar_subquery()
    query = (
        select(Account)
        .join(AccountBalance, AccountBalance.account_id == Account.id)
        .join(Period, Period.id == AccountBalance.period_id)
        .where(
            AccountBalance.period_id == first,
            Period.year * 12 + Period.month <= as_of.year * 12 + as_of.month,
            AccountBalance.opening_debit != AccountBalance.opening_credit,
            ~exists().where(
                OpeningDetail.period_id == AccountBalance.period_id,
                OpeningDetail.account_id == Account.id,
            ),
        ).order_by(Account.code)
    )
    if account_id:
        query = query.where(Account.id == account_id)
    return [a for a in await db.scalars(query) if a.aux_types or a.is_quantity]


async def replace_details(
    db: AsyncSession, period: Period, view: OpeningBalancesResponse, body: OpeningBalancesUpdate,
) -> None:
    """Validate all lots and archive references before replacing anything."""
    accounts = {row.account_id: row for row in view.rows}
    proposed = {entry.account_id: entry.details for entry in body.entries if entry.details}
    original = {row.account_id: row.details for row in view.rows if row.details}
    if original.keys() - proposed.keys() and not body.confirm_clear_details:
        raise HTTPException(409, "本次保存会清空已有期初明细，请核对并确认清空")

    start = date(period.year, period.month, 1)
    needed = defaultdict(set)
    changed = {key for key in proposed.keys() | original.keys() if proposed.get(key) != original.get(key)}
    new_lots = []
    for entry in body.entries:
        account = accounts[entry.account_id]
        dimensions = set(account.aux_types)
        if not dimensions and not account.is_quantity:
            if entry.details:
                raise HTTPException(400, f"科目 {account.code} 未启用辅助或数量核算，无需期初明细")
            continue
        net = Decimal("0")
        for index, row in enumerate(entry.details, 1):
            prefix = f"科目 {account.code} 期初明细第 {index} 行"
            if bool(row.opening_debit) == bool(row.opening_credit):
                raise HTTPException(400, f"{prefix} 必须且只能填写一方金额")
            if row.auxiliaries.keys() != dimensions or not dimensions <= AUXILIARIES.keys():
                raise HTTPException(400, f"{prefix} 辅助核算类型与科目设置不一致")
            if dimensions and not row.original_date:
                raise HTTPException(400, f"{prefix} 缺少原始业务日期")
            if row.original_date and row.original_date >= start:
                raise HTTPException(400, f"{prefix} 原始业务日期必须早于 {start}")
            if account.is_quantity != (row.quantity is not None):
                raise HTTPException(400, f"{prefix} 数量与科目数量核算设置不一致")
            amount = row.opening_debit - row.opening_credit
            net += amount
            for kind, ref in row.auxiliaries.items():
                needed[kind].add(ref)
            if entry.account_id in changed:
                new_lots.append(OpeningDetail(
                    period_id=period.id, account_id=entry.account_id, line_no=index,
                    original_date=row.original_date, amount=amount, quantity=row.quantity,
                    **{AUXILIARIES[k][0] + "_id": v for k, v in row.auxiliaries.items()},
                ))
        if net != entry.opening_debit - entry.opening_credit:
            raise HTTPException(400, f"科目 {account.code} 请补齐期初明细，明细净额必须等于科目期初余额")

    for kind, (_, model) in AUXILIARIES.items():
        if kind in needed:
            enabled = set(await db.scalars(
                select(model.id).where(model.id.in_(needed[kind]), model.is_enabled.is_(True))
                .order_by(model.id).with_for_update(read=True)
            ))
            if enabled != needed[kind]:
                raise HTTPException(400, f"期初明细中的{kind}档案不存在或已停用")
    if changed:
        # ORM deletes retain audit history. Release the line numbers before inserting.
        for lot in await db.scalars(select(OpeningDetail).where(
            OpeningDetail.period_id == period.id, OpeningDetail.account_id.in_(changed),
        )):
            await db.delete(lot)
        await db.flush()
        db.add_all(new_lots)
