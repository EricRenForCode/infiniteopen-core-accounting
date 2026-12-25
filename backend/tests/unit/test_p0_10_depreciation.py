"""P0-10 — one durable charge per fixed asset and open period."""

import asyncio
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models.asset import FixedAsset, FixedAssetDepreciation
from app.models.period import Period


ASSETS = "/api/v1/fixed-assets"


async def _asset(client, headers, code="FA-01", **changes):
    response = await client.post(ASSETS, headers=headers, json={
        "code": code, "name": "办公设备", "category": "设备",
        "purchase_date": "2026-01-15", "purchase_amount": "1200.00",
        "salvage_value": 0, "useful_life_months": 12, **changes,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _charge(client, headers, period_id, asset_id=None, expected=200, **confirmation):
    action = f"{asset_id}/depreciate" if asset_id else "depreciate-batch"
    response = await client.post(
        f"{ASSETS}/{action}", headers=headers,
        json={"period_id": str(period_id), **confirmation},
    )
    assert response.status_code == expected, response.text
    return response.json()


async def _cards(client, headers, period_id):
    response = await client.get(ASSETS, headers=headers, params={"period_id": str(period_id)})
    assert response.status_code == 200, response.text
    return {c["id"]: c for c in response.json()["items"]}


async def _report(client, headers, period_id):
    response = await client.get(f"{ASSETS}/reports", headers=headers, params={"period_id": str(period_id)})
    assert response.status_code == 200, response.text
    return response.json()


async def test_single_batch_and_close_share_one_charge(
    client, async_session, auth_headers, test_period, test_user,
):
    first = await _asset(client, auth_headers)
    second = await _asset(client, auth_headers, "FA-02")
    future = await _asset(client, auth_headers, "FA-03", purchase_date="2026-07-01")
    june = test_period.id
    result = await _charge(client, auth_headers, june, first)
    assert Decimal(result["monthly_depreciation"]) == Decimal(result["accumulated_depreciation"]) == 100
    assert Decimal(result["net_value"]) == 1100
    await _charge(client, auth_headers, june, first, 409)
    await _charge(client, auth_headers, june, future, 400)

    batch = await _charge(client, auth_headers, june)
    assert [r["asset_id"] for r in batch] == [second]
    assert await _charge(client, auth_headers, june) == []
    await _charge(client, auth_headers, june, second, 409)
    cards = await _cards(client, auth_headers, june)
    assert cards[first]["depreciation_status"] == cards[second]["depreciation_status"] == "recorded"
    assert cards[future]["depreciation_status"] == "before_purchase"

    closed = await client.post(f"/api/v1/periods/{june}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    for target in [first, None]:
        error = await _charge(client, auth_headers, june, target, 409)
        assert "结账" in error["error"]["message"]
        await _charge(client, auth_headers, uuid4(), target, 404)
    assert await _cards(client, auth_headers, june) == {
        **cards, future: {**cards[future], "depreciation_status": "closed"},
    }
    charges = (await async_session.scalars(select(FixedAssetDepreciation))).all()
    assert {c.asset_id for c in charges} == {UUID(first), UUID(second)}
    assert all(c.period_id == june and c.amount == 100 and c.recorded_by == test_user.id for c in charges)
    assert all(c.accumulated_depreciation == 100 and c.net_value == 1100 for c in charges)

    before = await _report(client, auth_headers, june)
    assert before["total_assets"] == 2
    assert Decimal(before["total_accumulated_depreciation"]) == 200
    assert Decimal(before["total_net_value"]) == 2200
    july = await async_session.scalar(select(Period.id).where(Period.month == 7))
    await async_session.commit()
    assert len(await _charge(client, auth_headers, july)) == 3
    assert Decimal((await _report(client, auth_headers, july))["total_accumulated_depreciation"]) == 500
    assert await _report(client, auth_headers, june) == before


async def test_legacy_card_needs_review_without_inventing_history(
    client, auth_headers, async_session, test_period, test_user,
):
    aid = await _asset(client, auth_headers)
    asset = await async_session.get(FixedAsset, UUID(aid))
    asset.accumulated_depreciation = Decimal("300")
    asset.net_value = Decimal("900")
    may = Period(year=2026, month=5, status="open")
    july = Period(year=2026, month=7, status="open")
    async_session.add_all([may, july])
    await async_session.commit()
    june = test_period.id
    assert (await _cards(client, auth_headers, june))[aid]["depreciation_status"] == "legacy_review"
    assert await _charge(client, auth_headers, june) == []
    await _charge(client, auth_headers, june, aid, 409)
    await _charge(client, auth_headers, june, aid, 409, confirmed_legacy_accumulated="200")
    assert not (await async_session.scalars(select(FixedAssetDepreciation))).all()
    await async_session.refresh(asset)
    assert asset.accumulated_depreciation == 300 and asset.net_value == 900
    await async_session.commit()
    original_report = await _report(client, auth_headers, may.id)
    assert original_report["legacy_balance_count"] == 1

    result = await _charge(client, auth_headers, june, aid, confirmed_legacy_accumulated="300.00")
    assert Decimal(result["accumulated_depreciation"]) == 400
    await _charge(client, auth_headers, june, aid, 409, confirmed_legacy_accumulated="300")
    await _charge(client, auth_headers, may.id, aid, 409)
    assert await _charge(client, auth_headers, may.id) == []
    assert (await _cards(client, auth_headers, may.id))[aid]["depreciation_status"] == "later_recorded"
    assert await _report(client, auth_headers, may.id) == original_report
    assert len(await _charge(client, auth_headers, july.id)) == 1
    charges = (await async_session.scalars(select(FixedAssetDepreciation))).all()
    assert len(charges) == 2 and {c.period_id for c in charges} == {june, july.id}
    confirmed = next(c for c in charges if c.period_id == june)
    assert confirmed.confirmed_legacy_accumulated == 300
    assert confirmed.recorded_by == test_user.id and confirmed.created_at is not None
    assert all(c.amount == 100 for c in charges)


async def test_sum_of_years_uses_confirmed_month_count(client, auth_headers, async_session, test_period):
    aid = await _asset(
        client, auth_headers, useful_life_months=24, depreciation_method="sum_of_years",
        purchase_date="2025-01-15",
    )
    asset = await async_session.get(FixedAsset, UUID(aid))
    asset.accumulated_depreciation = Decimal("800")
    asset.net_value = Decimal("400")
    await async_session.commit()
    await _charge(client, auth_headers, test_period.id, aid, 409, confirmed_legacy_accumulated=800)
    result = await _charge(
        client, auth_headers, test_period.id, aid,
        confirmed_legacy_accumulated=800, confirmed_legacy_months=12,
    )
    assert Decimal(result["monthly_depreciation"]) == Decimal("33.33")
    assert Decimal(result["net_value"]) == Decimal("366.67")
    charge = await async_session.scalar(select(FixedAssetDepreciation))
    assert charge.confirmed_legacy_months == 12


async def test_database_rejects_duplicate_asset_period(
    client, auth_headers, async_session, test_period, test_user,
):
    aid = await _asset(client, auth_headers)
    await _charge(client, auth_headers, test_period.id, aid)
    async_session.add(FixedAssetDepreciation(
        asset_id=UUID(aid), period_id=test_period.id, amount=100,
        accumulated_depreciation=200, net_value=1000, recorded_by=test_user.id,
    ))
    with pytest.raises(IntegrityError) as exc:
        await async_session.flush()
    assert "unique" in str(exc.value).lower()
    await async_session.rollback()
    asset = await async_session.get(FixedAsset, UUID(aid))
    assert asset.accumulated_depreciation == 100 and asset.net_value == 1100


@pytest.mark.parametrize("other_batch", [False, True])
async def test_concurrent_charges_share_period_lock(
    engine, client, auth_headers, async_session, test_period, other_batch,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("requires separate PostgreSQL connections and row locks")
    aid = await _asset(client, auth_headers)
    single = f"{ASSETS}/{aid}/depreciate"
    other = f"{ASSETS}/depreciate-batch" if other_batch else single
    waiting = text("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'relation' AND relation = 'periods'::regclass
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND mode = 'RowShareLock' AND cardinality(pg_blocking_pids(pid)) > 0
    """)
    body = {"period_id": str(test_period.id)}
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        async with engine.begin() as gate:
            await gate.execute(select(Period.id).where(Period.id == test_period.id).with_for_update())
            one = group.create_task(client.post(single, headers=auth_headers, json=body))
            two = group.create_task(client.post(other, headers=auth_headers, json=body))
            while await gate.scalar(waiting) < 2:
                await asyncio.sleep(0.01)

    first, second = one.result(), two.result()
    if other_batch:
        assert second.status_code == 200, second.text
        assert (first.status_code, len(second.json())) in {(200, 0), (409, 1)}
    else:
        assert sorted([first.status_code, second.status_code]) == [200, 409]
    charges = (await async_session.scalars(select(FixedAssetDepreciation))).all()
    assert len(charges) == 1 and charges[0].amount == 100
    asset = await async_session.get(FixedAsset, UUID(aid))
    assert asset.accumulated_depreciation == 100 and asset.net_value == 1100


async def test_downgrade_refuses_to_drop_depreciation_records(
    engine, client, auth_headers, test_period, async_session,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL migration and populated table")
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory
    from sqlalchemy.exc import DBAPIError

    aid = await _asset(client, auth_headers)
    await _charge(client, auth_headers, test_period.id, aid)

    def downgrade(connection):
        directory = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
        with Operations.context(MigrationContext.configure(connection)):
            directory.get_revision("006").module.downgrade()

    with pytest.raises(DBAPIError, match="Cannot downgrade"):
        async with engine.begin() as conn:
            await conn.run_sync(downgrade)
    charge = await async_session.scalar(select(FixedAssetDepreciation))
    assert charge.asset_id == UUID(aid) and charge.amount == 100


@pytest.mark.asyncio
async def test_close_check_uses_period_records(client, auth_headers, test_period):
    async def status():
        result = await client.get(
            "/api/v1/carry-forward/check", params={"period_id": str(test_period.id)},
            headers=auth_headers,
        )
        assert result.status_code == 200, result.text
        return next(c["status"] for c in result.json()["checks"] if c["id"] == 3)

    future = await _asset(client, auth_headers, "FUTURE", purchase_date="2026-07-01")
    assert future and await status() == "pass"
    card = await _asset(client, auth_headers)
    assert await status() == "warn"
    await _charge(client, auth_headers, test_period.id, card)
    assert await status() == "pass"
