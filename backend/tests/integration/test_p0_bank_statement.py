"""Independent cross-check of statement totals against the locked journal."""

import asyncio
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import func, select

from tests.review import voucher_action
from app.models.account import Account
from app.models.cashier import BankJournal
from app.models.period import AccountBalance, Period
from app.models.voucher import Voucher


BANK = "/api/v1/bank-journals"


@pytest.fixture
async def scope(async_session, test_period):
    account = Account(code="100201", name="测试基本户", level=2, type="asset", dc_type="D", is_cash=True)
    async_session.add(account)
    await async_session.commit()
    return {"period_id": str(test_period.id), "account_id": str(account.id)}


async def test_statement_checks_every_balance_and_rolls_back_whole_batch(
    client, auth_headers, scope, async_session,
):
    # The end balance is right, but a middle balance is off by a cent.
    rows = [
        {"date": "2026-06-04", "credit": "95.05", "summary": "办公用品", "statement_balance": "4.96"},
        {"date": "2026-06-04", "credit": "4.95", "summary": "手续费", "statement_balance": "0"},
    ]
    request = {**scope, "opening_balance": "100", "rows": rows}
    rejected = await client.post(f"{BANK}/import", headers=auth_headers, json=request)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "BANK_STATEMENT_BALANCE_MISMATCH"
    assert not await async_session.scalar(select(BankJournal.id))
    rows[0]["statement_balance"] = "4.95"
    accepted = await client.post(f"{BANK}/import", headers=auth_headers, json=request)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["imported"] == 2

    replay = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **scope, "rows": [{**rows[-1], "confirmed_matches": 1}],
    })
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "BANK_STATEMENT_DUPLICATE"
    assert await async_session.scalar(select(func.count()).select_from(BankJournal)) == 2
    assert not await async_session.scalar(select(Voucher.id))
    assert not await async_session.scalar(select(AccountBalance.id))


async def test_next_month_uses_previous_bank_closing_including_zero(
    client, auth_headers, scope, async_session,
):
    july = Period(year=2026, month=7, status="open")
    async_session.add(july)
    await async_session.commit()
    result = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **scope, "opening_balance": 100,
        "rows": [{"date": "2026-06-30", "credit": 100, "summary": "转出", "statement_balance": 0}],
    })
    assert result.status_code == 200
    params = {**scope, "period_id": str(july.id)}
    row = {"date": "2026-07-01", "debit": "23.51", "summary": "收款", "statement_balance": "23.51"}
    result = await client.post(f"{BANK}/import", headers=auth_headers, json={**params, "rows": [row]})
    assert result.status_code == 200
    journal = (await client.get(BANK, params=params, headers=auth_headers)).json()
    assert Decimal(journal["opening_balance"]) == 0
    assert Decimal(journal["closing_balance"]) == Decimal("23.51")


async def test_simultaneous_statement_replay_only_imports_once(
    engine, client, auth_headers, scope, async_session,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires independent transactions with row locking")
    request = {
        **scope, "opening_balance": "100.00",
        "rows": [{"date": "2026-06-05", "debit": "0.01", "summary": "利息", "statement_balance": "100.01"}],
    }
    responses = await asyncio.gather(*(
        client.post(f"{BANK}/import", headers=auth_headers, json=request) for _ in range(2)
    ))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert await async_session.scalar(select(func.count()).select_from(BankJournal)) == 1


@pytest.mark.parametrize("legacy", [False, True])
async def test_voucher_number_alone_does_not_identify_two_equal_postings(
    client, auth_headers, auth_headers_user2, scope, test_liability_account, async_session, legacy,
):
    purchase = await client.post("/api/v1/vouchers", headers=auth_headers, json={
        "period_id": scope["period_id"], "date": "2026-06-10",
        "entries": [
            {"row_number": 1, "account_id": scope["account_id"], "summary": "甲", "debit_amount": 100},
            {"row_number": 2, "account_id": scope["account_id"], "summary": "乙", "debit_amount": 100},
            {"row_number": 3, "account_id": str(test_liability_account.id), "summary": "收款", "credit_amount": 200},
        ],
    })
    assert purchase.status_code == 201, purchase.text
    voucher = purchase.json()
    for action, headers in [("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)]:
        result = await voucher_action(client, f"/api/v1/vouchers/{voucher['id']}/{action}", headers=headers)
        assert result.status_code == 200, result.text
    row = {"date": "2026-06-10", "debit": 100, "summary": "回款"}
    rejected = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **scope, "rows": [{**row, "voucher_no": voucher["voucher_no"]}],
    })
    assert rejected.status_code == 409
    assert "手动选择" in rejected.json()["error"]["message"]
    accepted = await client.post(f"{BANK}/import", headers=auth_headers, json={**scope, "rows": [row]})
    assert accepted.status_code == 200
    if legacy:
        # Version 009 could store only the parent voucher, never the line number.
        existing = await async_session.scalar(select(BankJournal))
        existing.voucher_id = UUID(voucher["id"])
        await async_session.commit()
        extra = await client.post(f"{BANK}/import", headers=auth_headers, json={
            **scope, "rows": [{**row, "summary": "其他收款"}],
        })
        assert extra.status_code == 200
    path = "/api/v1/bank-reconcile"
    result = (await client.post(path, headers=auth_headers, json=scope)).json()
    assert not result["matched"] and result["bank_only"][0]["ambiguous"]
    if legacy:
        assert result["bank_only"][0]["reserved_voucher_id"] == voucher["id"]
        assert all(e["reserved_voucher_id"] == voucher["id"] for e in result["voucher_only"])
        rejected = await client.post(path + "/match", headers=auth_headers, json={
            **scope, "bank_entry_id": result["bank_only"][1]["id"], "voucher_entry_id": result["voucher_only"][1]["id"],
        })
        assert rejected.status_code == 409
    chosen = await client.post(path + "/match", headers=auth_headers, json={
        **scope, "bank_entry_id": result["bank_only"][0]["id"], "voucher_entry_id": result["voucher_only"][1]["id"],
    })
    assert chosen.json()["matched"][0]["row_number"] == 2
    assert (await client.post(path, headers=auth_headers, json=scope)).json()["matched"][0]["row_number"] == 2
