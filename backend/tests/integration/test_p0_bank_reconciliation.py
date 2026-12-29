"""The same posting may be claimed once, by an explicit import, a user or a unique rule."""

import asyncio
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.models.cashier import BankJournal, BankReconciliationMatch
from app.models.period import Period
from app.models.voucher import Voucher, VoucherEntry
from app.services.bank_reconciliation import _match, bank_reconciliation_check
from tests.integration.test_p0_10_migrations import _check_downgrade_guard, _migrate
from tests.unit.test_p0_09_journals import (
    BANK, RECONCILE, bank_account, movement, post_receipt, scope,
)


@pytest.fixture
async def ledger(client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts):
    bank = await bank_account(async_session)
    voucher = await post_receipt(
        client, auth_headers, auth_headers_user2, test_period, bank, test_accounts[2],
    )
    return scope(bank, test_period), voucher


async def submit(client, auth, params, *rows):
    result = await client.post(BANK + "/import", headers=auth, json={**params, "rows": rows})
    assert result.status_code == 200, result.text


async def run(client, auth, params, action="", expected=200):
    result = await client.post(RECONCILE + action, headers=auth, json=params)
    assert result.status_code == expected, result.text
    return result.json()


def paired(params, match):
    return {**params, "bank_entry_id": match["bank_entry_id"], "voucher_entry_id": match["voucher_entry_id"]}


@pytest.mark.parametrize(("days", "dates", "expected", "ambiguous"), [
    ([12], [15], 1, 0), ([18], [15], 1, 0), ([11], [15], 0, 0), ([19], [15], 0, 0),
    ([12, 18], [15], 0, 3), ([15], [12, 18], 0, 3),
    ([11, 15], [12, 18], 0, 4), ([11, 20], [11, 20], 2, 0),
])
def test_three_day_window_requires_unique_candidates_on_both_sides(days, dates, expected, ambiguous):
    bank = [BankJournal(
        id=uuid4(), date=date(2026, 6, day), summary="收款", debit=500, credit=0, balance=500,
    ) for day in days]
    books = [(
        VoucherEntry(id=uuid4(), debit_amount=500, credit_amount=0),
        Voucher(id=uuid4(), date=date(2026, 6, day)),
    ) for day in dates]
    result = _match(bank, books, bank_opening=Decimal(0), voucher_opening=Decimal(0), voucher_closing=None)
    assert len(result.matched) == expected
    assert sum(row["ambiguous"] for row in result.bank_only + result.voucher_only) == ambiguous


async def test_auto_release_manual_and_period_check_are_durable(
    client, auth_headers, auth_headers_user2, ledger, async_session, test_period,
):
    params, voucher = ledger
    await submit(client, auth_headers, params, movement(date="2026-06-18", serial_no="B1"))
    assert (await bank_reconciliation_check(async_session, test_period.id))[0] == "pass"
    assert await async_session.scalar(select(BankReconciliationMatch)) is None
    await async_session.commit()

    first = await run(client, auth_headers, params)
    match, = first["matched"]
    assert (match["source"], match["voucher_no"], match["row_number"]) == ("auto", voucher["voucher_no"], 1)
    assert match["direction"] == "debit" and match["serial_no"] == "B1"
    assert (await run(client, auth_headers_user2, params)) == first
    selection = paired(params, match)
    await run(client, auth_headers, selection, "/match", 409)

    released = await run(client, auth_headers_user2, selection, "/unmatch")
    assert released["matched"] == []
    assert all(row["auto_blocked"] for row in released["bank_only"] + released["voucher_only"])
    assert (await run(client, auth_headers, params)) == released
    assert (await bank_reconciliation_check(async_session, test_period.id))[0] == "warn"
    await async_session.commit()
    await run(client, auth_headers, selection, "/unmatch", 409)
    manual = await run(client, auth_headers, selection, "/match")
    assert manual["matched"][0]["source"] == "manual"
    assert (await run(client, auth_headers, params)) == manual
    assert [(event["action"], event["source"], event["operator"]) for event in manual["history"]] == [
        ("match", "manual", "Test User"), ("unmatch", "auto", "Test User 2"), ("match", "auto", "Test User"),
    ]
    assert manual["history"][1]["release_reason"] == "manual"
    assert manual["voucher_balance"] == first["voucher_balance"]
    listed = (await client.get(BANK, headers=auth_headers, params=params)).json()
    assert listed["rows"][0]["voucher_no"] == voucher["voucher_no"]
    claimed = await client.post(BANK + "/import", headers=auth_headers, json={
        **params, "rows": [movement(serial_no="B2", voucher_no=voucher["voucher_no"])],
    })
    assert claimed.status_code == 409
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 1


async def test_new_ambiguity_releases_only_automatic_matches(client, auth_headers, ledger):
    params, _ = ledger
    await submit(client, auth_headers, params, movement(serial_no="S1"))
    auto = (await run(client, auth_headers, params))["matched"][0]
    await submit(client, auth_headers, params, movement(serial_no="S2"))
    conflict = await run(client, auth_headers, params)
    assert not conflict["matched"] and len(conflict["bank_only"]) == 2
    assert conflict["history"][0]["release_reason"] == "refresh"
    assert all(row["ambiguous"] and not row["auto_blocked"]
               for row in conflict["bank_only"] + conflict["voucher_only"])
    selection = paired(params, auto)
    selection["bank_entry_id"] = conflict["bank_only"][1]["id"]
    chosen = await run(client, auth_headers, selection, "/match")
    assert chosen["matched"][0]["serial_no"] == "S2"
    await submit(client, auth_headers, params, movement(serial_no="S3"))
    assert (await run(client, auth_headers, params))["matched"] == chosen["matched"]
    await run(client, auth_headers, paired(params, auto), "/match", 409)
    await run(client, auth_headers, paired(params, auto), "/unmatch", 409)


async def test_import_priority_and_release(client, auth_headers, auth_headers_user2, ledger):
    params, voucher = ledger
    await submit(client, auth_headers, params, movement(serial_no="B1"))
    await run(client, auth_headers, params)
    await submit(client, auth_headers_user2, params, movement(
        date="2026-06-30", serial_no="B2", voucher_no=voucher["voucher_no"],
    ))
    imported = await run(client, auth_headers, params)
    match, = imported["matched"]
    assert (match["serial_no"], match["source"]) == ("B2", "import")
    assert imported["history"][0]["operator"] == "Test User 2"
    released = await run(client, auth_headers, paired(params, match), "/unmatch")
    assert not released["matched"] and released["voucher_only"][0]["auto_blocked"]
    listed = (await client.get(BANK, headers=auth_headers, params=params)).json()
    assert all(not row["voucher_id"] for row in listed["rows"])


async def test_reject_wrong_scope_amount_direction_permission_and_closed_month(
    client, auth_headers, ledger, async_session, test_period, limited_headers, draft_voucher,
):
    params, _ = ledger
    await submit(client, auth_headers, params, movement(date="2026-06-01"),
                 movement(debit=0, credit=500), movement(debit=501))
    result = await run(client, auth_headers, params)
    posting, = result["voucher_only"]
    assert len(result["bank_only"]) == 3 and not result["matched"]
    pair = {**params, "bank_entry_id": result["bank_only"][0]["id"], "voucher_entry_id": posting["id"]}
    july = Period(year=2026, month=7, status="open")
    async_session.add(july)
    await async_session.commit()
    other = await bank_account(async_session, "100202")
    for change in [
        {"bank_entry_id": row["id"]} for row in result["bank_only"][1:]
    ] + [{"account_id": str(other.id)}, {"period_id": str(july.id)},
         {"voucher_entry_id": str(draft_voucher.entries[0].id)}]:
        await run(client, auth_headers, {**pair, **change}, "/match", 409)

    restricted = await limited_headers()
    for path in ("", "/match", "/unmatch"):
        await run(client, restricted, pair, path, 403)
    selected = await run(client, auth_headers, pair, "/match")
    assert selected["matched"][0]["source"] == "manual"  # same month, > 3 days
    test_period.status = "closed"
    await async_session.commit()
    for path in ("/match", "/unmatch"):
        await run(client, auth_headers, pair, path, 409)
    assert selected["can_edit"]
    assert await run(client, auth_headers, params) == {**selected, "can_edit": False}


async def test_concurrent_claims_of_one_posting(engine, client, auth_headers, ledger):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    params, _ = ledger
    await submit(client, auth_headers, params, movement(serial_no="A"), movement(serial_no="B"))
    conflict = await run(client, auth_headers, params)
    responses = await asyncio.gather(*(client.post(RECONCILE + "/match", headers=auth_headers, json={
        **params, "bank_entry_id": row["id"], "voucher_entry_id": conflict["voucher_only"][0]["id"],
    }) for row in conflict["bank_only"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert len((await run(client, auth_headers, params))["history"]) == 1


async def test_populated_009_keeps_legacy_links_and_guards_downgrade(
    engine, async_session, client, auth_headers, test_period, test_accounts, test_user, test_user2,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL migrations")
    from tests.conftest import _create_voucher

    # Build a legacy posting without the immutable snapshots added in 017.
    bank = await bank_account(async_session)
    params = scope(bank, test_period)
    voucher = await _create_voucher(
        async_session, test_user, test_period, test_accounts[2], bank, "posted",
        amount=Decimal("500"), auditor=test_user2, posted=True,
    )
    await async_session.commit()
    async with engine.begin() as connection:
        await connection.run_sync(_migrate, command.downgrade, "009")
    # Only insert columns that existed in 009. Load the current ORM after
    # upgrading through the matching and original statement migrations.
    await async_session.execute(BankJournal.__table__.insert().values(
        date=date(2026, 6, 1), period_id=UUID(params["period_id"]), account_id=UUID(params["account_id"]),
        debit=500, credit=0, balance=500, voucher_id=voucher.id, summary="历史收款",
    ))
    await async_session.commit()
    async with engine.begin() as connection:
        await connection.run_sync(_migrate, command.upgrade, "head")
    result = await run(client, auth_headers, params)
    assert result["matched"][0]["source"] == "import"
    assert result["history"][0]["operator"] == "历史导入"
    with pytest.raises(DBAPIError, match="Cannot downgrade 010"):
        async with engine.begin() as connection:
            await connection.run_sync(_check_downgrade_guard, "010")
