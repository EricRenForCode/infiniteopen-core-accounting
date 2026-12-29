"""A posted journal must remain attached to a usable leaf across restarts."""

import os
import secrets

import pytest
from sqlalchemy import select

from app.models.account import Account

API = "/api/v1"


@pytest.mark.parametrize("journal", ["bank", "cash"])
async def test_journal_without_vouchers_protects_leaf(
    client, auth_headers, test_cash_account, test_period, journal,
):
    account = str(test_cash_account.id)
    period = str(test_period.id)
    row = {"date": "2026-06-10", "debit": 100, "summary": "收款"}
    scope = {"period_id": period, "account_id": account}
    if journal == "cash":
        saved = await client.post(
            f"{API}/cash-journals", params={"period_id": period}, headers=auth_headers,
            json={"account_id": account, **row},
        )
        assert saved.status_code == 201, saved.text
    else:
        saved = await client.post(
            f"{API}/bank-journals/import", headers=auth_headers,
            json={**scope, "rows": [{**row, "statement_balance": 100}]},
        )
        assert saved.status_code == 200, saved.text

    child = await client.post(f"{API}/accounts", headers=auth_headers, json={
        "parent_id": account, "code": "100101", "name": "门店", "level": 2,
        "type": "asset", "dc_type": "D", "is_cash": True,
    })
    assert child.status_code == 409, child.text
    deleted = await client.delete(f"{API}/accounts/{account}", headers=auth_headers)
    assert deleted.status_code == 409, deleted.text
    book = await client.get(f"{API}/{journal}-journals", params=scope, headers=auth_headers)
    assert book.status_code == 200 and len(book.json()["rows"]) == 1


@pytest.mark.skipif(not os.getenv("CA_TEST_POSTGRES_URL"), reason="Requires PostgreSQL seed")
async def test_restart_respects_intentionally_removed_default_children(
    monkeypatch, engine, client, auth_headers,
):
    import seed

    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", secrets.token_hex(12))
    monkeypatch.setattr(seed, "create_async_engine", lambda _: engine)

    async def chart():
        async with engine.connect() as conn:
            return dict((await conn.execute(select(Account.code, Account.id))).all())

    await seed.seed()
    original = await chart()
    removed = {"100201", "100202", "222101"}
    for code in sorted(removed):
        response = await client.delete(f"{API}/accounts/{original[code]}", headers=auth_headers)
        assert response.status_code == 200, response.text
    await seed.seed()
    assert await chart() == {k: v for k, v in original.items() if k not in removed}
