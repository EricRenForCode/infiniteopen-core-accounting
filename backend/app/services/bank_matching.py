"""Pure bank matching, shared between interactive reconciliation and month-end checks."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.models.cashier import BankJournal, BankReconciliationMatch
from app.models.voucher import Voucher, VoucherEntry
from app.schemas.cashier import BankReconcileMatch, BankReconcileResponse

Posting = tuple[VoucherEntry, Voucher]
Movement = tuple[UUID, date, Decimal, Decimal]


def _candidates(
    source: Sequence[Movement], target: Iterable[Movement],
) -> dict[UUID, UUID | None]:
    """Missing key = no candidate, None = ambiguous. Never enumerate all pairs."""
    # Count up to two per day. Even thousands of identical transactions then
    # take bounded work per source row and cannot be resolved by input order.
    by_day = defaultdict(list)
    for key, day, debit, credit in target:
        group = by_day[day.toordinal(), debit, credit]
        if len(group) < 2:
            group.append(key)
    result = {}
    for key, day, debit, credit in source:
        hits = []
        for offset in range(-3, 4):
            hits.extend(by_day.get((day.toordinal() + offset, debit, credit), ()))
            if len(hits) > 1:
                break
        if hits:
            result[key] = hits[0] if len(hits) == 1 else None
    return result


def _match(
    bank: list[BankJournal], books: list[Posting],
    *, bank_opening: Decimal, voucher_opening: Decimal, voucher_closing: Decimal | None,
    records: Sequence[BankReconciliationMatch] = (),
) -> BankReconcileResponse:
    """Reserve explicit pairs, then recheck automatic matches for bilateral uniqueness."""
    matched = []
    used_bank, used_books = set(), set()
    postings = {e.id: (e, v) for e, v in books}
    statements = {r.id: r for r in bank}
    blocked_bank, blocked_books = set(), set()

    def record(row, entry, voucher, source):
        used_bank.add(row.id)
        used_books.add(entry.id)
        matched.append(BankReconcileMatch(
            bank_entry_id=row.id, voucher_entry_id=entry.id, date=row.date,
            amount=row.debit or row.credit, description=row.summary,
            source=source, direction="debit" if row.debit else "credit",
            counterparty=row.counterparty or "", serial_no=row.serial_no or "",
            voucher_no=voucher.voucher_no or "", voucher_date=voucher.date,
            voucher_summary=entry.summary or "", row_number=entry.row_number or 0,
        ))

    for link in records:
        if link.release_reason == "manual":
            blocked_bank.add(link.bank_entry_id)
            blocked_books.add(link.voucher_entry_id)
        if link.released_at or link.source == "auto" or link.voucher_entry_id not in postings:
            continue
        row = statements[link.bank_entry_id]
        entry, voucher = postings[link.voucher_entry_id]
        if (row.voucher_id, row.debit, row.credit) == (voucher.id, entry.debit_amount, entry.credit_amount):
            record(row, entry, voucher, link.source)

    # BankJournal.voucher_id is also populated by older imports without an
    # entry-level link. One voucher can contain several identical bank lines.
    explicit = defaultdict(list)
    claims = defaultdict(list)
    reserved_books = set()
    for entry, voucher in books:
        if entry.id not in used_books:
            explicit[voucher.id, entry.debit_amount, entry.credit_amount].append((entry, voucher))
    for row in bank:
        if row.voucher_id and row.id not in used_bank:
            claims[row.voucher_id, row.debit, row.credit].append(row)
    for key, rows in claims.items():
        candidates = explicit[key]
        if len(candidates) == len(rows) == 1:
            record(rows[0], *candidates[0], "import")
        else:
            # Preserve the original voucher without inventing a line number
            # or letting an unrelated receipt take a line from that voucher.
            reserved_books.update(e.id for e, _ in candidates)

    free_bank = [
        (row.id, row.date, row.debit, row.credit)
        for row in bank if not row.voucher_id and row.id not in blocked_bank
    ]
    free_books = [
        (entry.id, voucher.date, entry.debit_amount, entry.credit_amount)
        for entry, voucher in books
        if entry.id not in used_books and entry.id not in blocked_books and entry.id not in reserved_books
    ]
    forward = _candidates(free_bank, free_books)
    reverse = _candidates(free_books, free_bank)
    for row_id, entry_id in forward.items():
        if entry_id and reverse.get(entry_id) == row_id:
            record(statements[row_id], *postings[entry_id], "auto")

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
             "summary": row.summary, "counterparty": row.counterparty or "", "serial_no": row.serial_no or "",
             "direction": "debit" if row.debit else "credit", "auto_blocked": row.id in blocked_bank,
             "reserved_voucher_id": str(row.voucher_id) if row.voucher_id else None,
             "ambiguous": bool(row.voucher_id) or row.id in forward}
            for row in bank if row.id not in used_bank
        ],
        voucher_only=[
            {"id": str(entry.id), "date": str(voucher.date), "voucher_no": voucher.voucher_no,
             "amount": str(entry.debit_amount or entry.credit_amount), "summary": entry.summary,
             "direction": "debit" if entry.debit_amount else "credit", "row_number": entry.row_number,
             "reserved_voucher_id": str(voucher.id) if entry.id in reserved_books else None,
             "auto_blocked": entry.id in blocked_books, "ambiguous": entry.id in reserved_books or entry.id in reverse}
            for entry, voucher in books if entry.id not in used_books
        ],
        bank_balance=bank_total, voucher_balance=book_total,
        reconciled_balance=book_total - bank_total,
        bank_opening=bank_opening, voucher_opening=voucher_opening,
        bank_closing=bank_closing, voucher_closing=voucher_closing,
        opening_difference=voucher_opening - bank_opening,
        closing_difference=voucher_closing - bank_closing,
    )
