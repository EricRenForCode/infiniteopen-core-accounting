"""Cashier statements are evidence of movements, independent of ledger posting."""

from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppException
from app.models.account import Account
from app.models.cashier import BankJournal, CashJournal
from app.models.period import Period
from app.models.voucher import Voucher, VoucherEntry
from app.schemas.cashier import BankJournalImportRow, BankJournalRow, CashJournalRow, JournalEntryInput

Journal = CashJournal | BankJournal


async def _resolve_links(
    db: AsyncSession, period_id: UUID, account_id: UUID,
    rows: Sequence[JournalEntryInput], existing: Sequence[Journal],
) -> list[tuple[UUID | None, str | None]]:
    """Each explicit link needs an unclaimed entry on the same side and account."""
    ids = {row.voucher_id for row in rows if row.voucher_id}
    numbers = {row.voucher_no for row in rows if row.voucher_no}
    if not ids and not numbers:
        return [(None, None)] * len(rows)

    entries = await db.execute(
        select(Voucher.id, Voucher.voucher_no, VoucherEntry.debit_amount, VoucherEntry.credit_amount)
        .join(VoucherEntry, VoucherEntry.voucher_id == Voucher.id)
        .where(
            Voucher.period_id == period_id, Voucher.in_ledger(),
            VoucherEntry.account_id == account_id,
            or_(Voucher.id.in_(ids), Voucher.voucher_no.in_(numbers)),
        )
    )
    by_id, by_no = {}, {}
    available = Counter()
    for voucher_id, number, debit, credit in entries:
        by_id[voucher_id] = number
        by_no[number] = voucher_id
        available[voucher_id, debit, credit] += 1
    for entry in existing:
        if entry.voucher_id:
            available[entry.voucher_id, entry.debit, entry.credit] -= 1

    links = []
    for index, row in enumerate(rows, 1):
        if not row.voucher_id and not row.voucher_no:
            links.append((None, None))
            continue
        voucher_id = row.voucher_id or by_no.get(row.voucher_no)
        if voucher_id not in by_id or (row.voucher_no and row.voucher_no != by_id[voucher_id]):
            raise HTTPException(400, f"第{index}行未找到本期本科目的已记账凭证")
        key = voucher_id, row.debit, row.credit
        if available[key] <= 0:
            raise HTTPException(409, f"第{index}行借贷金额不符或凭证分录已关联")
        available[key] -= 1
        links.append((voucher_id, by_id[voucher_id]))
    return links


def _check_bank_duplicates(
    existing: Sequence[BankJournal], rows: Sequence[JournalEntryInput], known_serials: set[str],
) -> None:
    """Serial numbers identify a transaction per account, independently of period.

    If one side lacks a serial, a similar movement is only a candidate. Bind
    approval to the count seen, so retrying even a confirmed row is not silent.
    """
    def signature(row: BankJournal | JournalEntryInput):
        return row.date, row.debit, row.credit, row.summary.strip(), (row.counterparty or "").strip()

    seen = known_serials.copy()
    all_rows = Counter(signature(item) for item in existing)
    unnumbered = Counter(signature(item) for item in existing if not (item.serial_no or "").strip())
    for i, row in enumerate(rows, 1):
        serial = (row.serial_no or "").strip()
        if serial and serial in seen:
            raise AppException(
                409, "BANK_SERIAL_CONFLICT",
                f"第{i}行流水号 {serial} 在本账户或本批中已存在，请核对并移除重复行。整批未导入。",
                {"row": i, "serial_no": serial},
            )
        key = signature(row)
        matches = unnumbered[key] if serial else all_rows[key]
        confirmed = row.confirmed_matches if isinstance(row, BankJournalImportRow) else None
        if matches and confirmed != matches:
            raise AppException(
                409, "BANK_REVIEW_REQUIRED",
                f"第{i}行与本账户或本批中的 {matches} 笔流水日期、金额、摘要和对方相同，"
                "且有流水缺少流水号。整批未导入，请核对是否属于不同交易。",
                {"row": i, "matches": matches},
            )
        all_rows[key] += 1
        if serial:
            seen.add(serial)
        else:
            unnumbered[key] += 1


async def _prior_balance(db: AsyncSession, model: type[Journal], account_id: UUID, start: date):
    balance = await db.scalar(
        select(model.balance)
        .where(model.account_id == account_id, model.date < start)
        .order_by(model.date.desc(), model.created_at.desc(), model.id.desc())
        .limit(1)
    )
    return balance or Decimal("0")


async def write_journal(
    db: AsyncSession, model: type[Journal], period_id: UUID, account_id: UUID,
    rows: Sequence[JournalEntryInput],
) -> list[CashJournalRow]:
    """Validate a whole batch under the period lock before changing any journal."""
    period = await db.scalar(
        select(Period).where(Period.id == period_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not period:
        raise HTTPException(404, "会计期间不存在")
    if period.status != "open":
        raise HTTPException(409, "会计期间已结账，无法录入日记账")
    for index, row in enumerate(rows, 1):
        if (row.date.year, row.date.month) != (period.year, period.month):
            raise HTTPException(400, f"第{index}行日期 {row.date} 不在所选会计期间内")

    # An earlier receipt changes all later running balances in the same
    # journal. Acquire the later months in calendar order, like period close.
    delta = sum((row.debit - row.credit for row in rows), Decimal("0"))
    later = []
    if delta:
        later = (await db.scalars(
            select(Period)
            .where(Period.year * 12 + Period.month > period.year * 12 + period.month)
            .order_by(Period.year, Period.month)
            .with_for_update()
        )).all()

    result = (await db.execute(
        select(Account, Account.children.any()).where(Account.id == account_id)
        .with_for_update(of=Account).execution_options(populate_existing=True)
    )).one_or_none()
    if not result:
        raise HTTPException(404, "科目不存在")
    account, is_parent = result
    if not account.is_enabled or not account.is_cash or is_parent:
        raise HTTPException(400, "请选择启用的现金或银行末级科目")

    existing = (await db.scalars(
        select(model).where(model.account_id == account_id, model.period_id == period_id)
        .order_by(model.date, model.created_at, model.id)
    )).all()
    links = await _resolve_links(db, period_id, account_id, rows, existing)
    if model is BankJournal:
        # The account lock serializes imports even across different periods.
        # Check before touching any running balances, including later months.
        serials = {row.serial_no for row in rows if row.serial_no}
        known = set()
        if serials:
            serial = func.trim(BankJournal.serial_no)
            known = set(await db.scalars(
                select(serial).where(BankJournal.account_id == account_id, serial.in_(serials))
            ))
        _check_bank_duplicates(existing, rows, known)

    # Preserve the opening of seeded statements. Backdated and unordered rows
    # must affect later balances without ever writing to AccountBalance.
    if existing:
        first = existing[0]
        balance = first.balance - first.debit + first.credit
    else:
        balance = await _prior_balance(db, model, account_id, date(period.year, period.month, 1))
    now = datetime.now(timezone.utc)
    pending = [
        model(
            date=row.date, period_id=period_id, account_id=account_id,
            voucher_id=links[i][0], summary=row.summary, debit=row.debit, credit=row.credit,
            serial_no=row.serial_no, counterparty=row.counterparty,
            created_at=now + timedelta(microseconds=i),
        )
        for i, row in enumerate(rows)
    ]
    for movement in sorted([*existing, *pending], key=lambda entry: entry.date):
        balance += movement.debit - movement.credit
        if abs(balance) >= Decimal("1e16"):
            raise HTTPException(400, "日记账余额超出金额范围")
        movement.balance = balance
    if later:
        states = {p.id: p.status for p in later}
        following = await db.scalars(
            select(model).where(model.account_id == account_id, model.period_id.in_(states.keys()))
        )
        for movement in following:
            if states[movement.period_id] != "open":
                raise HTTPException(409, "补录会改写已结账期间的日记账余额")
            if abs(movement.balance + delta) >= Decimal("1e16"):
                raise HTTPException(400, "后续日记账余额超出金额范围")
            movement.balance += delta
    db.add_all(pending)
    await db.flush()
    return [
        CashJournalRow.model_validate(entry).model_copy(update={
            "account_code": account.code, "account_name": account.name, "voucher_no": links[i][1],
        })
        for i, entry in enumerate(pending)
    ]


async def read_journal(
    db: AsyncSession, model: type[Journal], account_id: UUID, period_id: UUID | None,
    date_from: date | None, date_to: date | None,
) -> dict:
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(404, "科目不存在")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "开始日期不可晚于结束日期")

    query = (
        select(model, Voucher.voucher_no)
        .outerjoin(Voucher, model.voucher_id == Voucher.id)
        .where(model.account_id == account_id)
        .order_by(model.date, model.created_at, model.id)
    )
    period = None
    if period_id:
        period = await db.get(Period, period_id)
        if not period:
            raise HTTPException(404, "会计期间不存在")
        query = query.where(model.period_id == period_id)
    if date_from:
        query = query.where(model.date >= date_from)
    if date_to:
        query = query.where(model.date <= date_to)

    row_schema = CashJournalRow if model is CashJournal else BankJournalRow
    rows = [
        row_schema.model_validate(entry).model_copy(update={
            "account_code": account.code, "account_name": account.name, "voucher_no": number,
        })
        for entry, number in await db.execute(query)
    ]
    opening = Decimal("0")
    if rows:
        opening = rows[0].balance - rows[0].debit + rows[0].credit
    elif period or date_from:
        start = date(period.year, period.month, 1) if period else date_from
        opening = await _prior_balance(db, model, account_id, max(start, date_from or start))
    return {
        "account": {"id": str(account.id), "code": account.code, "name": account.name},
        "period": {"id": str(period.id), "year": period.year, "month": period.month} if period else {},
        "opening_balance": opening,
        "rows": rows,
        "total_debit": sum((row.debit for row in rows), Decimal("0")),
        "total_credit": sum((row.credit for row in rows), Decimal("0")),
        "closing_balance": rows[-1].balance if rows else opening,
    }
