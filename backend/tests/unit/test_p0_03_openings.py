"""P0-03 — full replacement, locked carry-ins and persisted trial balances."""

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.orm import Session

from tests.review import voucher_action
from app.models.account import Account
from app.models.period import AccountBalance, Period


def _entries(debit, credit, amount="100.00"):
    return [
        {"account_id": str(debit.id), "opening_debit": amount},
        {"account_id": str(credit.id), "opening_credit": amount},
    ]


def _openings(period_id):
    return f"/api/v1/periods/{period_id}/opening-balances"


async def _save(client, headers, period_id, entries):
    response = await client.put(_openings(period_id), headers=headers, json={"entries": entries})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["editable"] and data["is_balanced"]
    assert Decimal(data["total_debit"]) == Decimal(data["total_credit"])
    return data


async def _snapshot(db, period_id):
    return {
        row.account_id: (
            row.opening_debit - row.opening_credit, row.current_debit, row.current_credit,
            row.closing_debit - row.closing_credit,
        )
        for row in await db.scalars(
            select(AccountBalance).where(AccountBalance.period_id == period_id)
            .execution_options(populate_existing=True)
        )
    }


async def test_nonzero_rows_replace_all_openings_and_clear_provisional_carries(
    client, auth_headers, async_session, test_accounts, audited_voucher,
):
    cash, expense, payable = test_accounts
    may = await client.post("/api/v1/periods", headers=auth_headers, json={"year": 2026, "month": 5})
    assert may.status_code == 201, may.text
    may_id = UUID(may.json()["id"])
    await _save(client, auth_headers, may_id, _entries(cash, payable))
    july = await client.post("/api/v1/periods", headers=auth_headers, json={"year": 2026, "month": 7})
    assert july.status_code == 201, july.text
    july_id = UUID(july.json()["id"])
    posted = await voucher_action(client, f"/api/v1/vouchers/{audited_voucher.id}/post", headers=auth_headers)
    assert posted.status_code == 200, posted.text

    # The UI omits cleared rows. A June posting must survive both replacements.
    moved = await _save(client, auth_headers, may_id, _entries(expense, payable))
    assert Decimal(moved["total_debit"]) == 100
    assert (await _snapshot(async_session, may_id))[cash.id] == (0, 0, 0, 0)
    june = await _snapshot(async_session, audited_voucher.period_id)
    assert june[cash.id] == (0, 0, 5000, -5000)
    assert june[expense.id] == (100, 5000, 0, 5100)
    assert (await _snapshot(async_session, july_id))[expense.id] == (5100, 0, 0, 5100)

    cleared = await _save(client, auth_headers, may_id, [])
    assert Decimal(cleared["total_debit"]) == 0
    assert all(row == (0, 0, 0, 0) for row in (await _snapshot(async_session, may_id)).values())
    assert (await _snapshot(async_session, july_id))[expense.id] == (5000, 0, 0, 5000)
    assert (await _snapshot(async_session, july_id))[payable.id] == (0, 0, 0, 0)
    closed = await client.post(f"/api/v1/periods/{may_id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    assert (await _snapshot(async_session, audited_voucher.period_id))[cash.id] == (0, 0, 5000, -5000)


async def test_missing_or_invalid_entries_cannot_clear_or_partially_change_balances(
    client, auth_headers, async_session, test_period, test_accounts,
):
    cash, expense, payable = test_accounts
    await _save(client, auth_headers, test_period.id, _entries(cash, payable))
    before = await _snapshot(async_session, test_period.id)
    invalid = [
        ({}, 422),
        ({"entries": [{"account_id": str(cash.id), "debit": 5}]}, 422),
        ({"entries": _entries(expense, payable, "0.001")}, 422),
        ({"entries": _entries(expense, payable, "10000000000000000")}, 422),
        ({"entries": _entries(expense, payable, "-1")}, 422),
        ({"entries": _entries(expense, payable, "NaN")}, 422),
        ({"entries": [{"account_id": str(expense.id), "opening_debit": 10, "opening_credit": 10}]}, 400),
        ({"entries": [{"account_id": str(expense.id), "opening_debit": "0.01"}]}, 400),
        ({"entries": [{"account_id": str(uuid4())}]}, 400),
        ({"entries": [
            {"account_id": str(expense.id), "opening_debit": 25},
            {"account_id": str(expense.id), "opening_debit": 75},
            {"account_id": str(payable.id), "opening_credit": 100},
        ]}, 400),
    ]
    for payload, expected in invalid:
        result = await client.put(_openings(test_period.id), headers=auth_headers, json=payload)
        assert result.status_code == expected, (payload, result.text)
        assert await _snapshot(async_session, test_period.id) == before
    assert set(await async_session.scalars(select(Period.id))) == {test_period.id}


async def test_disabled_or_parent_accounts_are_not_editable(
    client, auth_headers, async_session, test_period, test_accounts,
):
    cash, expense, payable = test_accounts
    await _save(client, auth_headers, test_period.id, _entries(cash, payable))
    disabled = Account(code="1234", name="停用", type="asset", level=1, dc_type="D", is_enabled=False)
    child = Account(code="660201", name="子科目", type="expense", level=3, dc_type="D", parent_id=expense.id)
    async_session.add_all([disabled, child])
    await async_session.commit()
    for bad in (disabled, expense):
        result = await client.put(
            _openings(test_period.id), headers=auth_headers, json={"entries": _entries(bad, payable)},
        )
        assert result.status_code == 400, result.text

    cash.is_enabled = False
    await async_session.commit()
    view = (await client.get(_openings(test_period.id), headers=auth_headers)).json()
    assert not view["editable"] and Decimal(view["total_debit"]) == 100
    blocked = await client.put(_openings(test_period.id), headers=auth_headers, json={"entries": []})
    assert blocked.status_code == 409, blocked.text
    assert (await _snapshot(async_session, test_period.id))[cash.id] == (100, 0, 0, 100)


async def test_rereads_persisted_amounts_and_rolls_back_on_mismatch(
    client, auth_headers, async_session, test_period, test_accounts,
):
    cash, _, payable = test_accounts
    await _save(client, auth_headers, test_period.id, _entries(cash, payable))
    before = await _snapshot(async_session, test_period.id)

    def change_stored_debit(session, context):
        # Simulate a storage-side transformation after ORM values were written.
        session.connection().execute(update(AccountBalance).where(
            AccountBalance.period_id == test_period.id, AccountBalance.account_id == cash.id,
        ).values(opening_debit=201, closing_debit=201))

    event.listen(Session, "after_flush_postexec", change_stored_debit)
    try:
        result = await client.put(
            _openings(test_period.id), headers=auth_headers, json={"entries": _entries(cash, payable, "200")},
        )
    finally:
        event.remove(Session, "after_flush_postexec", change_stored_debit)
    assert result.status_code == 409, result.text
    assert "保存后核对失败" in result.json()["error"]["message"]
    assert await _snapshot(async_session, test_period.id) == before


async def test_carried_openings_are_read_only_even_without_posted_movements(
    client, auth_headers, test_period, test_accounts,
):
    cash, _, payable = test_accounts
    await _save(client, auth_headers, test_period.id, _entries(cash, payable))
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    current = (await client.get("/api/v1/periods/current", headers=auth_headers)).json()
    for period_id in [test_period.id, current["id"]]:
        url = _openings(period_id)
        before = (await client.get(url, headers=auth_headers)).json()
        assert not before["editable"] and before["readonly_reason"]
        result = await client.put(url, headers=auth_headers, json={"entries": _entries(cash, payable, "500")})
        assert result.status_code == 409, result.text
        assert (await client.get(url, headers=auth_headers)).json() == before
    assert "承接" in before["readonly_reason"]


@pytest.mark.parametrize("status", ["posted", "reversed"])
async def test_posted_history_blocks_initialization_even_with_missing_snapshots(
    client, auth_headers, async_session, posted_voucher, test_accounts, status,
):
    posted_voucher.status = status
    await async_session.commit()
    url = _openings(posted_voucher.period_id)
    assert not (await client.get(url, headers=auth_headers)).json()["editable"]
    cash, _, payable = test_accounts
    result = await client.put(url, headers=auth_headers, json={"entries": _entries(cash, payable)})
    assert result.status_code == 409, result.text
    assert not await _snapshot(async_session, posted_voucher.period_id)


@pytest.mark.parametrize("fault, message", [
    ("opening", "期初借贷不平衡"),
    ("movement", "发生额借贷不平衡"),
    ("closing", "期末借贷不平衡"),
    ("wrong_account", "不等于期末余额"),
    ("missing_entries", "发生额与记账分录不一致"),
])
async def test_all_three_checks_reject_an_invalid_snapshot(
    client, auth_headers, async_session, test_period, test_accounts, fault, message,
):
    cash, _, payable = test_accounts
    dr = AccountBalance(period_id=test_period.id, account_id=cash.id, opening_debit=100, closing_debit=100)
    cr = AccountBalance(period_id=test_period.id, account_id=payable.id, opening_credit=100, closing_credit=100)
    if fault == "opening":
        dr.opening_debit = Decimal("100.01")
    elif fault == "movement":
        cr.current_credit = 1
    elif fault == "closing":
        dr.closing_debit = 99
    elif fault == "wrong_account":
        dr.closing_debit, dr.closing_credit = 0, 100
        cr.closing_debit, cr.closing_credit = 100, 0
    elif fault == "missing_entries":
        dr.current_debit = cr.current_credit = 10
        dr.closing_debit = cr.closing_credit = 110
    async_session.add_all([dr, cr])
    await async_session.commit()

    trial = await client.get(f"/api/v1/periods/{test_period.id}/trial-balance", headers=auth_headers)
    assert trial.status_code == 200, trial.text
    assert not trial.json()["is_balanced"] and message in trial.json()["issue"]
    check = await client.get(
        "/api/v1/carry-forward/check", headers=auth_headers, params={"period_id": str(test_period.id)},
    )
    assert check.status_code == 200, check.text
    assert not check.json()["can_close"]
    assert next(c for c in check.json()["checks"] if c["id"] == 4)["detail"] == trial.json()["issue"]
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 409, closed.text
    assert closed.json()["error"]["message"] == trial.json()["issue"]
    await async_session.refresh(test_period)
    assert test_period.status == "open" and test_period.closed_at is None
    assert set(await async_session.scalars(select(Period.id))) == {test_period.id}


@pytest.mark.parametrize("audit", [True, False])
async def test_unposted_vouchers_block_preflight_and_close_until_soft_deleted(
    client, auth_headers, auth_headers_user2, draft_voucher,
    audit,
):
    url = f"/api/v1/vouchers/{draft_voucher.id}"
    if audit:
        submitted = await client.post(f"{url}/submit", headers=auth_headers)
        assert submitted.status_code == 200, submitted.text
        audited = await voucher_action(client, f"{url}/audit", headers=auth_headers_user2)
        assert audited.status_code == 200, audited.text
    for deleted in (False, True):
        if deleted:
            if audit:
                undone = await client.post(f"{url}/unaudit", headers=auth_headers_user2)
                assert undone.status_code == 200, undone.text
            removed = await client.delete(url, headers=auth_headers)
            assert removed.status_code == 200, removed.text
        check = await client.get(
            "/api/v1/carry-forward/check", headers=auth_headers,
            params={"period_id": str(draft_voucher.period_id)},
        )
        assert check.status_code == 200, check.text
        assert check.json()["can_close"] is deleted
        statuses = {c["id"]: c["status"] for c in check.json()["checks"]}
        assert statuses[1] == ("pass" if deleted else "fail")
        assert statuses[2] == ("pass" if deleted or audit else "warn")
        result = await client.post(f"/api/v1/periods/{draft_voucher.period_id}/close", headers=auth_headers)
        assert result.status_code == (200 if deleted else 409), result.text
