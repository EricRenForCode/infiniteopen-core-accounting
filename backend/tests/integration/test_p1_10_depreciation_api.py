"""Asset calendar, terminal charges, and audited catch-up on an open period."""

from decimal import Decimal as D
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.asset import FixedAsset, FixedAssetDepreciation
from app.models.period import Period

ASSETS = "/api/v1/fixed-assets"


async def _create(client, headers, code="A", **changes):
    data = dict(
        code=code, name="电脑", category="电子", purchase_date="2026-05-02",
        purchase_amount=1200, salvage_value=0, useful_life_months=12,
    )
    response = await client.post(ASSETS, headers=headers, json={**data, **changes})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _charge(client, headers, period, aid=None, expected=200, **changes):
    path = f"{aid}/depreciate" if aid else "depreciate-batch"
    response = await client.post(
        f"{ASSETS}/{path}", headers=headers, json={"period_id": str(period.id), **changes},
    )
    assert response.status_code == expected, response.text
    return response.json()


async def _check(client, headers, period):
    r = await client.get(
        "/api/v1/carry-forward/check", headers=headers, params={"period_id": str(period.id)},
    )
    assert r.status_code == 200, r.text
    return next(c for c in r.json()["checks"] if c["id"] == 3)


async def _later(session, month):
    year, month0 = divmod(month - 1, 12)
    period = Period(year=2026 + year, month=month0 + 1, status="open")
    session.add(period)
    await session.commit()
    return period


async def test_life_limits_and_exact_last_charge(client, auth_headers, test_period, async_session):
    straight = await _create(client, auth_headers, purchase_amount=1000, useful_life_months=3)
    years = await _create(
        client, auth_headers, "B", useful_life_months=6, depreciation_method="sum_of_years",
    )
    double = await _create(client, auth_headers, "C", depreciation_method="double_declining")
    for number in range(1, 14):
        period = test_period if number == 1 else await _later(async_session, number + 5)
        results = {r["asset_id"]: r for r in await _charge(client, auth_headers, period)}
        for aid, life in [(straight, 3), (years, 6), (double, 12)]:
            assert (aid in results) == (number <= life)
            if number == life:
                assert D(results[aid]["net_value"]) == 0
                if aid == straight:
                    assert D(results[aid]["monthly_depreciation"]) == D("333.34")
            if number == life + 1:
                await _charge(client, auth_headers, period, aid, 400)
    assert len((await async_session.scalars(select(FixedAssetDepreciation))).all()) == 21


async def test_rejects_skipped_open_and_absent_months_without_partial_batch(
    client, auth_headers, test_period, async_session,
):
    aid = await _create(client, auth_headers)
    july = await _later(async_session, 7)
    await _create(client, auth_headers, "B", purchase_date="2026-07-01")
    for target in (aid, None):
        response = await _charge(client, auth_headers, july, target, 409)
        assert "2026年6月" in response["error"]["message"]
    assert await async_session.scalar(select(FixedAssetDepreciation)) is None
    await async_session.commit()
    await _charge(client, auth_headers, test_period, aid)
    assert len(await _charge(client, auth_headers, july)) == 2
    september = await _later(async_session, 9)
    err = await _charge(client, auth_headers, september, aid, 409)
    assert "2026年8月" in err["error"]["message"]


async def test_disposal_in_a_later_month_keeps_earlier_missing_charge_visible(
    client, auth_headers, test_period, async_session,
):
    aid = await _create(client, auth_headers)
    july = await _later(async_session, 7)
    resp = await client.post(
        f"{ASSETS}/{aid}/dispose", headers=auth_headers,
        json={"period_id": str(july.id), "disposal_date": "2026-07-10", "disposal_amount": 800},
    )
    assert resp.status_code == 200
    assert (await _check(client, auth_headers, test_period))["status"] == "warn"
    assert (await _check(client, auth_headers, july))["status"] == "pass"
    batch = await _charge(client, auth_headers, test_period)
    assert len(batch) == 1 and batch[0]["asset_id"] == aid
    assert (await _check(client, auth_headers, test_period))["status"] == "pass"
    await _charge(client, auth_headers, july, aid, 400)
    card = await async_session.get(FixedAsset, UUID(aid))
    assert card.status == "disposed" and card.net_value == 1100


@pytest.mark.parametrize("closed", [False, True])
async def test_old_gap_needs_explicit_confirmation_and_open_later_periods(
    client, auth_headers, test_period, test_user, async_session, closed,
):
    aid = await _create(client, auth_headers)
    july = await _later(async_session, 7)
    card = await async_session.get(FixedAsset, UUID(aid))
    card.accumulated_depreciation = 100
    card.net_value = 1100
    later = FixedAssetDepreciation(
        asset_id=card.id, period_id=july.id, amount=100,
        accumulated_depreciation=100, net_value=1100, recorded_by=test_user.id,
    )
    async_session.add(later)
    if closed:
        july.status = "closed"
    await async_session.commit()
    await _charge(client, auth_headers, test_period, aid, 409)
    await _charge(client, auth_headers, test_period, None, 409)
    await _charge(client, auth_headers, test_period, aid, 422, confirm_catch_up="true")
    result = await _charge(
        client, auth_headers, test_period, aid, 409 if closed else 200, confirm_catch_up=True,
    )
    await async_session.refresh(later)
    await async_session.refresh(card)
    rows = (await async_session.scalars(select(FixedAssetDepreciation))).all()
    if closed:
        assert len(rows) == 1 and later.net_value == card.net_value == 1100
    else:
        assert len(rows) == 2 and later.net_value == card.net_value == 1000
        assert later.amount == 100 and later.accumulated_depreciation == 200
        earlier = next(row for row in rows if row.period_id == test_period.id)
        assert earlier.recorded_by == test_user.id
        assert earlier.net_value == D(result["net_value"]) == 1100
        assert earlier.amount == earlier.accumulated_depreciation == 100


async def test_declining_balance_legacy_needs_months_and_cannot_exceed_life(
    client, auth_headers, test_period, async_session,
):
    aid = await _create(client, auth_headers, depreciation_method="double_declining")
    card = await async_session.get(FixedAsset, UUID(aid))
    card.accumulated_depreciation = 1100
    card.net_value = 100
    await async_session.commit()
    await _charge(client, auth_headers, test_period, aid, 409, confirmed_legacy_accumulated=1100)
    last = await _charge(
        client, auth_headers, test_period, aid,
        confirmed_legacy_accumulated=1100, confirmed_legacy_months=11,
    )
    assert D(last["net_value"]) == 0 and D(last["monthly_depreciation"]) == 100
    july = await _later(async_session, 7)
    await _charge(client, auth_headers, july, aid, 400)


async def test_legacy_rounding_requires_term_and_never_spills_a_cent(
    client, auth_headers, test_period, async_session,
):
    aid = await _create(client, auth_headers, purchase_amount=1000, useful_life_months=3)
    card = await async_session.get(FixedAsset, UUID(aid))
    card.accumulated_depreciation = D("666.66")
    card.net_value = D("333.34")
    await async_session.commit()
    await _charge(client, auth_headers, test_period, aid, 409, confirmed_legacy_accumulated="666.66")
    last = await _charge(
        client, auth_headers, test_period, aid,
        confirmed_legacy_accumulated="666.66", confirmed_legacy_months=2,
    )
    assert D(last["monthly_depreciation"]) == D("333.34") and D(last["net_value"]) == 0


async def test_legacy_accelerated_card_can_confirm_missing_count_on_new_row(
    client, auth_headers, test_period, test_user, async_session,
):
    aid = await _create(client, auth_headers, depreciation_method="double_declining")
    july = await _later(async_session, 7)
    card = await async_session.get(FixedAsset, UUID(aid))
    card.accumulated_depreciation = 1100
    card.net_value = 100
    earlier = FixedAssetDepreciation(
        asset_id=card.id, period_id=test_period.id, amount=20, recorded_by=test_user.id,
        accumulated_depreciation=1100, net_value=100, confirmed_legacy_accumulated=1080,
    )
    async_session.add(earlier)
    await async_session.commit()
    await _charge(client, auth_headers, july, aid, 409)
    await _charge(client, auth_headers, july, aid, confirmed_legacy_accumulated=1100, confirmed_legacy_months=11)
    await async_session.refresh(earlier)
    assert earlier.confirmed_legacy_months is None and earlier.net_value == 100
    last = await async_session.scalar(select(FixedAssetDepreciation).where(FixedAssetDepreciation.period_id == july.id))
    assert last.confirmed_legacy_months == 10 and last.net_value == 0
