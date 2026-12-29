"""A reversal offsets one posting, without hiding it or changing a closed period."""

import asyncio
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import delete, select, text

from tests.review import voucher_action
from app.models.auxiliary import Department, EntryAuxiliary
from app.models.period import Period
from app.models.voucher import Voucher, VoucherEntry


VOUCHERS = "/api/v1/vouchers"


async def _get(client, headers, path, **params):
    response = await client.get(f"/api/v1/{path}", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def _transition(client, headers, voucher, action, expected=200):
    response = await voucher_action(client, f"{VOUCHERS}/{voucher['id']}/{action}", headers=headers)
    assert response.status_code == expected, response.text
    return response.json()


@pytest.fixture
async def receipt(
    client, async_session, auth_headers, auth_headers_user2,
    test_period, test_cash_account, test_quantity_account,
):
    dept = Department(code="D1", name="采购部")
    test_cash_account.aux_types = ["部门"]
    async_session.add(dept)
    await async_session.commit()
    created = await client.post(VOUCHERS, headers=auth_headers, json={
        "date": "2026-06-12", "period_id": str(test_period.id),
        "entries": [
            {
                "row_number": 1, "account_id": str(test_cash_account.id),
                "summary": "退货收款", "debit_amount": "100.00",
                "auxiliaries": [{"aux_type": "部门", "department_id": str(dept.id)}],
            },
            {
                "row_number": 2, "account_id": str(test_quantity_account.id),
                "summary": "退货" * 100, "credit_amount": "100.00",
                "quantity": 2, "price": 50,
            },
        ],
    })
    assert created.status_code == 201, created.text
    await _transition(client, auth_headers, created.json(), "submit")
    await _transition(client, auth_headers_user2, created.json(), "audit")
    posted = await _transition(client, auth_headers, created.json(), "post")
    return await _get(client, auth_headers, f"vouchers/{posted['id']}")


async def _check_cash(client, headers, receipt, reversal=None):
    """Compare the original and offsetting lines with the actual balance snapshot."""
    period = receipt["period_id"]
    cash = receipt["entries"][0]["account_id"]
    ledger = await _get(client, headers, f"reports/detail-ledger/{cash}", period_id=period)
    trial = await _get(client, headers, "reports/trial-balance", period_id=period)
    account = next(r for r in trial["rows"] if r["account_id"] == cash)
    expected = [receipt["voucher_no"]]
    if reversal:
        expected.append(reversal["voucher_no"])
    assert [row["voucher_no"] for row in ledger["rows"]] == expected
    assert Decimal(ledger["rows"][0]["debit"]) == 100
    if reversal:
        assert Decimal(ledger["rows"][1]["credit"]) == 100
    for row in [ledger, account]:
        assert Decimal(row["current_debit"]) == 100
        assert Decimal(row["current_credit"]) == (100 if reversal else 0)
        assert Decimal(row["closing_balance"]) == (0 if reversal else 100)


async def test_reversal_only_offsets_on_post(client, auth_headers, auth_headers_user2, receipt):
    reverse = await _transition(client, auth_headers, receipt, "reverse", 201)
    assert reverse["status"] == "draft"
    assert reverse["date"] == receipt["date"]
    assert reverse["period_id"] == receipt["period_id"]
    assert reverse["reversed_voucher_id"] == receipt["id"]
    assert reverse["entries"][1]["summary"] == receipt["entries"][1]["summary"]
    path = f"vouchers/{receipt['id']}"
    assert await _get(client, auth_headers, path) == receipt
    await _check_cash(client, auth_headers, receipt)
    await _transition(client, auth_headers, receipt, "reverse", 409)

    await _transition(client, auth_headers, reverse, "submit")
    await _transition(client, auth_headers_user2, reverse, "audit")
    assert await _get(client, auth_headers, path) == receipt
    await _check_cash(client, auth_headers, receipt)
    await _transition(client, auth_headers, receipt, "reverse", 409)

    posted = await _transition(client, auth_headers, reverse, "post")
    assert posted["status"] == "posted"
    assert posted["reversed_voucher_id"] == receipt["id"]
    original = await _get(client, auth_headers, path)
    assert original["status"] == "reversed"
    assert original["posted_at"] == receipt["posted_at"]
    assert original["entries"] == receipt["entries"]
    await _transition(client, auth_headers, receipt, "reverse", 409)
    await _transition(client, auth_headers, reverse, "post", 409)
    await _check_cash(client, auth_headers, receipt, reverse)


async def test_offset_visible_in_related_ledgers(client, auth_headers, auth_headers_user2, receipt):
    reverse = await _transition(client, auth_headers, receipt, "reverse", 201)
    await _transition(client, auth_headers, reverse, "submit")
    await _transition(client, auth_headers_user2, reverse, "audit")
    await _transition(client, auth_headers, reverse, "post")
    period = receipt["period_id"]
    cash, inventory = receipt["entries"]
    department = cash["auxiliaries"][0]["department"]["id"]
    expected = [receipt["voucher_no"], reverse["voucher_no"]]
    for path, field in [
        ("reports/general-ledger", "closing_balance"),
        (f"reports/multi-column-ledger/{cash['account_id']}", None),
        (f"reports/quantity-ledger/{inventory['account_id']}", "closing_quantity"),
        (f"auxiliaries/departments/{department}/ledger", "closing_balance"),
    ]:
        data = await _get(client, auth_headers, path, period_id=period, account_id=cash["account_id"])
        assert [row["voucher_no"] for row in data["rows"]] == expected
        if field:
            assert Decimal(data[field]) == 0

    journal = await _get(client, auth_headers, "reports/journal", period_id=period)
    assert len(journal["rows"]) == 4
    assert Decimal(journal["total_debit"]) == Decimal(journal["total_credit"]) == 200
    flow = await _get(client, auth_headers, "statements/cash-flow", period_id=period)
    totals = flow["totals"]
    assert Decimal(totals["operating"]["closing"]) == Decimal(totals["net_increase"]["closing"]) == 0
    aging = await _get(client, auth_headers, f"auxiliaries/departments/{department}/aging")
    assert aging["total_count"] == 2 and Decimal(aging["total_amount"]) == 0
    bank = await client.post("/api/v1/bank-reconcile", headers=auth_headers, json={
        "account_id": cash["account_id"], "period_id": period,
    })
    assert bank.status_code == 200, bank.text
    assert len(bank.json()["voucher_only"]) == 2
    assert Decimal(bank.json()["voucher_balance"]) == 0


@pytest.mark.parametrize("legacy", [False, True])
async def test_deleted_draft_allows_retry(
    client, auth_headers, auth_headers_user2, async_session, receipt, legacy,
):
    draft = await _transition(client, auth_headers, receipt, "reverse", 201)
    if legacy:
        # Previous versions changed this label as soon as a draft existed.
        original = await async_session.get(Voucher, UUID(receipt["id"]))
        original.status = "reversed"
        await async_session.commit()
    await _check_cash(client, auth_headers, receipt)
    deleted = await client.delete(f"{VOUCHERS}/{draft['id']}", headers=auth_headers)
    assert deleted.status_code == 200, deleted.text
    await _check_cash(client, auth_headers, receipt)
    retry = await _transition(client, auth_headers, receipt, "reverse", 201)
    assert retry["id"] != draft["id"]
    await _transition(client, auth_headers, retry, "submit")
    await _transition(client, auth_headers_user2, retry, "audit")
    await _transition(client, auth_headers, retry, "post")
    await _check_cash(client, auth_headers, receipt, retry)


async def test_cannot_reverse_in_closed_period(client, auth_headers, receipt):
    closed = await client.post(f"/api/v1/periods/{receipt['period_id']}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    await _transition(client, auth_headers, receipt, "reverse", 409)
    vouchers = await _get(client, auth_headers, "vouchers")
    assert vouchers["items"] == [receipt]
    await _check_cash(client, auth_headers, receipt)


@pytest.mark.parametrize("problem", ["date", "amount", "auxiliary"])
async def test_invalid_reversal_cannot_be_saved_or_posted(
    client, auth_headers, auth_headers_user2, async_session, receipt, problem,
):
    draft = await _transition(client, auth_headers, receipt, "reverse", 201)
    url = f"{VOUCHERS}/{draft['id']}"
    if problem == "date":
        edit = await client.put(url, headers=auth_headers, json={"date": "2027-06-12"})
        # Either the request schema or the route must reject an out-of-period date.
        assert edit.status_code in (400, 422), edit.text
    else:
        entries = [
            {"row_number": 1, "account_id": draft["entries"][0]["account_id"],
             "summary": "修改冲销", "credit_amount": "200.00"},
            {"row_number": 2, "account_id": draft["entries"][1]["account_id"],
             "summary": "修改冲销", "debit_amount": "200.00"},
        ]
        edit = await client.put(url, headers=auth_headers, json={"entries": entries})
        assert edit.status_code == 409, edit.text

    saved = await _get(client, auth_headers, f"vouchers/{draft['id']}")
    assert saved["date"] == receipt["date"]
    assert saved["entries"] == draft["entries"]

    # A draft created or edited before the fix may already have been audited.
    await _transition(client, auth_headers, draft, "submit")
    await _transition(client, auth_headers_user2, draft, "audit")
    if problem == "date":
        voucher = await async_session.get(Voucher, UUID(draft["id"]))
        voucher.date = date(2027, 6, 12)
    elif problem == "auxiliary":
        await async_session.execute(
            delete(EntryAuxiliary).where(EntryAuxiliary.entry_id == UUID(draft["entries"][0]["id"]))
        )
    else:
        lines = await async_session.scalars(
            select(VoucherEntry).where(VoucherEntry.voucher_id == UUID(draft["id"]))
        )
        for line in lines:
            line.debit_amount *= 2
            line.credit_amount *= 2
    await async_session.commit()
    await _transition(client, auth_headers, draft, "post", 409)
    assert await _get(client, auth_headers, f"vouchers/{receipt['id']}") == receipt
    await _check_cash(client, auth_headers, receipt)


async def test_existing_duplicate_drafts_block_reversal_post(
    client, auth_headers, auth_headers_user2, async_session, receipt,
):
    first = await _transition(client, auth_headers, receipt, "reverse", 201)
    deleted = await client.delete(f"{VOUCHERS}/{first['id']}", headers=auth_headers)
    assert deleted.status_code == 200, deleted.text
    second = await _transition(client, auth_headers, receipt, "reverse", 201)
    await _transition(client, auth_headers, second, "submit")
    await _transition(client, auth_headers_user2, second, "audit")
    # Simulate two live drafts from an earlier version.
    duplicate = await async_session.get(Voucher, UUID(first["id"]))
    duplicate.deleted_at = None
    await async_session.commit()
    await _transition(client, auth_headers, second, "post", 409)
    assert await _get(client, auth_headers, f"vouchers/{receipt['id']}") == receipt
    await _check_cash(client, auth_headers, receipt)


async def test_concurrent_reversals_create_one_live_draft(engine, client, auth_headers, receipt):
    if engine.dialect.name != "postgresql":
        pytest.skip("requires concurrent PostgreSQL sessions and row locks")
    url = f"{VOUCHERS}/{receipt['id']}/reverse"
    waiting = text("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'relation' AND relation = 'periods'::regclass
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND mode = 'RowShareLock' AND cardinality(pg_blocking_pids(pid)) > 0
    """)
    # Release the period only after two independent requests are blocked.
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        async with engine.begin() as gate:
            await gate.execute(
                select(Period.id).where(Period.id == UUID(receipt["period_id"])).with_for_update()
            )
            requests = [group.create_task(client.post(url, headers=auth_headers)) for _ in range(2)]
            while await gate.scalar(waiting) < 2:
                await asyncio.sleep(0.01)
    responses = [task.result() for task in requests]
    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    vouchers = await _get(client, auth_headers, "vouchers")
    assert len([v for v in vouchers["items"] if v["reversed_voucher_id"] == receipt["id"]]) == 1
    await _check_cash(client, auth_headers, receipt)
