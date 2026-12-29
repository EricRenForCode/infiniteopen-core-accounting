"""The December income transfer and annual distribution may share one voucher."""

import pytest
from sqlalchemy import select

from app.models.account import Account
from app.models.period import AccountBalance, Period
from app.models.voucher import VoucherEntry
from tests.integration.test_p0_06_income_api import (
    _amounts, _audit_and_post, _close, _exported_profit, _income, _post,
)
from tests.unit.test_p0_03_openings import _entries, _save


@pytest.fixture
async def annual_book(async_session, test_accounts):
    cash, expense, _ = test_accounts
    december = Period(year=2026, month=12, status="open")
    revenue = Account(code="6001", name="主营业务收入", type="revenue", dc_type="C", level=1)
    profit = Account(code="4103", name="本年利润", type="equity", dc_type="C", level=1)
    retained = Account(code="4104", name="利润分配", type="equity", dc_type="C", level=1)
    async_session.add_all([december, revenue, profit, retained])
    await async_session.commit()
    return december, cash, expense, revenue, profit, retained


@pytest.mark.parametrize("opening, sales, cost", [(0, 100, 0), (80, 100, 30), (20, 30, 100), (50, 60, 60)])
async def test_combined_december_close_preserves_sales_profit_and_comparisons(
    client, auth_headers, auth_headers_user2, async_session, annual_book, opening, sales, cost,
):
    december, cash, expense, revenue, profit, retained = annual_book
    if opening:
        await _save(client, auth_headers, december.id, _entries(cash, profit, str(opening)))

    async def post(*lines):
        await _post(client, auth_headers, auth_headers_user2, december, lines)

    await post((cash, sales), (revenue, -sales))
    closing = [(revenue, sales), (profit, -sales)]
    if cost:
        await post((expense, cost), (cash, -cost))
        closing.extend([(profit, cost), (expense, -cost)])
    net = sales - cost
    annual = opening + net
    before = await _income(client, auth_headers, december)
    await post(*closing, (profit, annual), (retained, -annual))
    after = await _income(client, auth_headers, december)
    assert _amounts(after, "revenue") == {"closing": sales, "opening": sales}
    assert _amounts(after, "net_profit") == {"closing": net, "opening": net}
    assert after == before

    january = await _close(client, auth_headers, async_session, december)
    assert await async_session.scalar(select(AccountBalance.opening_credit - AccountBalance.opening_debit).where(
        AccountBalance.period_id == january.id, AccountBalance.account_id == retained.id,
    )) == annual
    await async_session.commit()
    assert await _income(client, auth_headers, december) == before
    assert await _exported_profit(client, auth_headers, december) == (net, net)
    report = await _income(client, auth_headers, january)
    assert _amounts(report, "net_profit") == {"prior": net, "closing": 0, "opening": 0}
    assert _amounts(report, "revenue") == {"prior": sales, "closing": 0, "opening": 0}


async def test_prior_month_accumulated_profit_and_december_sales_are_reported_once(
    client, auth_headers, auth_headers_user2, async_session, annual_book,
):
    december, cash, expense, revenue, profit, retained = annual_book
    november = Period(year=2026, month=11, status="open")
    async_session.add(november)
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, november, [
        (cash, 50), (expense, 25), (revenue, -75),
    ])
    await _post(client, auth_headers, auth_headers_user2, november, [
        (revenue, 75), (expense, -25), (profit, -50),
    ])
    await _close(client, auth_headers, async_session, november)
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, december, [(cash, 30), (revenue, -30)])
    await _post(client, auth_headers, auth_headers_user2, december, [
        (revenue, 30), (profit, -30), (profit, 80), (retained, -80),
    ])
    await _close(client, auth_headers, async_session, december)
    retained.is_enabled = False
    await async_session.commit()
    report = await _income(client, auth_headers, december)
    assert _amounts(report, "revenue") == {"prior": 75, "closing": 30, "opening": 105}
    assert _amounts(report, "net_profit") == {"prior": 50, "closing": 30, "opening": 80}
    assert await _exported_profit(client, auth_headers, december) == (30, 80)


async def test_combined_close_and_its_reversals_follow_custom_profit_and_distribution_accounts(
    client, auth_headers, auth_headers_user2, async_session, annual_book,
):
    december, cash, _, revenue, profit, retained = annual_book
    result = Account(code="RESULT", name="本年", type="equity", dc_type="C", level=2, parent_id=profit.id)
    target = Account(code="RETAINED", name="未分配", type="equity", dc_type="C", level=2, parent_id=retained.id)
    async_session.add_all([result, target])
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, december, [(cash, 100), (revenue, -100)])
    before = await _income(client, auth_headers, december)
    await _post(client, auth_headers, auth_headers_user2, december, [
        (target, -100), (result, 100), (revenue, 100), (result, -100),
    ])
    voucher_id = await async_session.scalar(select(VoucherEntry.voucher_id).where(VoucherEntry.account_id == target.id))
    await async_session.commit()
    assert await _income(client, auth_headers, december) == before
    for _ in range(2):
        draft = await client.post(f"/api/v1/vouchers/{voucher_id}/reverse", headers=auth_headers)
        assert draft.status_code == 201, draft.text
        voucher_id = draft.json()["id"]
        await _audit_and_post(client, auth_headers, auth_headers_user2, voucher_id)
        assert await _income(client, auth_headers, december) == before


@pytest.mark.parametrize("scenario", ["cash", "capital", "partial", "distribution_only", "outside_december"])
async def test_ambiguous_profit_distribution_vouchers_remain_business_activity(
    client, auth_headers, auth_headers_user2, async_session, annual_book, scenario,
):
    december, cash, _, revenue, profit, retained = annual_book
    capital = Account(code="4001", name="实收资本", type="equity", dc_type="C", level=1)
    async_session.add(capital)
    if scenario == "outside_december":
        december.month = 11
    await async_session.commit()
    lines = [(revenue, 100), (profit, -100), (profit, 100), (retained, -100)]
    if scenario in ("cash", "capital"):
        lines.extend([(cash if scenario == "cash" else capital, 30), (revenue, -30)])
    if scenario == "partial":
        # The 4104 amount cannot be traced to the opposite side of 4103.
        lines = [(revenue, 100), (profit, -10), (retained, -90)]
    if scenario == "distribution_only":
        lines = [(revenue, 100), (retained, -100)]
    await _post(client, auth_headers, auth_headers_user2, december, lines)
    report = await _income(client, auth_headers, december)
    expected = -70 if scenario in ("cash", "capital") else -100
    assert _amounts(report, "net_profit") == {"closing": expected, "opening": expected}
