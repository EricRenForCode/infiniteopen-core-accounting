"""Open item estimation preserves actual activity separately."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from app.services.aux_aging import AgingLine, age_balances


TODAY = date(2026, 7, 11)


def line(account, age, amount, reverse=None):
    return AgingLine(account, uuid4(), reverse, TODAY - timedelta(days=age), Decimal(amount))


def test_fifo_is_per_account_without_netting_payables_against_receivables():
    ar, ap = uuid4(), uuid4()
    rows = [
        line(ar, 110, "600.20"), line(ar, 32, "500.15"), line(ar, 1, "-800.10"),
        line(ap, 43, "-320"), line(ap, 0, "120"), line(ap, -1, "500"),
    ]
    recent, previous, old, *_ = age_balances(rows, TODAY)
    assert (recent.count, recent.amount, recent.movement_amount) == (2, 0, Decimal("-680.10"))
    assert (previous.debit, previous.credit, previous.amount) == (
        Decimal("300.25"), 200, Decimal("100.25"),
    )
    assert old.amount == 0 and old.movement_amount == Decimal("600.20")


def test_posted_reversal_cancels_its_own_invoice_not_an_older_lot():
    account = uuid4()
    original = line(account, 9, 450)
    rows = [
        line(account, 9, -450, original.voucher_id),
        line(account, 365, 500),
        original,
    ]
    buckets = age_balances(rows, TODAY)
    assert [b.amount for b in buckets] == [0, 0, 0, 500, 0]
    assert buckets[0].count == 2


def test_boundaries_exclude_future_and_keep_excess_credit_on_its_own_date():
    account = uuid4()
    rows = [line(account, d, -1) for d in (0, 30, 31, 90, 91, 180, 181, 365, 366, -1)]
    rows.append(line(account, 0, 1))
    buckets = age_balances(rows, TODAY)
    assert [b.count for b in buckets] == [3, 2, 2, 2, 1]
    assert [b.credit for b in buckets] == [2, 2, 2, 2, 0]
    assert sum(b.amount for b in buckets) == -8
