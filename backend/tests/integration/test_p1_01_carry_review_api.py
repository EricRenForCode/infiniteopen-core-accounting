"""A successful preflight is not a substitute for rechecking at close."""

import pytest
from sqlalchemy import select

from app.core.security import create_access_token
from app.models.account import Account
from app.models.period import AccountBalance, CarryForward, Period
from tests.integration.test_p0_06_income_api import _audit_and_post, _post


@pytest.fixture
async def books(client, auth_headers, auth_headers_user2, test_accounts, async_session, test_period):
    cash, expense, _ = test_accounts
    income = Account(code="6001", name="收入", type="revenue", level=1, dc_type="C")
    profit = Account(code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    async_session.add_all([income, profit])
    await async_session.commit()

    class Books:
        async def sale(self, amount):
            await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, amount), (income, -amount)])

        async def spend(self, amount):
            await _post(client, auth_headers, auth_headers_user2, test_period, [(expense, amount), (cash, -amount)])

        async def template(self, name="收入", source=None, **policy):
            res = await client.post("/api/v1/carry-forward/templates", headers=auth_headers, json={
                "name": name,
                "rules": {"from_accounts": [str((source or income).id)], "to_account": str(profit.id), **policy},
            })
            assert res.status_code == 201, res.text
            return res.json()["id"]

        async def carry(self, template):
            res = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
                "period_id": str(test_period.id), "template_ids": [template],
            })
            assert res.status_code == 200, res.text
            return res.json()["executed"]

        async def check(self, expected, token=None):
            method, path = ("POST", "ai/period/check") if token else ("GET", "carry-forward/check")
            res = await client.request(
                method, "/api/v1/" + path, params={"period_id": str(test_period.id)},
                headers={"Authorization": f"Bearer {token}"} if token else auth_headers,
            )
            assert res.status_code == 200, res.text
            report = res.json()
            item = next(c for c in report["checks"] if c["id"] == 7)
            assert item["status"] == expected, report
            assert report["can_close"] is (expected != "fail")
            return item["items"]

        async def close(self, status):
            res = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
            assert res.status_code == status, res.text
            if status == 409:
                assert "必做结转" in res.text
                assert await async_session.scalar(select(Period.id).where(Period.month == 7)) is None
                await async_session.commit()

    return Books()


async def test_post_after_carry_requires_rerun_even_after_successful_check(books, async_session, test_user):
    await books.sale(800)
    template = await books.template()
    assert await books.carry(template) == 1
    await books.check("pass")
    await books.sale(100)
    await books.close(409)
    pending = await books.check("fail")
    assert "100.00 元" in pending[0]
    limited = create_access_token(
        user_id=str(test_user.id), username=test_user.username, role="viewer", permissions=["ai:use"],
    )
    assert "100.00" not in str(await books.check("fail", limited))
    assert await books.carry(template) == 1
    assert await books.carry(template) == 0
    await books.check("pass")
    await books.close(200)
    assert await async_session.scalar(
        select(AccountBalance.closing_credit).join(Account).join(Period, AccountBalance.period_id == Period.id)
        .where(Account.code == "4103", Period.month == 6)
    ) == 900


async def test_repeated_revenue_does_not_mask_omitted_expense(books, test_accounts):
    await books.sale(800)
    await books.spend(200)
    revenue = await books.template()
    expense = await books.template("费用", test_accounts[1])
    await books.carry(revenue)
    await books.sale(100)
    await books.carry(revenue)
    pending, = await books.check("fail")
    assert "费用" in pending and "200.00 元" in pending
    await books.close(409)
    await books.carry(expense)
    await books.check("pass")
    await books.close(200)


async def test_reversal_reopens_residual_until_reversed_again(
    books, client, auth_headers, auth_headers_user2, async_session,
):
    await books.sale(450)
    await books.carry(await books.template())
    voucher_id = await async_session.scalar(select(CarryForward.voucher_id))
    await async_session.commit()
    for expected in ["fail", "pass"]:
        reverse = await client.post(f"/api/v1/vouchers/{voucher_id}/reverse", headers=auth_headers)
        assert reverse.status_code == 201, reverse.text
        voucher_id = reverse.json()["id"]
        await _audit_and_post(client, auth_headers, auth_headers_user2, voucher_id)
        items = await books.check(expected)
        if expected == "fail":
            assert "450.00 元" in items[0]
            await books.close(409)
    await books.close(200)


async def test_explicit_optional_and_inventory_not_enrolled_in_profit_close(books, test_accounts):
    await books.sale(800)
    await books.spend(200)
    await books.template("费用", test_accounts[1], required_on_close=False)
    await books.template("非损益来源", test_accounts[0])
    await books.carry(await books.template())
    pending = await books.check("warn")
    assert len(pending) == 2
    await books.close(200)


async def test_required_rule_blocks_first_omission_but_zero_needs_no_voucher(books):
    await books.template(required_on_close=True)
    await books.check("pass")
    await books.sale(100)
    await books.check("fail")
    await books.close(409)


async def test_required_must_be_boolean_on_create_and_update(books, client, auth_headers):
    template = await books.template()
    for method, path in [("POST", ""), ("PUT", "/" + template)]:
        res = await client.request(method, "/api/v1/carry-forward/templates" + path, headers=auth_headers,
                                   json={"name": "收入", "rules": {"required_on_close": "false"}})
        assert res.status_code == 400
