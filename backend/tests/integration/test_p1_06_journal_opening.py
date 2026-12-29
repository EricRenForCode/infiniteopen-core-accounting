"""P1-06: trace the initial balances through journal entry and bank reconciliation."""

from decimal import Decimal as D

import pytest

from tests.review import voucher_action
from app.models.account import Account

API = "/api/v1"
CASH = API + "/cash-journals"
BANK = API + "/bank-journals"
DAY = "2026-06-09"


@pytest.fixture
async def funds(client, async_session, auth_headers, test_period, test_accounts):
    bank = Account(code="100201", name="基本户", type="asset", dc_type="D", level=2, is_cash=True)
    async_session.add(bank)
    await async_session.commit()
    cash, _, other = test_accounts
    result = await client.put(
        f"{API}/periods/{test_period.id}/opening-balances", headers=auth_headers,
        json={"entries": [
            {"account_id": str(cash.id), "opening_debit": 300},
            {"account_id": str(bank.id), "opening_debit": 1000},
            {"account_id": str(other.id), "opening_credit": 1300},
        ]},
    )
    assert result.status_code == 200, result.text
    return tuple({"period_id": str(test_period.id), "account_id": str(a.id)} for a in (cash, bank))


async def post_receipt(client, maker, reviewer, scope, other, amount):
    result = await client.post(f"{API}/vouchers", headers=maker, json={
        "date": DAY, "period_id": scope["period_id"],
        "entries": [
            {"account_id": scope["account_id"], "row_number": 1, "summary": "收款", "debit_amount": amount},
            {"account_id": str(other.id), "row_number": 2, "summary": "押金", "credit_amount": amount},
        ],
    })
    assert result.status_code == 201, result.text
    vid = result.json()["id"]
    for action, headers in [("submit", maker), ("audit", reviewer), ("post", maker)]:
        result = await voucher_action(client, f"{API}/vouchers/{vid}/{action}", headers=headers)
        assert result.status_code == 200, result.text
    return {"date": DAY, "debit": amount, "voucher_id": vid, "summary": "收款"}


async def get_book(client, headers, path, params, opening, closing):
    response = await client.get(path, params=params, headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert (D(data["opening_balance"]), D(data["closing_balance"])) == (opening, closing)
    return data


async def check(client, headers, scope):
    response = await client.get(
        f"{API}/carry-forward/check", params={"period_id": scope["period_id"]}, headers=headers,
    )
    assert response.status_code == 200, response.text
    return next(x for x in response.json()["checks"] if x["id"] == 6)


async def test_cash_and_bank_take_initial_balances_once(
    client, auth_headers, auth_headers_user2, funds, test_liability_account,
):
    cash, bank = funds
    await get_book(client, auth_headers, CASH, {"account_id": cash["account_id"], "date_to": "2026-05-31"}, 0, 0)
    await get_book(client, auth_headers, CASH, {"account_id": cash["account_id"]}, 300, 300)
    empty = await get_book(client, auth_headers, CASH, cash, 300, 300)
    assert empty["can_set_opening"]
    await get_book(client, auth_headers, BANK, bank, 1000, 1000)
    for params, amount in [(cash, 100), (bank, 200)]:
        row = await post_receipt(
            client, auth_headers, auth_headers_user2, params, test_liability_account, amount,
        )
        if params == cash:
            result = await client.post(CASH, headers=auth_headers, params=params, json={
                **row, "account_id": cash["account_id"],
            })
            assert result.status_code == 201 and D(result.json()["balance"]) == 400
        else:
            result = await client.post(f"{BANK}/import", headers=auth_headers, json={**bank, "rows": [row]})
            assert result.status_code == 200, result.text
    await get_book(client, auth_headers, CASH, cash, 300, 400)
    book = await get_book(client, auth_headers, BANK, bank, 1000, 1200)
    assert not book["can_set_opening"]
    recon = (await client.post(f"{API}/bank-reconcile", headers=auth_headers, json=bank)).json()
    assert D(recon["bank_balance"]) == D(recon["voucher_balance"]) == 200
    assert D(recon["bank_closing"]) == D(recon["voucher_closing"]) == 1200
    assert D(recon["closing_difference"]) == 0
    assert "仍需" in (await check(client, auth_headers, bank))["detail"]


async def test_statement_opening_can_differ_even_with_all_movements_matched(
    client, auth_headers, auth_headers_user2, funds, test_liability_account,
):
    _, bank = funds
    row = await post_receipt(client, auth_headers, auth_headers_user2, bank, test_liability_account, 200)
    response = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **bank, "rows": [row], "opening_balance": "950.00",
    })
    assert response.status_code == 200, response.text
    overwrite = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **bank, "rows": [{"date": DAY, "credit": 20, "summary": "付款"}], "opening_balance": 0,
    })
    assert overwrite.status_code == 409
    await get_book(client, auth_headers, BANK, {**bank, "date_to": "2026-06-08"}, 950, 950)
    await get_book(client, auth_headers, BANK, {**bank, "date_from": "2026-06-10"}, 1150, 1150)
    recon = (await client.post(f"{API}/bank-reconcile", headers=auth_headers, json=bank)).json()
    assert len(recon["matched"]) == 1 and D(recon["reconciled_balance"]) == 0
    assert D(recon["opening_difference"]) == D(recon["closing_difference"]) == 50
    warning = await check(client, auth_headers, bank)
    assert warning["status"] == "warn" and "期末差额 50.00" in warning["detail"]
    close = await client.post(f"{API}/periods/{bank['period_id']}/close", headers=auth_headers)
    assert close.status_code == 200, close.text
    july = (await client.get(f"{API}/periods/current", headers=auth_headers)).json()
    next_bank = {**bank, "period_id": july["id"]}
    await get_book(client, auth_headers, BANK, next_bank, 1150, 1150)
    assert (await check(client, auth_headers, next_bank))["status"] == "warn"


async def test_absent_and_zero_prior_statements_do_not_absorb_ledger_activity(
    client, auth_headers, auth_headers_user2, funds, test_liability_account,
):
    cash, bank = funds
    await post_receipt(client, auth_headers, auth_headers_user2, bank, test_liability_account, 200)
    initial = await client.post(CASH, headers=auth_headers, params=cash, json={
        "account_id": cash["account_id"], "date": DAY, "summary": "付现", "credit": 100,
        "opening_balance": 100,
    })
    assert initial.status_code == 201 and D(initial.json()["balance"]) == 0
    close = await client.post(f"{API}/periods/{bank['period_id']}/close", headers=auth_headers)
    assert close.status_code == 200, close.text
    july = (await client.get(f"{API}/periods/current", headers=auth_headers)).json()["id"]
    await get_book(client, auth_headers, CASH, {**cash, "period_id": july}, 0, 0)
    next_bank = {**bank, "period_id": july}
    await get_book(client, auth_headers, BANK, next_bank, 1000, 1000)
    warning = await check(client, auth_headers, next_bank)
    assert warning["status"] == "warn" and "期初差额 200.00" in warning["detail"]
