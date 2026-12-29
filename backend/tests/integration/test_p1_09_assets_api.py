"""P1-09. Card basis and disposal dates must preserve closed asset reports."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.asset import FixedAssetDisposal
from app.models.period import Period

BASE = "/api/v1/fixed-assets"
CARD = dict(
    code="A", name="电脑", category="电子", purchase_date="2026-06-02",
    purchase_amount=1200, salvage_value=0, useful_life_months=12,
)


async def _create(client, headers):
    res = await client.post(BASE, headers=headers, json=CARD)
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _report(client, headers, period_id):
    res = await client.get(f"{BASE}/reports", params={"period_id": str(period_id)}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


async def test_edit_unposted_card_and_protect_basis_after_depreciation(client, auth_headers, test_period):
    card = await _create(client, auth_headers)
    url = f"{BASE}/{card}"

    async def update(**fields):
        return await client.put(url, headers=auth_headers, json=fields)

    assert (await update(purchase_amount=None)).status_code == 422
    assert (await update(salvage_value=1400)).status_code == 400
    response = await update(purchase_amount=2400)
    assert response.status_code == 200
    assert Decimal(response.json()["net_value"]) == 2400
    assert Decimal(response.json()["monthly_depreciation"]) == 200
    assert (await update(status="disposed")).status_code == 409
    assert (await update(purchase_date="2026-05-02")).status_code == 409
    charge = await client.post(
        url + "/depreciate", headers=auth_headers, json={"period_id": str(test_period.id)},
    )
    assert charge.status_code == 200
    for change in [
        {"purchase_amount": 1800}, {"salvage_value": 50}, {"category": "其他"},
        {"depreciation_method": "sum_of_years"}, {"useful_life_months": 36},
    ]:
        assert (await update(**change)).status_code == 409
    metadata = await update(name="配发电脑", purchase_amount=2400)
    assert metadata.status_code == 200 and Decimal(metadata.json()["net_value"]) == 2200


async def test_closed_period_protected_and_disposal_effective_in_its_own_month(
    client, auth_headers, test_period, async_session, test_user,
):
    asset_id = await _create(client, auth_headers)
    url = f"{BASE}/{asset_id}"
    june = str(test_period.id)
    charge = await client.post(url + "/depreciate", headers=auth_headers, json={"period_id": june})
    assert charge.status_code == 200
    close = await client.post(f"/api/v1/periods/{june}/close", headers=auth_headers)
    assert close.status_code == 200, close.text
    before = await _report(client, auth_headers, june)
    assert Decimal(before["total_net_value"]) == 1100
    edit = await client.put(url, headers=auth_headers, json={"purchase_amount": 2400})
    assert edit.status_code == 409
    body = dict(period_id=june, disposal_date="2026-06-30", disposal_amount="900.15")
    refused = await client.post(url + "/dispose", headers=auth_headers, json=body)
    assert refused.status_code == 409
    july = str(await async_session.scalar(select(Period.id).where(Period.month == 7)))
    await async_session.commit()
    body.update(period_id=july, disposal_date="2026-07-12")
    r = await client.post(url + "/dispose", headers=auth_headers, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["disposal_period_id"] == july and r.json()["disposal_date"] == "2026-07-12"
    assert (await client.post(url + "/dispose", headers=auth_headers, json=body)).status_code == 409
    assert (await client.put(url, headers=auth_headers, json={"status": "in_use"})).status_code == 409
    assert await _report(client, auth_headers, june) == before
    assert (await _report(client, auth_headers, july))["by_status"][0]["status"] == "disposed"
    for pid, state in [(june, "in_use"), (july, "disposed")]:
        res = await client.get(BASE, headers=auth_headers, params={"period_id": pid, "status": state})
        assert res.status_code == 200 and res.json()["total"] == 1
        card = res.json()["items"][0]
        assert card["status"] == state
        assert card["disposal_amount"] == ("900.15" if pid == july else None)
    event = await async_session.get(FixedAssetDisposal, UUID(asset_id))
    assert event.recorded_by == test_user.id and event.disposal_date == date(2026, 7, 12)
    assert event.disposal_amount == Decimal("900.15") and str(event.period_id) == july


async def test_closed_period_protects_even_uncharged_cards(client, auth_headers, test_period):
    card = await _create(client, auth_headers)
    close = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert close.status_code == 200
    edit = await client.put(f"{BASE}/{card}", headers=auth_headers, json={"purchase_amount": 2300})
    assert edit.status_code == 409
    create = await client.post(BASE, headers=auth_headers, json={**CARD, "code": "B"})
    assert create.status_code == 409
    assert Decimal((await _report(client, auth_headers, test_period.id))["total_original_value"]) == 1200


async def test_disposal_checks_date_and_charge_order(client, auth_headers, async_session, test_period):
    card = await _create(client, auth_headers)
    url = f"{BASE}/{card}"
    body = dict(period_id=str(test_period.id), disposal_date="2026-06-02", disposal_amount=0)
    for change, expected in [
        (dict(period_id=str(uuid4())), 404), (dict(disposal_date="2026-06-01"), 400),
        (dict(disposal_date="2026-07-01"), 400), (dict(disposal_amount=-5), 422),
        (dict(disposal_amount="10.123"), 422),
    ]:
        r = await client.post(url + "/dispose", headers=auth_headers, json={**body, **change})
        assert r.status_code == expected, r.text
    june = await client.post(
        url + "/depreciate", headers=auth_headers, json={"period_id": str(test_period.id)},
    )
    assert june.status_code == 200
    july = Period(year=2026, month=7, status="open")
    async_session.add(july)
    await async_session.commit()
    charge = await client.post(
        url + "/depreciate", headers=auth_headers, json={"period_id": str(july.id)},
    )
    assert charge.status_code == 200
    assert (await client.post(url + "/dispose", headers=auth_headers, json=body)).status_code == 409
    assert await async_session.scalar(select(FixedAssetDisposal)) is None


async def test_009_preserves_undated_legacy_cards_and_prevents_history_loss(
    engine, client, auth_headers, test_period, async_session,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL migration support")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    def migrate(conn, command_fn, revision):
        cfg = Config()
        cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
        cfg.attributes["connection"] = conn
        command_fn(cfg, revision)

    await async_session.commit()
    await _create(client, auth_headers)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, command.downgrade, "008")
        await conn.execute(text("UPDATE fixed_assets SET status = 'disposed' WHERE code = 'A'"))
        await conn.run_sync(migrate, command.upgrade, "head")
    report = await _report(client, auth_headers, test_period.id)
    assert report["undated_disposal_count"] == 1
    assert report["by_status"][0]["status"] == "disposed"
    assert await async_session.scalar(select(FixedAssetDisposal)) is None
    await async_session.commit()
    res = await client.post(BASE, headers=auth_headers, json={**CARD, "code": "B"})
    body = dict(period_id=str(test_period.id), disposal_date="2026-06-20", disposal_amount="80.15")
    r = await client.post(f"{BASE}/{res.json()['id']}/dispose", headers=auth_headers, json=body)
    assert r.status_code == 200, r.text
    with pytest.raises(DBAPIError, match="Cannot downgrade 009"):
        async with engine.begin() as conn:
            await conn.run_sync(migrate, command.downgrade, "008")
    assert (await async_session.scalar(select(FixedAssetDisposal))).disposal_amount == Decimal("80.15")
