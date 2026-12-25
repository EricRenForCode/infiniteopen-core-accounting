"""Profit considers signed activity, including snapshot-only history."""

from decimal import Decimal

import pytest

from app.api.v1.reports import income_statement
from app.models.account import Account
from app.models.period import AccountBalance, CarryForward, CarryTemplate, Period


def _lines(report):
    return {item.name: item for section in report.sections for item in section.items}


async def test_year_to_date_uses_each_month_once_and_excludes_future_activity(
    async_session, test_period, test_expense_account,
):
    periods = [Period(year=2026, month=month) for month in (1, 5, 7)]
    async_session.add_all(periods)
    await async_session.flush()
    january, may, july = periods
    # June has a refund, May an expense. January still counts despite gaps.
    for period, debit, credit in (
        (january, 20, 0), (may, 300, 0), (test_period, 0, 100), (july, 1000, 0),
    ):
        async_session.add(AccountBalance(
            period_id=period.id, account_id=test_expense_account.id,
            current_debit=debit, current_credit=credit,
        ))
    await async_session.commit()

    report = await income_statement(test_period.id, db=async_session)
    expense = _lines(report)["管理费用"]
    assert (expense.closing, expense.prior, expense.opening) == (100, -300, -220)
    for key in ("operating_profit", "net_profit"):
        assert {k: Decimal(v) for k, v in report.totals[key].items()} == {
            "closing": 100, "prior": -300, "opening": -220,
        }


async def test_specific_lines_precede_fallback_and_distinguish_operating_profit(
    async_session, test_period,
):
    for code, kind, amount in [
        ("6001", "revenue", 100), ("6111", "revenue", 40), ("6301", "revenue", 17),
        ("6711", "expense", -4), ("680101", "expense", -3), ("6899", "expense", -20),
    ]:
        account = Account(code=code, name=code, level=1, type=kind, dc_type="C" if amount > 0 else "D")
        async_session.add(account)
        await async_session.flush()
        async_session.add(AccountBalance(
            period_id=test_period.id, account_id=account.id,
            current_debit=max(-amount, 0), current_credit=max(amount, 0),
        ))
    await async_session.commit()

    report = await income_statement(test_period.id, db=async_session)
    items = _lines(report)
    assert items["其他费用"].closing == -20
    assert items["营业外支出"].closing == -4
    assert items["所得税费用"].closing == -3
    assert items["投资收益"].closing == 40
    assert items["营业外收入"].closing == 17
    assert Decimal(report.totals["revenue"]["closing"]) == 100
    assert Decimal(report.totals["operating_profit"]["closing"]) == 120
    assert Decimal(report.totals["net_profit"]["closing"]) == 130
    assert "prior" not in report.totals["net_profit"]


@pytest.mark.parametrize("status, linked", [("posted", False), ("draft", True), ("audited", True)])
async def test_ordinary_template_and_unposted_carry_do_not_remove_activity(
    async_session, draft_voucher, status, linked,
):
    draft_voucher.source = "template"
    draft_voucher.status = status
    expense, cash = draft_voucher.entries
    async_session.add(AccountBalance(
        period_id=draft_voucher.period_id, account_id=expense.account_id,
        current_debit=expense.debit_amount,
    ))
    if linked:
        template = CarryTemplate(name="结转", rules={})
        async_session.add(template)
        await async_session.flush()
        async_session.add(CarryForward(
            period_id=draft_voucher.period_id, template_id=template.id, voucher_id=draft_voucher.id,
            from_account_id=expense.account_id, to_account_id=cash.account_id, amount=expense.debit_amount,
        ))
    await async_session.commit()

    report = await income_statement(draft_voucher.period_id, db=async_session)
    assert _lines(report)["管理费用"].closing == -expense.debit_amount
