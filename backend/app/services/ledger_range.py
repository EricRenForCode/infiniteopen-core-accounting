"""Read multiple complete accounting months without projecting opening balances."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.period import AccountBalance, Period
from app.models.voucher import Voucher, VoucherEntry
from app.services.ledger_scope import ledger_scope
from app.services.working_period import period_metadata


LedgerMode = Literal["balance", "general", "detail", "journal"]
ZERO = Decimal("0.00")


class Amounts(BaseModel):
    opening: Decimal = ZERO
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    closing: Decimal = ZERO


class LedgerMonth(Amounts):
    period_id: UUID
    year: int
    month: int
    status: Literal["open", "closed"]


class LedgerAccount(Amounts):
    id: UUID
    code: str
    name: str
    level: int
    parent_id: UUID | None


class LedgerEntry(BaseModel):
    date: date
    voucher_id: UUID
    voucher_no: str
    code: str
    name: str
    summary: str
    debit: Decimal
    credit: Decimal
    row_number: int


class LedgerRange(BaseModel):
    months: list[LedgerMonth]
    accounts: list[LedgerAccount]
    entries: list[LedgerEntry]
    total: int
    warning: str | None


async def ledger_calendar(db: AsyncSession, start: UUID, end: UUID) -> tuple[list[Period], str | None]:
    """Validate a contiguous, inclusive range for the main or auxiliary ledger."""
    calendar = (await db.scalars(select(Period).order_by(Period.year, Period.month))).all()
    positions = {p.id: i for i, p in enumerate(calendar)}
    if start not in positions or end not in positions:
        raise HTTPException(404, "会计期间不存在")
    if positions[start] > positions[end]:
        raise HTTPException(400, "起始期间不能晚于截止期间")
    periods = calendar[positions[start]:positions[end] + 1]
    first, last = periods[0], periods[-1]
    if len(periods) != 12 * (last.year - first.year) + last.month - first.month + 1:
        raise HTTPException(400, "所选会计期间缺少月份，请选择连续的期间")
    first_open = next((p for p in calendar if p.status == "open"), None)
    warning = period_metadata(last, first_open).get("warning")
    if first_open and last.status == "closed" and positions[first_open.id] < positions[end]:
        warning = f"{first_open.year}年{first_open.month}月未结账，请核对后续期间余额"
    return periods, warning


def _monthly_rows(period_ids: list[UUID], scope: list[UUID] | None, balance: bool):
    """At most one row per account/month. Keep opening-only and activity-only accounts."""
    b = AccountBalance
    snapshots = select(
        b.period_id, b.account_id, (b.opening_debit - b.opening_credit).label("opening"),
        b.current_debit.label("debit"), b.current_credit.label("credit"),
        (b.closing_debit - b.closing_credit).label("closing"),
    ).where(b.period_id.in_(period_ids))
    if balance:
        return snapshots

    # As in the single-month ledger, use actual posted activity, even if
    # the balance snapshot is missing or has not been rolled forward yet.
    if scope is not None:
        snapshots = snapshots.where(b.account_id.in_(scope))
    s = snapshots.subquery()
    m = (
        _posted(period_ids, scope)
        .with_only_columns(
            Voucher.period_id, VoucherEntry.account_id,
            func.sum(VoucherEntry.debit_amount).label("debit"),
            func.sum(VoucherEntry.credit_amount).label("credit"),
            func.count().label("lines"),
        )
        .group_by(Voucher.period_id, VoucherEntry.account_id)
        .subquery()
    )
    return select(
        func.coalesce(s.c.period_id, m.c.period_id).label("period_id"),
        func.coalesce(s.c.account_id, m.c.account_id).label("account_id"),
        s.c.opening, m.c.debit, m.c.credit, m.c.lines,
    ).select_from(s.join(m, and_(
        s.c.period_id == m.c.period_id, s.c.account_id == m.c.account_id,
    ), full=True))


def _posted(period_ids: list[UUID], scope: list[UUID] | None):
    query = (
        select(VoucherEntry)
        .join(Voucher, Voucher.id == VoucherEntry.voucher_id)
        .where(Voucher.period_id.in_(period_ids), Voucher.in_ledger())
    )
    if scope is not None:
        query = query.where(VoucherEntry.account_id.in_(scope))
    return query


async def _account_rows(db: AsyncSession, amounts: dict[UUID, Amounts]) -> list[LedgerAccount]:
    """Roll up each direct balance exactly once, including disabled historical branches."""
    accounts = (await db.scalars(select(Account).order_by(Account.code))).all()
    rows = {a.id: LedgerAccount.model_validate(a, from_attributes=True) for a in accounts}
    visible = {a.id for a in accounts if a.is_enabled}
    for account_id in visible.union(amounts):
        direct = amounts.get(account_id)
        seen = set()
        while account_id is not None:
            if account_id in seen:
                raise HTTPException(409, "科目层级存在循环，请先检查科目设置")
            seen.add(account_id)
            visible.add(account_id)
            row = rows[account_id]
            if direct:
                row.opening += direct.opening
                row.debit += direct.debit
                row.credit += direct.credit
                row.closing += direct.closing
            account_id = row.parent_id
    return [row for row in rows.values() if row.id in visible]


async def _entries(
    db: AsyncSession, period_ids: list[UUID], scope: list[UUID] | None, offset: int, size: int,
) -> list[LedgerEntry]:
    query = (
        _posted(period_ids, scope)
        .join(Account, Account.id == VoucherEntry.account_id)
        .with_only_columns(
            Voucher.date, VoucherEntry.voucher_id, Voucher.voucher_no, Account.code,
            func.coalesce(VoucherEntry.account_name_snapshot, Account.name).label("name"),
            VoucherEntry.summary, VoucherEntry.debit_amount.label("debit"),
            VoucherEntry.credit_amount.label("credit"), VoucherEntry.row_number,
        )
        .order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number, VoucherEntry.id)
        .offset(offset).limit(size)
    )
    return [LedgerEntry.model_validate(r) for r in (await db.execute(query)).mappings()]


async def ledger_range(
    db: AsyncSession, from_period_id: UUID, to_period_id: UUID, mode: LedgerMode,
    account_id: UUID | None, page: int, page_size: int,
) -> LedgerRange:
    periods, warning = await ledger_calendar(db, from_period_id, to_period_id)
    scope = None
    if mode in ("general", "detail"):
        if account_id is None:
            raise HTTPException(400, "请选择查询科目")
        codes, _ = await ledger_scope(db, account_id, from_period_id)
        if not codes:
            raise HTTPException(404, "科目不存在")
        scope = list(codes)

    months = {
        p.id: LedgerMonth(period_id=p.id, year=p.year, month=p.month, status=p.status)
        for p in periods
    }
    amounts: dict[UUID, Amounts] = defaultdict(Amounts)
    total = 0
    balance = mode == "balance"
    period_ids = list(months)
    monthly = _monthly_rows(period_ids, scope, balance).subquery()
    statement = (
        select(monthly).join(Period, Period.id == monthly.c.period_id)
        .order_by(Period.year, Period.month).execution_options(yield_per=1000)
    )
    # Compare each account separately. Offsetting differences would otherwise
    # disappear in a whole-book total. A missing snapshot represents zero.
    pending: dict[UUID, tuple[int, Decimal]] = {}
    discontinuous = False
    async for row in await db.stream(statement):
        month = months[row.period_id]
        opening = row.opening or ZERO
        debit, credit = row.debit or ZERO, row.credit or ZERO
        closing = row.closing if balance else opening + debit - credit
        month.opening += opening
        month.debit += debit
        month.credit += credit
        month.closing += closing
        if balance:
            direct = amounts[row.account_id]
            if row.period_id == from_period_id:
                direct.opening = opening
            direct.debit += debit
            direct.credit += credit
            if row.period_id == to_period_id:
                direct.closing = closing
        else:
            total += row.lines or 0

        serial = month.year * 12 + month.month
        if row.period_id != from_period_id:
            prior = pending.pop(row.account_id, None)
            if prior != ((serial, opening) if opening else None):
                discontinuous = True
        if closing and row.period_id != to_period_id:
            pending[row.account_id] = (serial + 1, closing)
    if discontinuous or pending:
        message = "部分科目的上月期末与下月期初余额不一致，请核对结账与期初数据"
        warning = f"{warning}。{message}" if warning else message

    include_entries = mode in ("detail", "journal")
    offset = (page - 1) * page_size
    entries = []
    if include_entries and offset < total:
        entries = await _entries(db, period_ids, scope, offset, page_size)
    return LedgerRange(
        months=list(months.values()), accounts=await _account_rows(db, amounts) if balance else [],
        entries=entries, total=total if include_entries else 0, warning=warning,
    )
