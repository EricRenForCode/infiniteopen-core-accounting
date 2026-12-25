"""P0-02 — close only in order, without overwriting a later period."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.period import AccountBalance, Period


async def _check_refused(client, headers, period, message):
    check = await client.get(
        "/api/v1/carry-forward/check", params={"period_id": str(period.id)}, headers=headers,
    )
    assert check.status_code == 200, check.text
    assert not check.json()["can_close"]
    status = next(item for item in check.json()["checks"] if item["id"] == 10)
    assert status["status"] == "fail" and message in status["detail"]
    result = await client.post(f"/api/v1/periods/{period.id}/close", headers=headers)
    assert result.status_code == 409, result.text
    assert message in result.json()["error"]["message"]


@pytest.mark.parametrize("month", [10, 11, 12])
async def test_cannot_skip_earlier_open_months(
    async_session, client, auth_headers, month,
):
    first = Period(year=2026, month=month, status="open")
    january = Period(year=2027, month=1, status="open")
    async_session.add_all([first, january])
    await async_session.commit()

    await _check_refused(client, auth_headers, january, "请先结账")
    await async_session.refresh(january)
    assert january.status == "open" and january.closed_at is None
    assert await async_session.scalar(select(Period).where(Period.month == 2)) is None


@pytest.mark.parametrize("month", [7, 9])
async def test_never_changes_closed_future_month_or_its_audit_metadata(
    async_session, client, auth_headers, test_user, test_period, test_cash_account, month,
):
    closed = Period(
        year=2026, month=month, status="closed",
        closed_at=datetime(2026, month, 28, tzinfo=timezone.utc), closed_by=test_user.id,
    )
    async_session.add(closed)
    await async_session.flush()
    row = AccountBalance(
        period_id=closed.id, account_id=test_cash_account.id, opening_debit=30, closing_debit=30,
    )
    async_session.add_all([
        row,
        AccountBalance(
            period_id=test_period.id, account_id=test_cash_account.id, opening_debit=100, closing_debit=100,
        ),
    ])
    await async_session.commit()
    await async_session.refresh(closed)
    before = closed.closed_at, closed.closed_by, closed.updated_at

    await _check_refused(client, auth_headers, test_period, "已结账")
    await async_session.refresh(row)
    await async_session.refresh(closed)
    await async_session.refresh(test_period)
    assert test_period.status == "open"
    assert closed.status == "closed"
    assert before == (closed.closed_at, closed.closed_by, closed.updated_at)
    assert (row.opening_debit, row.closing_debit) == (30, 30)
    assert set(await async_session.scalars(select(Period.month))) == {6, month}

    backfill = await client.post("/api/v1/periods", headers=auth_headers, json={"year": 2026, "month": 5})
    assert backfill.status_code == 409, backfill.text


@pytest.mark.parametrize("previous_month, message", [(4, "缺失"), (5, "不一致")])
async def test_cannot_skip_a_gap_or_close_with_discontinuous_openings(
    async_session, client, auth_headers, test_period, test_accounts, previous_month, message,
):
    previous = Period(year=2026, month=previous_month, status="closed")
    async_session.add(previous)
    await async_session.flush()
    cash, _, payable = test_accounts
    for period, amount in [(previous, 100), (test_period, 500)]:
        async_session.add_all([
            AccountBalance(period_id=period.id, account_id=cash.id, opening_debit=amount, closing_debit=amount),
            AccountBalance(period_id=period.id, account_id=payable.id, opening_credit=amount, closing_credit=amount),
        ])
    await async_session.commit()

    await _check_refused(client, auth_headers, test_period, message)
    await async_session.refresh(test_period)
    assert test_period.status == "open"
    assert await async_session.scalar(select(Period).where(Period.month == 7)) is None


@pytest.mark.parametrize("damage", ["unrelated_opening", "unmatched_movement"])
async def test_rolls_back_all_intermediate_changes_on_unsafe_later_month(
    async_session, client, auth_headers, test_period, test_accounts, damage,
):
    august = Period(year=2026, month=8, status="open")
    async_session.add(august)
    await async_session.flush()
    cash, expense, payable = test_accounts
    extra = AccountBalance(period_id=august.id, account_id=expense.id, closing_debit=50)
    if damage == "unrelated_opening":
        extra.opening_debit = Decimal("50")
    else:
        extra.current_debit = Decimal("50")
    async_session.add_all([
        extra,
        AccountBalance(period_id=test_period.id, account_id=cash.id, opening_debit=100, closing_debit=100),
        AccountBalance(period_id=test_period.id, account_id=payable.id, opening_credit=100, closing_credit=100),
    ])
    await async_session.commit()

    await _check_refused(client, auth_headers, test_period, "8 月")
    await async_session.refresh(test_period)
    await async_session.refresh(extra)
    assert test_period.status == "open" and test_period.closed_at is None
    assert await async_session.scalar(select(Period).where(Period.month == 7)) is None
    assert list(await async_session.scalars(
        select(AccountBalance.account_id).where(AccountBalance.period_id == august.id)
    )) == [expense.id]
    assert extra.closing_debit == 50


async def test_missing_snapshot_must_not_hide_a_later_posting(
    async_session, client, auth_headers, posted_voucher,
):
    may = Period(year=2026, month=5, status="open")
    async_session.add(may)
    await async_session.commit()

    await _check_refused(client, auth_headers, may, "发生额与记账分录不一致")
    await async_session.refresh(may)
    assert may.status == "open"
