"""The same chart must drive individual bank selection, preflight and the balance sheet."""

import asyncio
from decimal import Decimal as D
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select, text

from app.models.account import Account
from tests.integration.test_p1_06_journal_opening import API, BANK, DAY, check, post_receipt


async def _branch(db, code="100201"):
    bank = Account(code="1002", name="银行存款", type="asset", dc_type="D", level=1, is_cash=True)
    leaf = Account(code=code, name="工行基本户", parent=bank, type="asset", dc_type="D", level=2, is_cash=True)
    db.add(leaf)
    await db.commit()
    return bank, leaf


async def _reconcile(client, auth, scope):
    result = await client.post(API + "/bank-reconcile", json=scope, headers=auth)
    assert result.status_code == 200, result.text
    return result.json()


async def test_only_leaf_can_be_reconciled_even_after_retirement(
    client, auth_headers, auth_headers_user2, test_period, test_accounts, async_session,
):
    bank, leaf = await _branch(async_session)
    scope = {"period_id": str(test_period.id), "account_id": str(leaf.id)}
    await post_receipt(client, auth_headers, auth_headers_user2, scope, test_accounts[2], 50000)
    row = dict(date=DAY, debit=49900, statement_balance=49900, summary="到账", serial_no="IC-1")
    imported = await client.post(BANK + "/import", headers=auth_headers, json={**scope, "rows": [row]})
    assert imported.status_code == 200, imported.text
    result = await _reconcile(client, auth_headers, scope)
    assert D(result["closing_difference"]) == 100
    assert len(result["bank_only"]) == len(result["voucher_only"]) == 1
    assert result["can_edit"]
    parent = {**scope, "account_id": str(bank.id)}
    report = await client.get(API + "/reports/general-ledger", params=parent, headers=auth_headers)
    assert D(report.json()["closing_balance"]) == 50000
    for path in ("", "/match", "/unmatch"):
        response = await client.post(API + "/bank-reconcile" + path, headers=auth_headers, json={
            **parent, "bank_entry_id": result["bank_only"][0]["id"],
            "voucher_entry_id": result["voucher_only"][0]["id"],
        })
        assert response.status_code == 400 and "末级" in response.text
    response = await client.post(BANK + "/import", headers=auth_headers, json={**parent, "rows": [row]})
    assert response.status_code == 400 and "末级" in response.text
    changed = await client.put(f"{API}/accounts/{leaf.id}", headers=auth_headers, json={"is_enabled": False})
    assert changed.status_code == 200
    response = await client.post(API + "/bank-reconcile", headers=auth_headers, json=parent)
    assert response.status_code == 400
    assert await _reconcile(client, auth_headers, scope) == {**result, "can_edit": False}
    assert "100.00" in (await check(client, auth_headers, scope))["detail"]


@pytest.mark.parametrize("code", ["100201", "ICBC01"])
async def test_bank_without_statement_warns_and_rolls_up_regardless_of_code(
    client, auth_headers, auth_headers_user2, test_period, test_accounts, async_session, code,
):
    _, leaf = await _branch(async_session, code)
    scope = {"period_id": str(test_period.id), "account_id": str(leaf.id)}
    await post_receipt(client, auth_headers, auth_headers_user2, scope, test_accounts[2], 500)
    individual = await _reconcile(client, auth_headers, scope)
    assert D(individual["closing_difference"]) == 500 and len(individual["voucher_only"]) == 1
    preflight = await check(client, auth_headers, scope)
    assert preflight["status"] == "warn" and code in preflight["detail"] and "500.00" in preflight["detail"]
    closed = await client.post(f"{API}/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200
    sheet = await client.get(API + "/statements/balance-sheet", headers=auth_headers,
                             params={"period_id": scope["period_id"]})
    lines = {i["name"]: D(i["closing"]) for s in sheet.json()["sections"] for i in s["items"]}
    assert lines["货币资金"] == 500 and lines["其他流动资产"] == 0


async def test_multilevel_custom_details_keep_opening_and_closing_lines_in_export(
    client, auth_headers, auth_headers_user2, test_period, test_accounts, async_session,
):
    bank, branch = await _branch(async_session, "IC")
    detail = Account(code="001", name="基本户", parent=branch, type="asset", level=3, dc_type="D", is_cash=True)
    # A code resembling a liability must not shadow a standard asset below it.
    root = Account(code="2202-A", name="自定义资产", type="asset", dc_type="D", level=1)
    assets = Account(code="1601", name="固定资产", type="asset", dc_type="D", level=2, parent=root)
    machine = Account(code="EQ-01", name="设备", parent=assets, type="asset", level=3, dc_type="D")
    async_session.add_all([detail, machine])
    await async_session.commit()
    pid = str(test_period.id)
    saved = await client.put(f"{API}/periods/{pid}/opening-balances", headers=auth_headers, json={
        "entries": [
            {"account_id": str(detail.id), "opening_debit": 100},
            {"account_id": str(machine.id), "opening_debit": 1200},
            {"account_id": str(test_accounts[2].id), "opening_credit": 1300},
        ],
    })
    assert saved.status_code == 200, saved.text
    scope = {"period_id": pid, "account_id": str(detail.id)}
    await post_receipt(client, auth_headers, auth_headers_user2, scope, test_accounts[2], 50)
    for item in (bank, branch, detail, machine):
        item.is_enabled = False
    await async_session.commit()
    warning = await check(client, auth_headers, scope)
    assert warning["status"] == "warn" and "001 企业" in warning["detail"] and "50.00" in warning["detail"]
    response = await client.post(API + "/statements/export", headers=auth_headers, json={
        "type": "balance_sheet", "period_id": pid, "format": "excel",
    })
    assert response.status_code == 200, response.text
    sheet = load_workbook(BytesIO(response.content), data_only=True).active
    rows = {r[0].strip(): r[1:3] for r in sheet.values if isinstance(r[0], str)}
    assert rows["货币资金"] == ("150.00", "100.00")
    assert rows["固定资产"] == ("1,200.00", "1,200.00")
    assert rows["资产总计"] == rows["负债及所有者权益总计"] == ("1,350.00", "1,300.00")


@pytest.mark.parametrize("path", [API + "/bank-reconcile", BANK + "/import"])
async def test_waiting_request_sees_newly_committed_child(
    engine, client, auth_headers, test_period, async_session, path,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    bank = Account(code="1002", name="银行存款", type="asset", dc_type="D", level=1, is_cash=True)
    async_session.add(bank)
    await async_session.commit()
    payload = {"period_id": str(test_period.id), "account_id": str(bank.id)}
    if path.endswith("/import"):
        payload["rows"] = [{"date": DAY, "debit": 100, "summary": "收款"}]
    # Simulate account creation winning the parent's lock. Start the bank
    # operation before the child exists and release it only after commit.
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        async with engine.begin() as gate:
            await gate.execute(select(Account.id).where(Account.id == bank.id).with_for_update())
            pending = tasks.create_task(client.post(path, headers=auth_headers, json=payload))
            waiting = text("""
                SELECT EXISTS (
                    SELECT FROM pg_locks
                    WHERE relation = 'accounts'::regclass AND mode = 'RowShareLock'
                      AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
                )
            """)
            while not await gate.scalar(waiting):
                assert not pending.done(), "bank request bypassed the account lock"
                await asyncio.sleep(0.01)
            await gate.execute(Account.__table__.insert().values(
                code="ICBC01", name="工行基本户", type="asset", dc_type="D",
                level=2, parent_id=bank.id, is_cash=True,
            ))
    response = pending.result()
    assert response.status_code == 400 and "末级" in response.text
