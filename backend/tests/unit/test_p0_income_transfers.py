"""Classify transfers by posted accounts, without relying on voucher text."""

from decimal import Decimal

import pytest

from app.api.v1.reports import income_statement
from app.models.account import Account
from app.models.period import AccountBalance
from app.models.voucher import VoucherEntry


@pytest.mark.parametrize(
    "code, kind, mixed, excluded",
    [
        ("410301", "equity", False, True),    # 本年利润 subaccount
        ("410301", "equity", True, False),    # payment bundled with a transfer
        ("4103", "asset", False, False),      # prefix alone is insufficient
        ("4001", "equity", False, False),     # other equity
        ("6001", "revenue", False, False),    # unmarked P&L-only reclassification
    ],
)
async def test_only_exclusive_profit_transfers_are_excluded(
    async_session, draft_voucher, code, kind, mixed, excluded,
):
    voucher = draft_voucher
    voucher.status = "posted"
    expense, credit = voucher.entries
    amount = expense.debit_amount
    if mixed:
        credit.credit_amount -= 10
        async_session.add(VoucherEntry(
            voucher_id=voucher.id, row_number=3, account_id=credit.account_id,
            summary="结转损益", debit_amount=0, credit_amount=10,
        ))
    credit.account = Account(code=code, type=kind, dc_type="C", name="测试科目", level=1)
    async_session.add(AccountBalance(
        account_id=expense.account_id, period_id=voucher.period_id, current_debit=amount,
    ))
    await async_session.commit()

    report = await income_statement(voucher.period_id, db=async_session)
    line = next(i for s in report.sections for i in s.items if i.name == "管理费用")
    expected = Decimal("0") if excluded else -amount
    assert (line.closing, line.opening) == (expected, expected)
