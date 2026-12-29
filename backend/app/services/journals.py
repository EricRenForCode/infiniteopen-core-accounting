"""Cashier statements are evidence of movements, independent of ledger posting."""

from calendar import monthrange
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppException
from app.models.account import Account
from app.models.cashier import BankJournal, CashJournal
from app.models.period import AccountBalance, Period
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
        if isinstance(row, BankJournalImportRow) and available[key] > 1:
            raise HTTPException(
                409, f"第{index}行指定的凭证有多条同向同额分录，请去掉凭证关联后导入，在银行对账中手动选择分录",
            )
        available[key] -= 1
        links.append((voucher_id, by_id[voucher_id]))
    return links


def _check_bank_duplicates(
    existing: Sequence[BankJournal], rows: Sequence[JournalEntryInput], known_serials: set[str],
) -> None:
    """Serial numbers identify a transaction per account, independently of period.

    A statement without a unique serial can still identify a replay by its
    movement and resulting balance. Otherwise bind review to the count seen.
    """
    def signature(row: BankJournal | JournalEntryInput):
        return row.date, row.debit, row.credit, row.summary.strip(), (row.counterparty or "").strip()

    seen = known_serials.copy()
    all_rows = Counter(signature(item) for item in existing)
    unnumbered = Counter(signature(item) for item in existing if not (item.serial_no or "").strip())
    prior_balances = {(signature(item), item.balance) for item in existing}
    for i, row in enumerate(rows, 1):
        serial = (row.serial_no or "").strip()
        if serial and serial in seen:
            raise AppException(
                409, "BANK_SERIAL_CONFLICT",
                f"第{i}行流水号 {serial} 在本账户或本批中已存在，请核对并移除重复行。整批未导入。",
                {"row": i, "serial_no": serial},
            )
        key = signature(row)
        if (not serial and isinstance(row, BankJournalImportRow)
                and (key, row.statement_balance) in prior_balances):
            raise AppException(
                409, "BANK_STATEMENT_DUPLICATE",
                f"第{i}行与已有流水的日期、收付、金额、摘要、对方和交易后余额相同，"
                "请核对是否已导入。整批未导入。",
                {"row": i},
            )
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


def journal_opening(model: type[Journal], account_id, start: date, *, backdating: bool = False):
    """Opening for an account or a correlated account query.

    A stored zero is a real balance. Only the first calendar month's GL
    opening is a fallback: later GL openings may include uncleared postings.
    """
    previous = (
        select(model.balance).where(model.account_id == account_id, model.date < start)
        .order_by(model.date.desc(), model.created_at.desc(), model.id.desc())
        .limit(1).correlate(Account).scalar_subquery()
    )
    # The first transaction records the operator's actual opening implicitly.
    # Recover it for an empty date slice before that transaction as well.
    first = select(model.balance - model.debit + model.credit).where(
        model.account_id == account_id, model.date >= start,
    )
    if not backdating:
        end = start.replace(day=monthrange(start.year, start.month)[1])
        first = first.where(model.date <= end)
    first = first.order_by(model.date, model.created_at, model.id).limit(1).correlate(Account).scalar_subquery()
    initial_period = (
        select(Period.id).where(or_(
            Period.year < start.year,
            (Period.year == start.year) & (Period.month <= start.month),
        )).order_by(Period.year, Period.month).limit(1).scalar_subquery()
    )
    initial = (
        select(AccountBalance.opening_debit - AccountBalance.opening_credit)
        .where(AccountBalance.account_id == account_id, AccountBalance.period_id == initial_period)
        .correlate(Account).scalar_subquery()
    )
    return func.coalesce(previous, first, initial, Decimal("0"))


def _check_prior_statement(movement: Journal, proposed: Decimal) -> None:
    """A running balance may move only if no bank statement fixed its value."""
    if not isinstance(movement, BankJournal) or movement.statement_balance is None:
        return
    if movement.statement_balance != proposed:
        raise AppException(
            409, "BANK_STATEMENT_HISTORY_CONFLICT",
            f"补录会将 {movement.date} 已有流水的余额从银行对账单的 "
            f"{movement.statement_balance:.2f} 元改为 {proposed:.2f} 元。"
            "请核对期初和前后流水，整批未导入。",
            {"date": movement.date.isoformat(), "statement_balance": str(movement.statement_balance),
             "proposed_balance": str(proposed)},
        )


async def write_journal(
    db: AsyncSession, model: type[Journal], period_id: UUID, account_id: UUID,
    rows: Sequence[JournalEntryInput], *, opening_balance: Decimal | None = None,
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

    account = await db.scalar(
        select(Account).where(Account.id == account_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not account:
        raise HTTPException(404, "科目不存在")
    # A child may have been committed while we waited for its parent's lock.
    # Query it in a fresh statement, after acquiring that lock.
    is_parent = await db.scalar(select(exists().where(Account.parent_id == account_id)))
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
    if opening_balance is not None:
        if await db.scalar(select(exists().where(model.account_id == account_id))):
            raise HTTPException(409, "仅本科目首笔日记账可指定期初余额，已有流水请保留原期初")
        balance = opening_balance
    elif existing:
        first = existing[0]
        balance = first.balance - first.debit + first.credit
    else:
        balance = await db.scalar(select(journal_opening(
            model, account_id, date(period.year, period.month, 1), backdating=True,
        )))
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
    # Check every intermediate running balance, even if the batch nets to zero.
    # Stage changes so reading later months cannot autoflush a partial rewrite.
    proposed = {}
    for movement in sorted([*existing, *pending], key=lambda entry: entry.date):
        balance += movement.debit - movement.credit
        if abs(balance) >= Decimal("1e16"):
            raise HTTPException(400, "日记账余额超出金额范围")
        _check_prior_statement(movement, balance)
        proposed[movement] = balance
    # Compare against the server's ledger order under the account lock. This
    # also detects a stale preview, an omitted month, or a reversed debit side.
    for index, (row, movement) in enumerate(zip(rows, pending), 1):
        if not isinstance(row, BankJournalImportRow) or row.statement_balance is None:
            continue
        if proposed[movement] != row.statement_balance:
            raise AppException(
                409, "BANK_STATEMENT_BALANCE_MISMATCH",
                f"第{index}行交易后余额与银行对账单不一致，请核对期初、收付方向及前序流水。整批未导入。",
                {"row": index},
            )
        movement.statement_balance = row.statement_balance
    if later:
        states = {p.id: p.status for p in later}
        following = await db.scalars(
            select(model).where(model.account_id == account_id, model.period_id.in_(states.keys()))
            .order_by(model.date, model.created_at, model.id)
        )
        for movement in following:
            if states[movement.period_id] != "open":
                raise HTTPException(409, "补录会改写已结账期间的日记账余额")
            if abs(movement.balance + delta) >= Decimal("1e16"):
                raise HTTPException(400, "后续日记账余额超出金额范围")
            _check_prior_statement(movement, movement.balance + delta)
            proposed[movement] = movement.balance + delta
    for movement, balance in proposed.items():
        movement.balance = balance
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
        first_day = date(period.year, period.month, 1)
        last_day = first_day.replace(day=monthrange(period.year, period.month)[1])
        if (date_from and date_from > last_day) or (date_to and date_to < first_day):
            raise HTTPException(400, "查询日期与所选会计期间不相交")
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
    if rows:
        opening = rows[0].balance - rows[0].debit + rows[0].credit
    else:
        start = first_day if period else date_from or date_to or date.max
        opening = await db.scalar(select(journal_opening(model, account_id, max(start, date_from or start))))
    return {
        "can_set_opening": not rows and not await db.scalar(select(exists().where(model.account_id == account_id))),
        "account": {"id": str(account.id), "code": account.code, "name": account.name},
        "period": {"id": str(period.id), "year": period.year, "month": period.month} if period else {},
        "opening_balance": opening,
        "rows": rows,
        "total_debit": sum((row.debit for row in rows), Decimal("0")),
        "total_credit": sum((row.credit for row in rows), Decimal("0")),
        "closing_balance": rows[-1].balance if rows else opening,
    }
