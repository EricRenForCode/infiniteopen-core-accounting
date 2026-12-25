"""P1-07: exercise import atomicity and balances over HTTP, including real PG locks."""

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.models.account import Account
from app.models.period import Period

BANK = "/api/v1/bank-journals"
ROW = {"date": "2026-06-09", "summary": "银行收款", "debit": "500.00"}
NUMBERED = {**ROW, "serial_no": "BANK-20260609-01"}


@pytest.fixture
async def scope(async_session, test_period):
    bank = Account(code="100201", name="基本户", is_cash=True, level=2, type="asset", dc_type="D")
    async_session.add(bank)
    await async_session.commit()
    return {"account_id": str(bank.id), "period_id": str(test_period.id)}


async def test_retry_or_conflicting_serial_rolls_back_whole_batch(client, auth_headers, scope):
    async def submit(*rows):
        return await client.post(f"{BANK}/import", headers=auth_headers, json={**scope, "rows": rows})

    initial = await submit(NUMBERED, NUMBERED)
    assert initial.status_code == 409 and initial.json()["error"]["detail"]["row"] == 2
    assert (await submit(NUMBERED)).status_code == 200
    assert (await submit(NUMBERED)).status_code == 409
    conflict = await submit(
        {**ROW, "serial_no": "new"}, {**NUMBERED, "debit": 100, "date": "2026-06-10"},
    )
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "BANK_SERIAL_CONFLICT"
    data = (await client.get(BANK, params=scope, headers=auth_headers)).json()
    assert len(data["rows"]) == 1 and Decimal(data["closing_balance"]) == 500


async def test_serial_is_account_scoped_across_periods(client, auth_headers, scope, async_session):
    other = Account(code="100202", name="一般户", is_cash=True, level=2, type="asset", dc_type="D")
    july = Period(year=2026, month=7, status="open")
    async_session.add_all([other, july])
    await async_session.commit()
    for account in [scope["account_id"], str(other.id)]:
        response = await client.post(f"{BANK}/import", headers=auth_headers, json={
            **scope, "account_id": account, "rows": [NUMBERED],
        })
        assert response.status_code == 200, response.text
    response = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **scope, "period_id": str(july.id), "rows": [{**NUMBERED, "date": "2026-07-09"}],
    })
    assert response.status_code == 409


async def test_confirmation_for_unnumbered_movements_is_not_replayable(client, auth_headers, scope):
    async def send(row):
        return await client.post(f"{BANK}/import", headers=auth_headers, json={**scope, "rows": [row]})

    assert (await send(ROW)).status_code == 200
    blocked = await send(ROW)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["detail"] == {"row": 1, "matches": 1}
    confirmed = {**ROW, "confirmed_matches": 1}
    assert (await send(confirmed)).status_code == 200
    stale = await send(confirmed)
    assert stale.status_code == 409 and stale.json()["error"]["detail"]["matches"] == 2
    data = (await client.get(BANK, params=scope, headers=auth_headers)).json()
    assert len(data["rows"]) == 2 and Decimal(data["closing_balance"]) == 1000


async def test_concurrent_retries_count_only_once(engine, client, auth_headers, test_period, scope):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    # Wait for both transactions to reach the period lock before releasing either.
    waiting = text("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'relation' AND relation = 'periods'::regclass
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND mode = 'RowShareLock' AND cardinality(pg_blocking_pids(pid)) > 0
    """)
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        async with engine.begin() as gate:
            await gate.execute(select(Period.id).where(Period.id == test_period.id).with_for_update())
            tasks = [requests.create_task(client.post(
                f"{BANK}/import", headers=auth_headers, json={**scope, "rows": [NUMBERED]},
            )) for _ in range(2)]
            while await gate.scalar(waiting) < 2:
                await asyncio.sleep(0.01)
    assert sorted(t.result().status_code for t in tasks) == [200, 409]
    data = (await client.get(BANK, params=scope, headers=auth_headers)).json()
    assert len(data["rows"]) == 1 and Decimal(data["closing_balance"]) == 500
