"""P0-02 — compare posts, detail ledger, balance snapshots and successive closes."""

import asyncio
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import select

from tests.review import voucher_action
from app.models.account import Account
from app.models.period import AccountBalance, CarryForward, Period
from app.models.voucher import Voucher


async def _open(client, headers, year, month):
    result = await client.post("/api/v1/periods", headers=headers, json={"year": year, "month": month})
    assert result.status_code == 201, result.text
    return result.json()


async def _voucher(client, maker, checker, period, debit, credit, amount, post=True):
    created = await client.post("/api/v1/vouchers", headers=maker, json={
        "date": f"{period['year']}-{period['month']:02d}-15",
        "period_id": period["id"],
        "entries": [
            {"row_number": 1, "account_id": str(debit.id), "summary": "测试", "debit_amount": amount},
            {"row_number": 2, "account_id": str(credit.id), "summary": "测试", "credit_amount": amount},
        ],
    })
    assert created.status_code == 201, created.text
    url = f"/api/v1/vouchers/{created.json()['id']}"
    submitted = await client.post(f"{url}/submit", headers=maker)
    assert submitted.status_code == 200, submitted.text
    audited = await voucher_action(client, f"{url}/audit", headers=checker)
    assert audited.status_code == 200, audited.text
    if post:
        posted = await voucher_action(client, f"{url}/post", headers=maker)
        assert posted.status_code == 200, posted.text
    return f"{url}/post"


async def _assert_balance(client, headers, db, period, account, expected):
    opening, debit, credit, closing = map(Decimal, expected)
    balance = await db.scalar(select(AccountBalance).where(
        AccountBalance.period_id == UUID(period["id"]), AccountBalance.account_id == account.id,
    ).execution_options(populate_existing=True))
    assert (balance.opening_debit - balance.opening_credit, balance.current_debit, balance.current_credit,
            balance.closing_debit - balance.closing_credit) == (opening, debit, credit, closing)
    ledger = await client.get(
        f"/api/v1/reports/detail-ledger/{account.id}", headers=headers, params={"period_id": period["id"]},
    )
    assert ledger.status_code == 200, ledger.text
    data = ledger.json()
    assert Decimal(data["current_debit"]) == debit
    assert Decimal(data["current_credit"]) == credit
    assert Decimal(data["closing_balance"]) == abs(closing)
    if closing:
        assert data["closing_direction"] == ("借" if closing > 0 else "贷")


@pytest.mark.parametrize("open_early", [True, False])
async def test_preopened_month_retains_its_own_postings_when_prior_month_closes(
    client, async_session, auth_headers, auth_headers_user2, test_accounts, open_early,
):
    cash, _, payable = test_accounts
    january = await _open(client, auth_headers, 2026, 1)
    if open_early:
        february = await _open(client, auth_headers, 2026, 2)
    await _voucher(client, auth_headers, auth_headers_user2, january, cash, payable, 100)
    if not open_early:
        february = await _open(client, auth_headers, 2026, 2)
    await _voucher(client, auth_headers, auth_headers_user2, february, cash, payable, 30)

    closed = await client.post(f"/api/v1/periods/{january['id']}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    retry = await client.post(f"/api/v1/periods/{january['id']}/close", headers=auth_headers)
    assert retry.status_code == 409, retry.text
    await _assert_balance(client, auth_headers, async_session, february, cash, (100, 30, 0, 130))
    await _assert_balance(client, auth_headers, async_session, february, payable, (-100, 0, 30, -130))


async def test_carry_through_multiple_open_months_across_year_boundary(
    client, async_session, auth_headers, auth_headers_user2, test_accounts,
):
    cash, expense, payable = test_accounts
    december = await _open(client, auth_headers, 2026, 12)
    january = await _open(client, auth_headers, 2027, 1)
    february = await _open(client, auth_headers, 2027, 2)
    await _voucher(client, auth_headers, auth_headers_user2, december, cash, payable, 100)
    await _voucher(client, auth_headers, auth_headers_user2, january, expense, cash, 120)
    await _voucher(client, auth_headers, auth_headers_user2, february, cash, payable, 20)

    result = await client.post(f"/api/v1/periods/{december['id']}/close", headers=auth_headers)
    assert result.status_code == 200, result.text
    await _assert_balance(client, auth_headers, async_session, january, cash, (100, 0, 120, -20))
    await _assert_balance(client, auth_headers, async_session, january, expense, (0, 120, 0, 120))
    await _assert_balance(client, auth_headers, async_session, february, cash, (-20, 20, 0, 0))
    await _assert_balance(client, auth_headers, async_session, february, expense, (120, 0, 0, 120))
    await _assert_balance(client, auth_headers, async_session, february, payable, (-100, 0, 20, -120))

    for period in (january, february):
        closed = await client.post(f"/api/v1/periods/{period['id']}/close", headers=auth_headers)
        assert closed.status_code == 200, closed.text
    current = await client.get("/api/v1/periods/current", headers=auth_headers)
    assert current.status_code == 200, current.text
    march = current.json()
    assert (march["year"], march["month"]) == (2027, 3)
    await _assert_balance(client, auth_headers, async_session, march, payable, (-120, 0, 0, -120))
    await _assert_balance(client, auth_headers, async_session, march, expense, (120, 0, 0, 120))


async def test_post_and_prior_close_concurrently(
    engine, client, async_session, auth_headers, auth_headers_user2, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires independent PostgreSQL row locks")
    cash, _, payable = test_accounts
    january = await _open(client, auth_headers, 2026, 1)
    february = await _open(client, auth_headers, 2026, 2)
    await _voucher(client, auth_headers, auth_headers_user2, january, cash, payable, 100)
    post_url = await _voucher(client, auth_headers, auth_headers_user2, february, cash, payable, 30, post=False)
    closed, posted = await asyncio.wait_for(asyncio.gather(
        client.post(f"/api/v1/periods/{january['id']}/close", headers=auth_headers),
        voucher_action(client, post_url, headers=auth_headers),
    ), timeout=15)
    assert closed.status_code == 200, closed.text
    assert posted.status_code == 200, posted.text
    await _assert_balance(client, auth_headers, async_session, february, cash, (100, 30, 0, 130))


async def test_concurrent_manual_and_automatic_creation_of_next_month(
    engine, client, async_session, auth_headers, auth_headers_user2, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires independent PostgreSQL transactions")
    cash, _, payable = test_accounts
    january = await _open(client, auth_headers, 2026, 1)
    await _voucher(client, auth_headers, auth_headers_user2, january, cash, payable, 100)
    closed, created = await asyncio.wait_for(asyncio.gather(
        client.post(f"/api/v1/periods/{january['id']}/close", headers=auth_headers),
        client.post("/api/v1/periods", headers=auth_headers, json={"year": 2026, "month": 2}),
    ), timeout=15)
    assert closed.status_code == 200, closed.text
    assert created.status_code in (201, 409), created.text
    february, = (await async_session.scalars(select(Period).where(Period.month == 2))).all()
    await _assert_balance(client, auth_headers, async_session, {"id": str(february.id)}, cash, (100, 0, 0, 100))


@pytest.mark.parametrize("scenario", ["preopened", "reopened", "concurrent"])
async def test_carry_waits_for_prior_close_and_uses_final_openings(
    engine, client, async_session, auth_headers, auth_headers_user2, test_cash_account, scenario,
):
    if scenario == "concurrent" and engine.dialect.name != "postgresql":
        pytest.skip("Requires independent PostgreSQL transactions")

    revenue = Account(code="6001", name="主营业务收入", type="revenue", level=1, dc_type="C")
    profit = Account(code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    async_session.add_all([revenue, profit])
    await async_session.commit()
    template = await client.post("/api/v1/carry-forward/templates", headers=auth_headers, json={
        "name": "结转损益", "rules": {"from_accounts": [str(revenue.id)], "to_account": str(profit.id)},
    })
    assert template.status_code == 201, template.text

    async def carry(period):
        return await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
            "period_id": period["id"], "template_ids": [template.json()["id"]],
        })

    june = await _open(client, auth_headers, 2026, 6)
    await _voucher(client, auth_headers, auth_headers_user2, june, test_cash_account, revenue, 1000)
    july = await _open(client, auth_headers, 2026, 7)
    june_url = f"/api/v1/periods/{june['id']}"
    if scenario == "reopened":
        for action in ["close", "reopen"]:
            response = await client.post(f"{june_url}/{action}", headers=auth_headers)
            assert response.status_code == 200, response.text
    await _voucher(client, auth_headers, auth_headers_user2, july, test_cash_account, revenue, 400)

    early = await carry(july)
    assert early.status_code == 409, early.text
    assert "请先结账 2026 年 6 月" in early.json()["error"]["message"]
    assert await async_session.scalar(select(CarryForward.id)) is None
    assert await async_session.scalar(select(Voucher.id).where(Voucher.source == "template")) is None
    opening = 0 if scenario == "reopened" else -1000
    await _assert_balance(client, auth_headers, async_session, july, revenue, (opening, 0, 400, opening - 400))
    await async_session.commit()

    assert (await carry(june)).json()["executed"] == 1
    close = client.post(f"{june_url}/close", headers=auth_headers)
    if scenario == "concurrent":
        closed, result = await asyncio.wait_for(asyncio.gather(close, carry(july)), timeout=15)
        if result.status_code == 409:  # July obtained the calendar lock first.
            assert "请先结账" in result.json()["error"]["message"]
            result = await carry(july)
    else:
        closed, result = await close, await carry(july)
    assert closed.status_code == 200, closed.text
    assert result.status_code == 200 and result.json()["executed"] == 1, result.text

    closed = await client.post(f"/api/v1/periods/{july['id']}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    august = (await client.get("/api/v1/periods/current", headers=auth_headers)).json()
    assert (august["year"], august["month"]) == (2026, 8)
    await _assert_balance(client, auth_headers, async_session, july, revenue, (0, 400, 400, 0))
    await _assert_balance(client, auth_headers, async_session, july, profit, (-1000, 0, 400, -1400))
    await _assert_balance(client, auth_headers, async_session, august, revenue, (0, 0, 0, 0))
    await _assert_balance(client, auth_headers, async_session, august, profit, (-1400, 0, 0, -1400))
