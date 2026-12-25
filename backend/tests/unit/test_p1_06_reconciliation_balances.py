"""P1-06: statement net, opening and closing are independent quantities."""

from datetime import date
from decimal import Decimal as D
from uuid import uuid4

import pytest

from app.models.cashier import BankJournal
from app.models.voucher import Voucher, VoucherEntry
from app.services.bank_reconciliation import _match


@pytest.mark.parametrize("amount", [D("0"), D("-12.34"), D("105.01")])
def test_quiet_month_keeps_signed_opening_difference(amount):
    result = _match([], [], bank_opening=amount, voucher_opening=D(100), voucher_closing=D(100))
    assert result.reconciled_balance == 0
    assert result.bank_closing == amount
    assert result.opening_difference == result.closing_difference == D(100) - amount


def test_matched_movements_leave_existing_statement_offset_visible():
    day = date(2026, 6, 9)
    voucher = Voucher(id=uuid4(), date=day)
    entry = VoucherEntry(id=uuid4(), debit_amount=D(200), credit_amount=D(0))
    statement = BankJournal(
        id=uuid4(), date=day, summary="收款", debit=D(200), credit=D(0), balance=D(1150),
    )
    result = _match(
        [statement], [(entry, voucher)], bank_opening=D(1000),
        voucher_opening=D(1000), voucher_closing=D(1200),
    )
    assert len(result.matched) == 1 and result.reconciled_balance == 0
    assert result.bank_opening == 950 and result.bank_closing == 1150
    assert result.opening_difference == result.closing_difference == 50
