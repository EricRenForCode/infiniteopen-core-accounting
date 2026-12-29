"""Reconcile a bank account without modifying the general ledger."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.cashier import BankJournal, BankReconciliationMatch
from app.models.period import AccountBalance, Period
from app.models.user import User
from app.models.voucher import Voucher, VoucherEntry
from app.schemas.cashier import BankMatchEvent, BankPairRequest, BankReconcileResponse
from app.services.bank_matching import Posting, _match
from app.services.journals import journal_opening


@dataclass
class _Statement:
    bank: list[BankJournal]
    books: list[Posting]
    records: list[BankReconciliationMatch]
    bank_opening: Decimal
    voucher_opening: Decimal
    voucher_closing: Decimal | None

    def compare(self) -> BankReconcileResponse:
        return _match(
            self.bank, self.books, records=self.records, bank_opening=self.bank_opening,
            voucher_opening=self.voucher_opening, voucher_closing=self.voucher_closing,
        )

    def history(self) -> list[BankMatchEvent]:
        statements = {row.id: row for row in self.bank}
        postings = {e.id: (e, v) for e, v in self.books}
        events = []
        for link in self.records:
            if link.voucher_entry_id not in postings:
                continue
            row = statements[link.bank_entry_id]
            entry, voucher = postings[link.voucher_entry_id]
            event = BankMatchEvent(
                bank_entry_id=row.id, voucher_entry_id=entry.id, voucher_no=voucher.voucher_no,
                row_number=entry.row_number, description=row.summary, date=row.date,
                amount=row.debit or row.credit, direction="debit" if row.debit else "credit",
                source=link.source, action="match", operator=link.matched_by_name,
                created_at=_utc(link.matched_at),
            )
            events.append(event)
            if link.released_at:
                events.append(event.model_copy(update={
                    "action": "unmatch", "operator": link.released_by_name,
                    "created_at": _utc(link.released_at), "release_reason": link.release_reason,
                }))
        return sorted(events, key=lambda event: event.created_at, reverse=True)


def _utc(value: datetime) -> datetime:
    # SQLite does not retain the UTC timezone used by the application.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def _load(
    db: AsyncSession, period: Period, account_id: UUID | None,
) -> dict[str, _Statement]:
    """Fetch one account or all bank accounts including disabled history."""
    period_id = period.id
    # Account-level comparisons include dormant accounts with prior differences.
    balances = (
        select(
            Account.code,
            journal_opening(BankJournal, Account.id, date(period.year, period.month, 1)),
            AccountBalance.opening_debit - AccountBalance.opening_credit,
            AccountBalance.closing_debit - AccountBalance.closing_credit,
        )
        .outerjoin(AccountBalance, (AccountBalance.account_id == Account.id)
                   & (AccountBalance.period_id == period_id))
        .order_by(Account.code)
    )
    statements = (
        select(BankJournal, Account.code)
        .join(Account, Account.id == BankJournal.account_id)
        .where(BankJournal.period_id == period_id)
        .order_by(BankJournal.date, BankJournal.created_at, BankJournal.id)
    )
    postings = (
        select(VoucherEntry, Voucher, Account.code)
        .join(Voucher, Voucher.id == VoucherEntry.voucher_id)
        .join(Account, Account.id == VoucherEntry.account_id)
        .where(Voucher.period_id == period_id, Voucher.in_ledger())
        .order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number)
    )
    links = (
        select(BankReconciliationMatch, Account.code)
        .join(BankJournal, BankJournal.id == BankReconciliationMatch.bank_entry_id)
        .join(Account, Account.id == BankJournal.account_id)
        .where(BankJournal.period_id == period_id)
        .order_by(BankReconciliationMatch.matched_at, BankReconciliationMatch.id)
    )
    if account_id:
        # A parent has no aggregate journal. Read after the account lock in
        # run_reconciliation so a newly committed child is also visible.
        if await db.scalar(select(Account.id).where(Account.parent_id == account_id).limit(1)):
            raise HTTPException(400, "银行对账只支持末级科目，请展开上级科目后选择具体账户")
        links = links.where(BankJournal.account_id == account_id)
        balances = balances.where(Account.id == account_id)
        statements = statements.where(BankJournal.account_id == account_id)
        postings = postings.where(VoucherEntry.account_id == account_id)
    else:
        # is_cash also marks physical cash. Local codes like ICBC01 inherit
        # their bank branch even before a statement arrives or after retirement.
        banks = select(Account.id).where(or_(
            Account.code.startswith("1002"),
            Account.is_cash.is_(True) & Account.name.contains("银行"),
        )).cte(recursive=True)
        banks = banks.union(select(Account.id).join(banks, Account.parent_id == banks.c.id))
        is_bank = or_(
            Account.id.in_(select(banks.c.id)),
            Account.id.in_(select(BankJournal.account_id)),
        )
        postings = postings.where(is_bank)
        balances = balances.where(is_bank)

    bank, books = defaultdict(list), defaultdict(list)
    for row, code in await db.execute(statements):
        bank[code].append(row)
    for entry, voucher, code in await db.execute(postings):
        books[code].append((entry, voucher))
    records = defaultdict(list)
    for link, code in await db.execute(links):
        records[code].append(link)
    return {
        code: _Statement(
            bank[code], books[code], records[code], opening, book_opening or Decimal("0"), book_closing,
        )
        for code, opening, book_opening, book_closing in await db.execute(balances)
        if account_id or code in bank or code in books or opening or book_opening or book_closing
    }


async def reconcile_accounts(
    db: AsyncSession, period_id: UUID, account_id: UUID | None = None,
) -> dict[str, BankReconcileResponse]:
    """Read-only, including when called by period close."""
    period = await db.get(Period, period_id)
    if not period:
        return {}
    statements = await _load(db, period, account_id)
    return {code: statement.compare() for code, statement in statements.items()}


def _release(link: BankReconciliationMatch, actor: User, reason: str) -> None:
    link.released_by = actor.id
    link.released_by_name = actor.display_name
    link.released_at = datetime.now(timezone.utc)
    link.release_reason = reason


def _add(
    db: AsyncSession, statement: _Statement, actor: User, bank_id: UUID, entry_id: UUID,
    source: str, legacy_date: datetime | None = None,
) -> None:
    link = BankReconciliationMatch(
        bank_entry_id=bank_id, voucher_entry_id=entry_id, source=source,
        matched_by=None if legacy_date else actor.id,
        matched_by_name="历史导入" if legacy_date else actor.display_name,
        matched_at=legacy_date or datetime.now(timezone.utc),
    )
    db.add(link)
    statement.records.append(link)


async def _persist(
    db: AsyncSession, statement: _Statement, actor: User, result: BankReconcileResponse,
    imported_ids: set[UUID] | None = None,
) -> None:
    """Keep existing decisions. Revoke automatic links if new data invalidates uniqueness."""
    remaining = {pair.bank_entry_id: pair for pair in result.matched}
    for link in statement.records:
        if link.released_at:
            continue
        pair = remaining.get(link.bank_entry_id)
        if pair and pair.voucher_entry_id == link.voucher_entry_id:
            remaining.pop(link.bank_entry_id)
        elif link.source == "auto":
            _release(link, actor, "refresh")
        else:
            raise HTTPException(409, "已确认的匹配与凭证不一致，请核对流水和凭证")
    # Release unique index slots before inserting replacement links.
    await db.flush()
    created = {row.id: row.created_at for row in statement.bank}
    for pair in remaining.values():
        if imported_ids is not None and pair.source != "import":
            continue
        legacy = pair.source == "import" and pair.bank_entry_id not in (imported_ids or ())
        _add(
            db, statement, actor, pair.bank_entry_id, pair.voucher_entry_id, pair.source,
            created[pair.bank_entry_id] if legacy else None,
        )
    await db.flush()


async def register_import_links(
    db: AsyncSession, period_id: UUID, account_id: UUID, actor: User, *, imported_ids: set[UUID],
) -> None:
    """Called under write_journal's period and account locks for explicit imports."""
    period = await db.get(Period, period_id)
    statement, = (await _load(db, period, account_id)).values()
    await _persist(db, statement, actor, statement.compare(), imported_ids)


def _change_pair(
    db: AsyncSession, statement: _Statement, actor: User, pair: BankPairRequest, release: bool,
    current: BankReconcileResponse,
) -> None:
    row = next((r for r in statement.bank if r.id == pair.bank_entry_id), None)
    posting = next(((e, v) for e, v in statement.books if e.id == pair.voucher_entry_id), None)
    if not row or not posting:
        raise HTTPException(409, "未找到本期本科目的流水或已记账分录，请重新对账")
    entry, voucher = posting
    if (row.debit, row.credit) != (entry.debit_amount, entry.credit_amount):
        raise HTTPException(409, "仅可匹配收付方向和金额一致的流水与分录")
    active = [link for link in statement.records if not link.released_at]
    if release:
        link = next((link for link in active if link.bank_entry_id == row.id
                     and link.voucher_entry_id == entry.id), None)
        if not link:
            raise HTTPException(409, "原匹配关系已变更，请重新对账")
        _release(link, actor, "manual")
        if row.voucher_id:
            row.voucher_id = None
    else:
        pending = next((r for r in current.bank_only if r["id"] == str(row.id)), None)
        candidate = next((e for e in current.voucher_only if e["id"] == str(entry.id)), None)
        if not pending or not candidate or any(
            link.bank_entry_id == row.id or link.voucher_entry_id == entry.id for link in active
        ):
            raise HTTPException(409, "流水或凭证分录已匹配，请重新对账")
        if pending["reserved_voucher_id"] != candidate["reserved_voucher_id"]:
            raise HTTPException(409, "请先核对历史流水指定的凭证分录")
        # Reflect deliberate links in the journal as well, so subsequent imports
        # cannot claim another entry beyond the number available on this voucher.
        row.voucher_id = voucher.id
        _add(db, statement, actor, row.id, entry.id, "manual")


async def run_reconciliation(
    db: AsyncSession, period_id: UUID, account_id: UUID, actor: User,
    *, pair: BankPairRequest | None = None, release: bool = False,
) -> BankReconcileResponse:
    """Serialize with imports, voucher posting and closing in period/account lock order."""
    period = await db.scalar(
        select(Period).where(Period.id == period_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if not period:
        raise HTTPException(404, "会计期间不存在")
    account = await db.scalar(select(Account).where(Account.id == account_id).with_for_update())
    if not account:
        raise HTTPException(404, "科目不存在")
    writable = period.status == "open" and account.is_enabled and account.is_cash
    if pair and not writable:
        raise HTTPException(409, "仅开放期间的启用银行科目可以修改匹配")
    statement = (await _load(db, period, account_id))[account.code]
    if pair:
        # Older explicit voucher links may not yet have entry-level reservations.
        current = statement.compare()
        await _persist(db, statement, actor, current, imported_ids=set())
        _change_pair(db, statement, actor, pair, release, current)

    result = statement.compare()
    if writable:
        await _persist(db, statement, actor, result)
    result.can_edit = writable
    result.history = statement.history()
    return result


async def bank_reconciliation_check(db: AsyncSession, period_id: UUID) -> tuple[str, str]:
    """Do not let offsetting differences or a zero net mask unmatched entries."""
    results = await reconcile_accounts(db, period_id)
    warnings = [
        f"{code} 企业减银行本期净额差 {result.reconciled_balance:.2f} 元，"
        f"期初差额 {result.opening_difference:.2f} 元，期末差额 {result.closing_difference:.2f} 元，"
        f"仅银行 {len(result.bank_only)} 笔，仅企业 {len(result.voucher_only)} 笔"
        for code, result in results.items()
        if result.reconciled_balance or result.bank_only or result.voucher_only
        or result.opening_difference or result.closing_difference
    ]
    if warnings:
        return "warn", "；".join(warnings)
    return "pass", (
        "本期流水与分录无未匹配项，期初和期末余额仍需与银行对账单核实"
        if results else "本期无银行流水及银行科目记账分录"
    )
