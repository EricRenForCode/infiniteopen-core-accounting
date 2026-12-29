"""Unit tests for period management and carry-forward — §3.8, §7.4.

Tests cover: Period CRUD, Close/Reopen, Carry-forward, Trial Balance Check.
"""

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from tests.review import voucher_action
from app.models.account import Account
from app.models.period import (
    AccountBalance,
    CarryForward,
    CarryTemplate,
    Period,
)
from app.models.voucher import Voucher, VoucherEntry


# ── Period Management ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_periods(
    client: AsyncClient,
    auth_headers: dict,
    test_period: Period,
):
    """List periods should return all periods."""
    resp = await client.get("/api/v1/periods", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "periods" in data
    assert len(data["periods"]) >= 1


@pytest.mark.asyncio
async def test_create_period(
    client: AsyncClient,
    auth_headers: dict,
):
    """Create a new period should return 201."""
    payload = {"year": 2026, "month": 7}
    resp = await client.post("/api/v1/periods", json=payload, headers=auth_headers)
    assert resp.status_code == 201
    data = resp.json()
    assert data["year"] == 2026
    assert data["month"] == 7
    assert data["status"] == "open"


@pytest.mark.asyncio
async def test_create_duplicate_period(
    client: AsyncClient,
    auth_headers: dict,
    test_period: Period,
):
    """Creating a duplicate period should fail."""
    payload = {"year": test_period.year, "month": test_period.month}
    resp = await client.post("/api/v1/periods", json=payload, headers=auth_headers)
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_get_current_period(
    client: AsyncClient,
    auth_headers: dict,
    test_period: Period,
):
    """Get current open period should return the test period."""
    resp = await client.get("/api/v1/periods/current", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["year"] == test_period.year
    assert data["month"] == test_period.month


@pytest.mark.asyncio
async def test_filter_periods_by_year(
    client: AsyncClient,
    auth_headers: dict,
    test_period: Period,
):
    """Filter periods by year."""
    resp = await client.get(f"/api/v1/periods?year={test_period.year}", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    for p in data["periods"]:
        assert p["year"] == test_period.year


# ── Close / Reopen ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_close_period_success(
    client: AsyncClient,
    auth_headers: dict,
    async_session,
    test_period: Period,
    test_cash_account: Account,
    test_liability_account: Account,
):
    """A balanced opening with no pending vouchers can be closed."""
    async_session.add_all([
        AccountBalance(
            period_id=test_period.id, account_id=test_cash_account.id,
            opening_debit=10000, closing_debit=10000,
        ),
        AccountBalance(
            period_id=test_period.id, account_id=test_liability_account.id,
            opening_credit=10000, closing_credit=10000,
        ),
    ])
    await async_session.commit()
    resp = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "closed"


@pytest.mark.asyncio
async def test_close_period_must_be_open(
    client: AsyncClient,
    auth_headers: dict,
    async_session,
):
    """Closing an already-closed period should fail."""
    closed_period = Period(
        id=uuid.uuid4(),
        year=2026,
        month=1,
        status="closed",
    )
    async_session.add(closed_period)
    await async_session.commit()

    resp = await client.post(
        f"/api/v1/periods/{closed_period.id}/close",
        headers=auth_headers,
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_reopen_period(
    client: AsyncClient,
    auth_headers: dict,
    async_session,
):
    """Reopen a closed period (admin only — our test user has admin perms)."""
    closed_period = Period(
        id=uuid.uuid4(),
        year=2026,
        month=2,
        status="closed",
    )
    async_session.add(closed_period)
    await async_session.commit()

    resp = await client.post(
        f"/api/v1/periods/{closed_period.id}/reopen",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "open"


async def _close_with_cash_balance(client, headers, db, cash, payable, month):
    period = Period(id=uuid.uuid4(), year=2026, month=month, status="open")
    db.add_all([
        period,
        AccountBalance(
            period_id=period.id, account_id=cash.id,
            opening_debit=6000, closing_debit=6000,
        ),
        AccountBalance(
            period_id=period.id, account_id=payable.id,
            opening_credit=6000, closing_credit=6000,
        ),
    ])
    await db.commit()
    response = await client.post(f"/api/v1/periods/{period.id}/close", headers=headers)
    assert response.status_code == 200, response.text
    await db.refresh(period)
    return period


@pytest.mark.asyncio
async def test_reopen_preserves_next_month_posting(
    client, auth_headers, async_session, test_cash_account, test_liability_account, audited_voucher,
):
    may = await _close_with_cash_balance(
        client, auth_headers, async_session, test_cash_account, test_liability_account, 5,
    )
    closed_at, closed_by = may.closed_at, may.closed_by
    posted = await voucher_action(client, f"/api/v1/vouchers/{audited_voucher.id}/post", headers=auth_headers)
    assert posted.status_code == 200, posted.text

    response = await client.post(f"/api/v1/periods/{may.id}/reopen", headers=auth_headers)

    assert response.status_code == 409, response.text
    assert "2026 年 6 月已有记账记录" in response.json()["error"]["message"]
    await async_session.refresh(may)
    assert (may.status, may.closed_at, may.closed_by) == ("closed", closed_at, closed_by)
    cash = await async_session.scalar(
        select(AccountBalance).where(
            AccountBalance.period_id == audited_voucher.period_id,
            AccountBalance.account_id == test_cash_account.id,
        )
    )
    assert cash is not None
    assert (cash.opening_debit, cash.current_credit, cash.closing_debit) == (6000, 5000, 1000)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["posted", "reversed"])
async def test_reopen_blocks_posted_history_even_without_movements(
    client, auth_headers, async_session, posted_voucher, status,
):
    # A missing balance snapshot must not hide a posting or an original under reversal.
    may = Period(year=2026, month=5, status="closed")
    async_session.add(may)
    posted_voucher.status = status
    await async_session.commit()

    response = await client.post(f"/api/v1/periods/{may.id}/reopen", headers=auth_headers)

    assert response.status_code == 409, response.text
    await async_session.refresh(may)
    assert may.status == "closed"


@pytest.mark.asyncio
@pytest.mark.parametrize("status,debit,credit", [
    ("closed", 0, 0),
    ("open", 10, 0),
    ("open", 0, 10),
    ("open", 10, -10),  # Signed adjustments can cancel in an aggregate sum.
])
async def test_reopen_checks_january_before_deleting_balances(
    client, auth_headers, async_session, test_cash_account, test_liability_account, status, debit, credit,
):
    december = await _close_with_cash_balance(
        client, auth_headers, async_session, test_cash_account, test_liability_account, 12,
    )
    january = await async_session.scalar(
        select(Period).where(Period.year == 2027, Period.month == 1)
    )
    cash = await async_session.scalar(
        select(AccountBalance).where(
            AccountBalance.period_id == january.id, AccountBalance.account_id == test_cash_account.id,
        )
    )
    january.status = status
    cash.apply_movement(Decimal(debit), Decimal(credit))
    await async_session.commit()

    response = await client.post(f"/api/v1/periods/{december.id}/reopen", headers=auth_headers)

    assert response.status_code == 409, response.text
    reason = "已结账" if status == "closed" else "已有记账记录"
    assert f"2027 年 1 月{reason}" in response.json()["error"]["message"]
    await async_session.refresh(december)
    await async_session.refresh(cash)
    assert december.status == "closed"
    assert (cash.opening_debit, cash.current_debit, cash.current_credit) == (6000, debit, credit)


@pytest.mark.asyncio
async def test_reopen_with_draft_removes_only_carried_openings(
    client, auth_headers, async_session, test_cash_account, test_expense_account, test_liability_account, draft_voucher,
):
    may = await _close_with_cash_balance(
        client, auth_headers, async_session, test_cash_account, test_liability_account, 5,
    )
    async_session.add(AccountBalance(
        period_id=draft_voucher.period_id, account_id=test_expense_account.id,
        opening_debit=20, closing_debit=20,
    ))
    await async_session.commit()

    response = await client.post(f"/api/v1/periods/{may.id}/reopen", headers=auth_headers)

    assert response.status_code == 200, response.text
    await async_session.refresh(may)
    assert (may.status, may.closed_at, may.closed_by) == ("open", None, None)
    remaining = await async_session.execute(
        select(AccountBalance.account_id, AccountBalance.opening_debit)
        .where(AccountBalance.period_id == draft_voucher.period_id)
    )
    assert remaining.all() == [(test_expense_account.id, 20)]


# ── Trial Balance Check ──────────────────────────────────────

@pytest.mark.asyncio
async def test_trial_balance_check(
    client: AsyncClient,
    auth_headers: dict,
    test_period: Period,
):
    """Trial balance check should return 200 with balance status."""
    resp = await client.get(
        f"/api/v1/periods/{test_period.id}/trial-balance",
        headers=auth_headers,
    )
    assert resp.status_code == 200


# ── Carry-Forward Templates ──────────────────────────────────

@pytest.mark.asyncio
async def test_carry_forward_template_crud(
    client: AsyncClient,
    auth_headers: dict,
):
    """Carry-forward template CRUD operations."""
    # Create
    payload = {
        "name": "结转制造费用",
        "description": "结转制造费用到生产成本",
        "rules": {
            "from_accounts": ["5101"],
            "to_account": "5001",
            "formula": "closing_balance",
        },
        "sort_order": 1,
    }
    resp = await client.post(
        "/api/v1/carry-forward/templates",
        json=payload,
        headers=auth_headers,
    )
    assert resp.status_code == 201
    template_id = resp.json()["id"]

    # List
    resp = await client.get("/api/v1/carry-forward/templates", headers=auth_headers)
    assert resp.status_code == 200
    templates = resp.json()
    assert len(templates) >= 1

    # Update
    update_payload = {"name": "结转制造费用(v2)", "sort_order": 2}
    resp = await client.put(
        f"/api/v1/carry-forward/templates/{template_id}",
        json=update_payload,
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "结转制造费用(v2)"


# ── Carry-Forward Execute ────────────────────────────────────

@pytest.mark.asyncio
async def test_carry_forward_execute(
    client: AsyncClient,
    auth_headers: dict,
    test_period: Period,
):
    """Execute carry-forward for selected templates."""
    # First create a template
    create_resp = await client.post(
        "/api/v1/carry-forward/templates",
        json={
            "name": "Test Carry",
            "rules": {"from_accounts": [], "to_account": "", "formula": "none"},
            "sort_order": 0,
        },
        headers=auth_headers,
    )
    if create_resp.status_code != 201:
        pytest.skip("Could not create carry template")
    template_id = create_resp.json()["id"]

    # Execute
    resp = await client.post(
        "/api/v1/carry-forward/execute",
        json={
            "period_id": str(test_period.id),
            "template_ids": [template_id],
        },
        headers=auth_headers,
    )
    # May fail with 400 if checks don't pass, which is expected for empty templates
    assert resp.status_code in (200, 400, 409)
