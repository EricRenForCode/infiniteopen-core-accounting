"""Force separate PostgreSQL requests to contend on one accounting period."""

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from tests.review import review_headers, voucher_action
from app.models.account import Account
from app.models.period import AccountBalance, Period


@pytest.fixture(autouse=True)
def require_postgresql(engine):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks and separate connections")


async def _race(engine, period_id, client, url, headers, other_headers, other_action, first_action="post", other_body=None):
    # Hold the period until both requests are waiting. The old code had already
    # checked 'audited' in both sessions at this point, so both would then post.
    waiting = text("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'relation' AND relation = 'periods'::regclass
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND mode = 'RowShareLock' AND cardinality(pg_blocking_pids(pid)) > 0
    """)
    headers = await review_headers(client, url, headers)
    if other_action == "post":
        other_headers = await review_headers(client, url, other_headers)
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        async with engine.begin() as gate:
            await gate.execute(select(Period.id).where(Period.id == period_id).with_for_update())
            first = requests.create_task(client.post(f"{url}/{first_action}", headers=headers))
            second = requests.create_task(client.post(f"{url}/{other_action}", headers=other_headers, json=other_body))
            while await gate.scalar(waiting) < 2:
                await asyncio.sleep(0.01)

    responses = first.result(), second.result()
    assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
    return responses


async def test_two_posters_count_one_receipt_in_all_reports(
    engine, client, async_session, auth_headers, auth_headers_user2, test_period, test_cash_account,
):
    income = Account(code="6001", name="主营业务收入", level=1, type="revenue", dc_type="C")
    async_session.add(income)
    await async_session.commit()
    params = {"period_id": str(test_period.id)}
    created = await client.post("/api/v1/vouchers", headers=auth_headers, json={
        **params, "date": "2026-06-15",
        "entries": [
            {"row_number": 1, "account_id": str(test_cash_account.id), "summary": "收款", "debit_amount": "100"},
            {"row_number": 2, "account_id": str(income.id), "summary": "收款", "credit_amount": "100"},
        ],
    })
    assert created.status_code == 201, created.text
    url = f"/api/v1/vouchers/{created.json()['id']}"
    submitted = await client.post(f"{url}/submit", headers=auth_headers)
    assert submitted.status_code == 200, submitted.text
    audited = await voucher_action(client, f"{url}/audit", headers=auth_headers_user2)
    assert audited.status_code == 200, audited.text

    await _race(engine, test_period.id, client, url, auth_headers, auth_headers_user2, "post")
    assert (await voucher_action(client, f"{url}/post", headers=auth_headers)).status_code == 409

    async def report(path):
        response = await client.get(f"/api/v1/{path}", params=params, headers=auth_headers)
        assert response.status_code == 200, response.text
        return response.json()

    detail = await report(f"reports/detail-ledger/{test_cash_account.id}")
    assert len(detail["rows"]) == 1
    assert Decimal(detail["rows"][0]["debit"]) == Decimal(detail["closing_balance"]) == 100
    summary = (await report("reports/trial-balance"))["summary"]
    for side in ("debit", "credit"):
        assert Decimal(summary[f"total_current_{side}"]) == Decimal(summary[f"total_closing_{side}"]) == 100
    totals = (await report("statements/income"))["totals"]
    assert Decimal(totals["revenue"]["closing"]) == Decimal(totals["net_profit"]["closing"]) == 100


async def test_post_and_unaudit_cannot_both_succeed(
    engine, client, async_session, auth_headers, auth_headers_user2, audited_voucher,
):
    url = f"/api/v1/vouchers/{audited_voucher.id}"
    await async_session.commit()
    posted, _ = await _race(
        engine, audited_voucher.period_id, client, url, auth_headers, auth_headers_user2, "unaudit",
    )
    await async_session.refresh(audited_voucher)
    balances = (await async_session.scalars(select(AccountBalance))).all()
    if posted.status_code == 200:
        assert audited_voucher.status == "posted"
        assert audited_voucher.posted_at is not None and audited_voucher.auditor_id is not None
        assert len(balances) == 2
    else:
        assert audited_voucher.status == "draft"
        assert audited_voucher.posted_at is None and audited_voucher.auditor_id is None
        assert not balances


async def test_audit_and_reject_cannot_both_succeed(
    engine, client, async_session, auth_headers, auth_headers_user2, draft_voucher,
):
    url = f"/api/v1/vouchers/{draft_voucher.id}"
    await async_session.commit()
    assert (await client.post(f"{url}/submit", headers=auth_headers)).status_code == 200
    audited, _ = await _race(
        engine, draft_voucher.period_id, client, url, auth_headers_user2, auth_headers_user2,
        "reject", first_action="audit", other_body={"reason": "补齐票据"},
    )
    saved = (await client.get(url, headers=auth_headers)).json()
    if audited.status_code == 200:
        assert saved["status"] == "audited" and saved["auditor_id"]
        assert saved["rejections"] == []
    else:
        assert saved["status"] == "rejected" and saved["auditor_id"] is None
        assert [r["reason"] for r in saved["rejections"]] == ["补齐票据"]
