"""Use the same bank movements and posted entries for reconciliation and close checks."""

from collections import defaultdict, deque
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.cashier import BankJournal
from app.models.period import AccountBalance, Period
from app.models.voucher import Voucher, VoucherEntry
from app.schemas.cashier import BankReconcileMatch, BankReconcileResponse
from app.services.journals import journal_opening


def _match(
    bank: list[BankJournal], books: list[tuple[VoucherEntry, Voucher]],
    *, bank_opening: Decimal, voucher_opening: Decimal, voucher_closing: Decimal | None,
) -> BankReconcileResponse:
    """Reserve explicit links first, then pair equal sides within three days."""
    matched = []
    used_bank, used_books = set(), set()

    def record(statement, entry):
        used_bank.add(statement.id)
        used_books.add(entry.id)
        matched.append(BankReconcileMatch(
            bank_entry_id=statement.id, voucher_entry_id=entry.id, date=statement.date,
            amount=statement.debit or statement.credit, description=statement.summary,
        ))

    linked = defaultdict(deque)
    for entry, voucher in books:
        linked[voucher.id, entry.debit_amount, entry.credit_amount].append(entry)
    for row in bank:
        if row.voucher_id:
            candidates = linked[row.voucher_id, row.debit, row.credit]
            if candidates:
                record(row, candidates.popleft())

    by_amount = defaultdict(deque)
    for entry, voucher in books:
        if entry.id not in used_books:
            by_amount[entry.debit_amount, entry.credit_amount].append((entry, voucher.date))
    for row in bank:
        if row.voucher_id:
            continue
        candidates = by_amount[row.debit, row.credit]
        # Both streams are ordered by date. Older items can never match a later row.
        while candidates and (row.date - candidates[0][1]).days > 3:
            candidates.popleft()
        if candidates and (candidates[0][1] - row.date).days <= 3:
            record(row, candidates.popleft()[0])

    bank_total = sum((row.debit - row.credit for row in bank), Decimal("0"))
    book_total = sum((entry.debit_amount - entry.credit_amount for entry, _ in books), Decimal("0"))
    if bank:
        bank_opening = bank[0].balance - bank[0].debit + bank[0].credit
    bank_closing = bank[-1].balance if bank else bank_opening
    if voucher_closing is None:
        voucher_closing = voucher_opening + book_total
    return BankReconcileResponse(
        matched=matched,
        bank_only=[
            {"id": str(row.id), "date": str(row.date), "amount": str(row.debit or row.credit),
             "summary": row.summary, "counterparty": row.counterparty or ""}
            for row in bank if row.id not in used_bank
        ],
        voucher_only=[
            {"id": str(entry.id), "date": str(voucher.date), "voucher_no": voucher.voucher_no,
             "amount": str(entry.debit_amount or entry.credit_amount), "summary": entry.summary}
            for entry, voucher in books if entry.id not in used_books
        ],
        bank_balance=bank_total, voucher_balance=book_total,
        reconciled_balance=book_total - bank_total,
        bank_opening=bank_opening, voucher_opening=voucher_opening,
        bank_closing=bank_closing, voucher_closing=voucher_closing,
        opening_difference=voucher_opening - bank_opening,
        closing_difference=voucher_closing - bank_closing,
    )


async def reconcile_accounts(
    db: AsyncSession, period_id: UUID, account_id: UUID | None = None,
) -> dict[str, BankReconcileResponse]:
    """Fetch both streams for one account or all bank accounts, including disabled history."""
    period = await db.get(Period, period_id)
    if not period:
        return {}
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
    if account_id:
        balances = balances.where(Account.id == account_id)
        statements = statements.where(BankJournal.account_id == account_id)
        postings = postings.where(VoucherEntry.account_id == account_id)
    else:
        # is_cash also marks physical cash. Include standard bank accounts even
        # when a statement is missing, plus custom accounts with a bank history.
        is_bank = or_(
            Account.code.startswith("1002"),
            Account.is_cash.is_(True) & Account.name.contains("银行"),
            Account.id.in_(select(BankJournal.account_id)),
        )
        postings = postings.where(is_bank)
        balances = balances.where(is_bank)

    bank, books = defaultdict(list), defaultdict(list)
    for row, code in await db.execute(statements):
        bank[code].append(row)
    for entry, voucher, code in await db.execute(postings):
        books[code].append((entry, voucher))
    return {
        code: _match(
            bank[code], books[code], bank_opening=opening,
            voucher_opening=book_opening or Decimal("0"), voucher_closing=book_closing,
        )
        for code, opening, book_opening, book_closing in await db.execute(balances)
        if account_id or code in bank or code in books or opening or book_opening or book_closing
    }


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
