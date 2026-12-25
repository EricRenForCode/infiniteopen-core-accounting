"""Draft writers must recheck the period after a concurrent close commits."""

import asyncio
from io import BytesIO

import pytest
from openpyxl import Workbook
from sqlalchemy import select, text, update

from app.models.period import Period
from app.models.voucher import Voucher


async def test_draft_writes_wait_for_closing_period(
    engine, client, async_session, auth_headers, test_period, draft_voucher,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks and separate connections")

    book = Workbook()
    book.active.append(["voucher_no", "date", "account_code", "summary", "debit_amount", "credit_amount"])
    book.active.append(["import", "2026-06-01", "6602", "费用", 10, 0])
    book.active.append(["import", "2026-06-01", "1001", "付款", 0, 10])
    buf = BytesIO()
    book.save(buf)

    payload = {
        "period_id": str(test_period.id), "date": "2026-06-01",
        "entries": [
            {"row_number": e.row_number, "account_id": str(e.account_id), "summary": e.summary,
             "debit_amount": str(e.debit_amount), "credit_amount": str(e.credit_amount)}
            for e in draft_voucher.entries
        ],
    }
    await async_session.commit()
    url = "/api/v1/vouchers"
    waiting = text("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'relation' AND relation = 'periods'::regclass
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND mode = 'RowShareLock' AND cardinality(pg_blocking_pids(pid)) > 0
    """)
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        async with engine.begin() as gate:
            await gate.execute(
                select(Period.id).where(Period.id == test_period.id).with_for_update()
            )
            await gate.execute(update(Period).where(Period.id == test_period.id).values(status="closed"))
            create = requests.create_task(client.post(url, headers=auth_headers, json=payload))
            edit = requests.create_task(client.put(
                f"{url}/{draft_voucher.id}", headers=auth_headers, json={"attachments": 3},
            ))
            batch = requests.create_task(client.post(
                f"{url}/import", headers=auth_headers, params={"period_id": str(test_period.id)},
                files={"file": ("batch.xlsx", buf.getvalue())},
            ))
            while await gate.scalar(waiting) < 3:
                await asyncio.sleep(0.01)

    assert create.result().status_code == edit.result().status_code == 409
    assert batch.result().status_code == 200
    assert batch.result().json()["imported"] == 0 and batch.result().json()["skipped"] == 1
    stored = (await async_session.execute(select(Voucher.id, Voucher.attachments))).all()
    assert stored == [(draft_voucher.id, 0)]
