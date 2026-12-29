"""Cash classification across metadata edits, reopening, closing and migration 007."""

import asyncio
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from openpyxl import load_workbook
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from tests.review import voucher_action
from app.models.account import Account
from app.models.period import AccountBalance, Period


async def test_closed_flows_and_export_ignore_live_flag_in_both_directions(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts,
):
    cash, expense, _ = test_accounts
    bank = Account(code="100201", name="基本户", level=1, type="asset", dc_type="D", is_cash=True)
    sales = Account(code="6001", name="主营业务收入", level=1, type="revenue", dc_type="C")
    async_session.add_all([bank, sales])
    await async_session.commit()
    params = {"period_id": str(test_period.id)}

    async def post(debit, credit, amount):
        created = await client.post("/api/v1/vouchers", headers=auth_headers, json={
            **params, "date": "2026-06-15", "entries": [
                {"row_number": 1, "summary": "收付", "account_id": str(debit.id), "debit_amount": amount},
                {"row_number": 2, "summary": "收付", "account_id": str(credit.id), "credit_amount": amount},
            ],
        })
        assert created.status_code == 201, created.text
        path = f"/api/v1/vouchers/{created.json()['id']}"
        for action, headers in (("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)):
            result = await voucher_action(client, f"{path}/{action}", headers=headers)
            assert result.status_code == 200, result.text

    async def check(inflow, outflow):
        response = await client.get("/api/v1/statements/cash-flow", headers=auth_headers, params=params)
        assert response.status_code == 200, response.text
        report = response.json()
        items = [Decimal(item["closing"]) for section in report["sections"] for item in section["items"]]
        assert items == [inflow, -outflow, 0, 0, 0, 0]
        assert Decimal(report["totals"]["net_increase"]["closing"]) == inflow - outflow

    async def workbook():
        response = await client.post("/api/v1/statements/export", headers=auth_headers, json={
            **params, "type": "cash_flow", "format": "excel",
        })
        assert response.status_code == 200, response.text
        return list(load_workbook(BytesIO(response.content), data_only=True).active.values)

    async def transition(action):
        response = await client.post(f"/api/v1/periods/{test_period.id}/{action}", headers=auth_headers)
        assert response.status_code == 200, response.text

    async def edit(account, flag):
        response = await client.put(
            f"/api/v1/accounts/{account.id}", headers=auth_headers, json={"is_cash": flag},
        )
        assert response.status_code == 200 and response.json()["is_cash"] is flag, response.text

    await post(bank, sales, 750)
    await post(cash, bank, 230)
    await post(expense, cash, 30)
    await check(750, 30)
    await transition("close")
    before = await workbook()
    await edit(bank, False)
    await check(750, 30)
    await edit(sales, True)
    await check(750, 30)
    assert await workbook() == before

    # Reopen makes live flags effective again. The former transfer is now an
    # external receipt, and the sale is an outflow from the reclassified account.
    await transition("reopen")
    await check(230, 780)
    await edit(sales, False)
    await check(230, 30)
    await transition("close")
    await edit(bank, True)
    await check(230, 30)
    assert await workbook() != before


async def test_close_waits_for_inflight_cash_flag_update(
    engine, client, async_session, auth_headers, test_period, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    cash, _, payable = test_accounts
    async_session.add_all([
        AccountBalance(account_id=cash.id, period_id=test_period.id, opening_debit=50, closing_debit=50),
        AccountBalance(account_id=payable.id, period_id=test_period.id, opening_credit=50, closing_credit=50),
    ])
    await async_session.commit()
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        async with engine.begin() as gate:
            await gate.execute(update(Account).where(Account.id == cash.id).values(is_cash=False))
            pending = requests.create_task(client.post(
                f"/api/v1/periods/{test_period.id}/close", headers=auth_headers,
            ))
            waiting = text("""
                SELECT EXISTS (
                    SELECT FROM pg_locks
                    WHERE relation = 'accounts'::regclass AND mode = 'RowShareLock'
                      AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
                )
            """)
            while not await gate.scalar(waiting):
                assert not pending.done(), "close bypassed the account update"
                await asyncio.sleep(0.01)
    assert pending.result().status_code == 200, pending.result().text
    rows = await async_session.execute(
        select(Period.month, AccountBalance.is_cash_at_close)
        .join(AccountBalance, Period.id == AccountBalance.period_id)
        .where(AccountBalance.account_id == cash.id)
    )
    assert dict(rows.all()) == {6: False, 7: None}


async def test_migration_preserves_006_history_and_prevents_lossy_downgrade(
    engine, async_session, test_period, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL migrations")

    def migrate(connection, operation, revision):
        cfg = Config()
        cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
        cfg.attributes["connection"] = connection
        operation(cfg, revision)

    cash, _, payable = test_accounts
    closed = Period(year=2026, month=5, status="closed")
    async_session.add_all([
        AccountBalance(period=closed, account_id=cash.id, current_debit=150, closing_debit=150),
        AccountBalance(period=closed, account_id=payable.id, current_credit=150, closing_credit=150),
        AccountBalance(period=test_period, account_id=cash.id, opening_debit=150, closing_debit=150),
    ])
    await async_session.commit()

    async with engine.begin() as connection:
        await connection.run_sync(migrate, command.downgrade, "006")
        await connection.execute(update(Account).where(Account.id == payable.id).values(is_cash=None))
        await connection.run_sync(migrate, command.upgrade, "007")

    async def balances():
        rows = await async_session.execute(select(
            AccountBalance.account_id, AccountBalance.period_id, AccountBalance.is_cash_at_close,
            AccountBalance.opening_debit, AccountBalance.current_debit, AccountBalance.current_credit,
            AccountBalance.closing_debit, AccountBalance.closing_credit,
        ))
        await async_session.commit()
        return set(rows.all())

    expected = {
        (cash.id, closed.id, True, 0, 150, 0, 150, 0),
        (payable.id, closed.id, False, 0, 0, 150, 0, 150),
        (cash.id, test_period.id, None, 150, 0, 0, 150, 0),
    }
    assert await balances() == expected
    async with engine.begin() as connection:
        await connection.execute(update(Account).where(Account.id == cash.id).values(is_cash=False))
    with pytest.raises(DBAPIError, match="Cannot downgrade 007"):
        async with engine.begin() as connection:
            await connection.run_sync(migrate, command.downgrade, "006")
    assert await balances() == expected
