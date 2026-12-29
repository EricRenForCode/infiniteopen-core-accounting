"""Income grouping follows a standard ancestor even for arbitrary detail codes."""

from decimal import Decimal

from app.models.account import Account
from tests.integration.test_p0_06_income_api import _amounts, _carry, _close, _income, _post


async def test_income_hierarchy_survives_transfer_and_next_month_comparison(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_cash_account,
):
    revenue = Account(code="6001", name="主营业务收入", type="revenue", level=1, dc_type="C")
    sales = Account(code="SALES", name="产品收入", type="revenue", level=2, dc_type="C", parent=revenue)
    product = Account(code="01", name="产品一", type="revenue", level=3, dc_type="C", parent=sales)
    cost = Account(code="6401", name="主营业务成本", type="expense", level=1, dc_type="D")
    detail = Account(code="COST", name="产品成本", type="expense", level=2, dc_type="D", parent=cost)
    profit = Account(code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    async_session.add_all([product, detail, profit])
    await async_session.commit()

    await _post(client, auth_headers, auth_headers_user2, test_period, [
        (test_cash_account, 700), (detail, 300), (product, -1000),
    ])
    before = await _income(client, auth_headers, test_period)
    lines = {i["name"]: Decimal(i["closing"]) for s in before["sections"] for i in s["items"]}
    assert lines["营业收入"] == 1000 and lines["营业成本"] == -300
    assert lines["其他收益"] == lines["其他费用"] == 0
    assert _amounts(before, "revenue") == {"closing": 1000, "opening": 1000}
    assert _amounts(before, "net_profit") == {"closing": 700, "opening": 700}
    await _carry(client, auth_headers, test_period, [product, detail], profit)
    assert await _income(client, auth_headers, test_period) == before
    following = await _close(client, auth_headers, async_session, test_period)
    product.is_enabled = False
    await async_session.commit()
    after = await _income(client, auth_headers, following)
    assert _amounts(after, "revenue") == {"closing": 0, "prior": 1000, "opening": 1000}
    assert _amounts(after, "net_profit") == {"closing": 0, "prior": 700, "opening": 700}
