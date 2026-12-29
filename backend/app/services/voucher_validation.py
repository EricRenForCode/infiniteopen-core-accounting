"""Shared checks for Excel rows, voucher requests and persisted entries."""

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.auxiliary import Counterparty, Department, EntryAuxiliary, Individual, Project
from app.models.period import Period
from app.models.voucher import VoucherEntry
from app.schemas.voucher import CreateVoucherRequest, VoucherEntrySchema
from app.services.account_structure import inconsistent_accounts, type_mismatch


# Type in the chart of accounts -> attribute prefix and archive table.
AUXILIARIES = {
    "部门": ("department", Department),
    "个人": ("individual", Individual),
    "单位": ("counterparty", Counterparty),
    "项目": ("project", Project),
}


class VoucherValidationError(ValueError):
    def __init__(self, message: str, row_number: int | None = None, *, missing_account=False):
        super().__init__(message)
        self.row_number = row_number
        self.missing_account = missing_account


def new_voucher_entry(entry: VoucherEntrySchema) -> VoucherEntry:
    return VoucherEntry(
        **entry.model_dump(exclude={"auxiliaries"}),
        auxiliaries=[EntryAuxiliary(**aux.model_dump()) for aux in entry.auxiliaries],
    )


def validate_date(period: Period, voucher_date: date) -> None:
    if (voucher_date.year, voucher_date.month) != (period.year, period.month):
        raise VoucherValidationError(
            f"凭证日期 {voucher_date} 不在期间 {period.year}-{period.month:02d} 范围内"
        )


async def load_accounts(
    db: AsyncSession, condition: ColumnElement[bool],
) -> Sequence[tuple[Account, bool]]:
    """Read current account settings and distinguish parent accounts from leaves."""
    accounts = (await db.scalars(
        select(Account)
        .where(condition)
        .order_by(Account.id)
        .with_for_update(read=True, of=Account)
        .execution_options(populate_existing=True)
    )).all()
    # A concurrent child insert can commit while the share lock waits.
    # Query parenthood after locking, not in the earlier statement's snapshot.
    parents = set(await db.scalars(
        select(Account.parent_id).where(Account.parent_id.in_([a.id for a in accounts]))
    ))
    return [(account, account.id in parents) for account in accounts]


def validate_account(account: Account, is_parent: bool, row: int | None = None) -> None:
    if not account.is_enabled:
        raise VoucherValidationError(f"科目 {account.code} 已禁用", row)
    if is_parent:
        raise VoucherValidationError(f"科目 {account.code} 为非末级科目", row)


def validate_entry(
    raw: dict | VoucherEntry | VoucherEntrySchema, account: Account, is_parent: bool, *, reversal: bool = False,
) -> VoucherEntrySchema:
    """Apply the single-voucher schema before any database rounding can occur."""
    row = raw["row_number"] if isinstance(raw, dict) else raw.row_number
    try:
        entry = VoucherEntrySchema.model_validate(raw, from_attributes=True)
    except ValidationError as exc:
        loc = exc.errors()[0]["loc"]
        field = loc[0] if loc else None
        if field in ("debit_amount", "credit_amount"):
            message = "借贷金额必须为非负数，整数最多16位，精确到分"
        elif field == "summary":
            message = "摘要应为1至200个字符"
        elif field == "auxiliaries":
            message = "辅助核算档案引用无效"
        elif field:
            message = f"分录字段 {field} 无效"
        else:
            message = "借贷金额必须一方为正数，另一方为零"
        raise VoucherValidationError(message, row) from exc

    if not entry.summary.strip():
        raise VoucherValidationError("摘要为空", row)
    if row > 32767:  # voucher_entries.row_number is SMALLINT
        raise VoucherValidationError("分录行号超出范围", row)
    validate_account(account, is_parent, row)
    if not account.code.strip() or not account.name.strip():
        raise VoucherValidationError("科目编码或名称缺失", row)

    # An immutable full reversal must mirror even a legacy amount-only entry.
    if account.is_quantity and not reversal and not entry.quantity:
        raise VoucherValidationError(f"数量核算科目 {account.code} 必须填写正数数量（quantity）", row)

    supplied = set()
    for aux in entry.auxiliaries:
        kind = aux.aux_type
        if kind not in AUXILIARIES or getattr(aux, AUXILIARIES[kind][0] + "_id") is None:
            raise VoucherValidationError(f"辅助核算类型 {kind} 与档案不符", row)
        if kind in supplied:
            raise VoucherValidationError(f"重复指定{kind}辅助核算", row)
        supplied.add(kind)
    for kind in account.aux_types or []:
        if kind not in supplied:
            raise VoucherValidationError(f"科目 {account.code} 缺少{kind}辅助核算", row)
    return entry


def validate_group(period: Period, voucher_date: date, entries: list[VoucherEntrySchema]) -> None:
    """Use the same minimum line count and exact Decimal balance as manual entry."""
    seen = set()
    for entry in entries:
        if entry.row_number in seen:
            raise VoucherValidationError("分录行号重复", entry.row_number)
        seen.add(entry.row_number)
    try:
        CreateVoucherRequest(date=voucher_date, period_id=period.id, entries=entries)
    except ValidationError as exc:
        if len(entries) < 2:
            raise VoucherValidationError("凭证至少需要两条分录") from exc
        debit = sum(e.debit_amount for e in entries)
        credit = sum(e.credit_amount for e in entries)
        raise VoucherValidationError(f"凭证借贷不平衡，借方合计 {debit}，贷方合计 {credit}") from exc


async def validate_voucher(
    db: AsyncSession, period: Period, voucher_date: date,
    entries: Sequence[VoucherEntry | VoucherEntrySchema], *, reversal: bool = False,
) -> None:
    """Validate a voucher under its open period lock. Load ORM auxiliaries first."""
    validate_date(period, voucher_date)
    accounts = {
        account.id: (account, is_parent)
        for account, is_parent in await load_accounts(db, Account.id.in_({e.account_id for e in entries}))
    }
    children = [a.id for a, _ in accounts.values() if a.parent_id]
    if children:
        bad = await db.scalar(inconsistent_accounts().where(Account.id.in_(children)).limit(1))
        if bad is not None:
            raise VoucherValidationError(type_mismatch(bad))
    checked = []
    refs: dict[str, dict[UUID, int]] = {}
    for raw in entries:
        if raw.account_id not in accounts:
            raise VoucherValidationError(
                f"科目不存在: {raw.account_id}", raw.row_number, missing_account=True
            )
        entry = validate_entry(raw, *accounts[raw.account_id], reversal=reversal)
        checked.append(entry)
        for aux in entry.auxiliaries:
            attr, _ = AUXILIARIES[aux.aux_type]
            refs.setdefault(aux.aux_type, {})[getattr(aux, attr + "_id")] = entry.row_number
    validate_group(period, voucher_date, checked)

    for kind, ids in refs.items():
        _, model = AUXILIARIES[kind]
        # An archive can change after voucher entries are loaded but before this
        # lock is granted. Refresh the related objects used by the review hash.
        archives = await db.scalars(
            select(model).where(model.id.in_(ids), model.is_enabled.is_(True))
            .order_by(model.id).with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        enabled = {archive.id: archive.name for archive in archives}
        for archive_id, row_number in ids.items():
            if archive_id not in enabled:
                raise VoucherValidationError(f"{kind}辅助核算档案不存在或已禁用", row_number)
            if not enabled[archive_id].strip():
                raise VoucherValidationError(f"{kind}辅助核算档案名称缺失", row_number)
