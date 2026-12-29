"""End-to-end cash attribution, including linked historical reversals."""

from decimal import Decimal
from io import BytesIO
from uuid import UUID

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from tests.review import voucher_action
from app.models.account import Account
from app.models.period import Period
from app.models.voucher import Voucher


SALES = "销售商品、提供劳务收到的现金"
PAYMENT = "购买商品、接受劳务支付的现金"
EQUIPMENT = "购建固定资产、无形资产支付的现金"
BORROW = "取得借款收到的现金"
REPAY = "偿还债务支付的现金"


@pytest.fixture
async def book(client, async_session, auth_headers, auth_headers_user2, test_accounts, test_period):
    accounts = {a.code: a for a in test_accounts}
    for code, kind, name in [
        ("100201", "asset", "银行存款"), ("1601", "asset", "固定资产"),
        ("2001", "liability", "短期借款"), ("6001", "revenue", "收入"),
    ]:
        accounts[code] = Account(
            code=code, name=name, type=kind, level=1, is_cash=code == "100201",
            dc_type="D" if kind == "asset" else "C",
        )
        async_session.add(accounts[code])
    await async_session.commit()

    async def approve(vid):
        for action, headers in (
            ("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers),
        ):
            response = await voucher_action(client, f"/api/v1/vouchers/{vid}/{action}", headers=headers)
            assert response.status_code == 200, response.text

    async def post(summary, lines, period=test_period):
        result = await client.post("/api/v1/vouchers", headers=auth_headers, json={
            "period_id": str(period.id), "date": f"{period.year}-{period.month:02}-09",
            "entries": [
                {"row_number": i, "account_id": str(accounts[code].id), "summary": summary,
                 "debit_amount": max(amount, 0), "credit_amount": max(-amount, 0)}
                for i, (code, amount) in enumerate(lines, 1)
            ],
        })
        assert result.status_code == 201, result.text
        await approve(result.json()["id"])
        return result.json()

    async def statement(expected_net, period=test_period):
        response = await client.get(
            "/api/v1/statements/cash-flow", headers=auth_headers, params={"period_id": str(period.id)},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        items = {i["name"]: Decimal(i["closing"]) for s in data["sections"] for i in s["items"]}
        net = Decimal(data["totals"]["net_increase"]["closing"])
        assert net == expected_net == sum(items.values())
        assert net == sum(Decimal(s["subtotal"]["closing"]) for s in data["sections"])
        return items

    return post, approve, statement


@pytest.mark.parametrize("loan,machine", [
    ("周转资金到账", "购入电脑"), ("借款到账", "购入固定资产"), ("购入固定资产", "借款到账"),
])
async def test_cash_rows_stable_under_summary_changes(book, loan, machine):
    post, _, statement = book
    await post(loan, [("100201", 1000), ("2001", -1000)])
    await post(machine, [("100201", -300), ("1601", 300)])
    before = await statement(700)
    assert before[BORROW] == 1000 and before[EQUIPMENT] == -300
    assert before[SALES] == before[PAYMENT] == 0
    await post("银行取现及手续费", [("1001", 200), ("6602", 5), ("100201", -205)])
    assert await statement(695) == {**before, PAYMENT: -5}


async def test_posted_full_reversal_removes_sales_without_creating_a_purchase(
    book, client, auth_headers,
):
    post, approve, statement = book
    original = await post("销售", [("100201", 1200), ("6001", -1200)])
    response = await client.post(f"/api/v1/vouchers/{original['id']}/reverse", headers=auth_headers)
    assert response.status_code == 201, response.text
    assert (await statement(1200))[SALES] == 1200
    await approve(response.json()["id"])
    assert all(value == 0 for value in (await statement(0)).values())


async def test_prior_period_source_is_not_added_or_rewritten(
    book, client, async_session, auth_headers, test_period,
):
    post, _, statement = book
    june = await post("收到借款", [("100201", 1000), ("2001", -1000)])
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    before = await statement(1000)
    july = await async_session.scalar(select(Period).where(Period.year == 2026, Period.month == 7))
    offset = await post("更正上月错账", [("100201", -1000), ("2001", 1000)], july)
    assert (await statement(-1000, july))[REPAY] == -1000
    # Reproduce a historical cross-period link. Current interactive reversals
    # only allow the original period, and this test does not relax that rule.
    original = await async_session.get(Voucher, UUID(june["id"]))
    reverse = await async_session.get(Voucher, UUID(offset["id"]))
    original.status = "reversed"
    reverse.reversed_voucher_id, reverse.reversal_type = original.id, "full"
    await async_session.commit()
    assert await statement(1000) == before
    items = await statement(-1000, july)
    assert items[BORROW] == -1000 and items[REPAY] == 0


async def test_unassigned_amount_is_visible_in_statement_and_excel(
    book, client, auth_headers, test_period,
):
    post, approve, statement = book
    purchase = await post("分期付款", [
        ("1601", 300), ("6602", 50), ("100201", -150), ("2202", -200),
    ])
    name = f"待核对付款（凭证 {purchase['voucher_no']}）"
    items = await statement(-150)
    assert items[name] == -150 and items[EQUIPMENT] == items[PAYMENT] == 0
    exported = await client.post("/api/v1/statements/export", headers=auth_headers, json={
        "type": "cash_flow", "format": "excel", "period_id": str(test_period.id),
    })
    assert exported.status_code == 200, exported.text
    rows = load_workbook(BytesIO(exported.content), data_only=True).active.values
    assert any(str(row[0]).strip() == name and Decimal(str(row[1])) == -150 for row in rows)

    reverse = await client.post(f"/api/v1/vouchers/{purchase['id']}/reverse", headers=auth_headers)
    assert reverse.status_code == 201, reverse.text
    await approve(reverse.json()["id"])
    assert name not in await statement(0)
