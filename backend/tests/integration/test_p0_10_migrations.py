"""Migrate populated PostgreSQL schemas and verify downgrade guards."""

from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import insert, select
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.review import voucher_action
from app.models.asset import FixedAsset, FixedAssetDepreciation
from app.models.cashier import BankJournal, CashJournal


def _migrate(connection, operation, revision):
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    cfg.attributes["connection"] = connection
    operation(cfg, revision)


def _check_downgrade_guard(connection, revision):
    """Exercise an earlier revision's own guard when newer snapshots also block downgrade."""
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    with Operations.context(MigrationContext.configure(connection)):
        ScriptDirectory.from_config(cfg).get_revision(revision).module.downgrade()


@pytest.mark.asyncio
async def test_populated_004_to_006_preserves_links_and_blocks_lossy_downgrades(
    engine, async_session, posted_voucher, test_cash_account, test_period, test_user,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL migration and foreign key test")

    async def migrate(operation, revision):
        async with engine.begin() as connection:
            await connection.run_sync(_migrate, operation, revision)

    await async_session.commit()
    await migrate(command.downgrade, "004")
    attrs = dict(
        account_id=test_cash_account.id, period_id=test_period.id, date=date(2026, 6, 15),
        credit=5000, summary="支付差旅费", balance=0,
    )
    asset = FixedAsset(
        code="LEGACY", name="设备", category="电子", purchase_date=date(2026, 1, 5),
        purchase_amount=1200, useful_life_months=12, accumulated_depreciation=200, net_value=1000,
    )
    async_session.add(asset)
    # Insert only columns present in 004/006, before statement_balance (015).
    for journal in (CashJournal, BankJournal):
        await async_session.execute(insert(journal.__table__).values(**attrs, voucher_id=posted_voucher.id))
    await async_session.commit()

    await migrate(command.upgrade, "006")
    await async_session.refresh(asset)
    assert (asset.accumulated_depreciation, asset.net_value) == (200, 1000)
    assert await async_session.scalar(select(FixedAssetDepreciation.id)) is None
    for journal in (CashJournal, BankJournal):
        assert await async_session.scalar(select(journal.voucher_id)) == posted_voucher.id
        with pytest.raises(IntegrityError):
            async with async_session.begin_nested():
                await async_session.execute(insert(journal.__table__).values(**attrs, voucher_id=uuid4()))
        await async_session.execute(insert(journal.__table__).values(**attrs, voucher_id=None))
    await async_session.commit()
    with pytest.raises(DBAPIError, match="Cannot downgrade 005"):
        await migrate(command.downgrade, "004")

    charge = FixedAssetDepreciation(
        asset_id=asset.id, period_id=test_period.id, recorded_by=test_user.id,
        amount=100, accumulated_depreciation=300, net_value=900,
    )
    async_session.add(charge)
    await async_session.commit()
    with pytest.raises(DBAPIError, match="Cannot downgrade.*depreciation"):
        await migrate(command.downgrade, "005")
    assert await async_session.scalar(select(FixedAssetDepreciation.id)) == charge.id
    for journal in (CashJournal, BankJournal):
        assert await async_session.scalar(select(journal.id).where(journal.voucher_id.is_(None)))


@pytest.mark.asyncio
async def test_008_preserves_legacy_drafts_and_protects_review_history(
    engine, async_session, client, auth_headers, auth_headers_user2, draft_voucher,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL migration and foreign key test")

    async def migrate(operation, revision):
        async with engine.begin() as connection:
            await connection.run_sync(_migrate, operation, revision)

    url = f"/api/v1/vouchers/{draft_voucher.id}"
    await async_session.commit()
    await migrate(command.downgrade, "007")
    await migrate(command.upgrade, "head")
    legacy = (await client.get(url, headers=auth_headers)).json()
    assert legacy["status"] == "draft" and legacy["rejections"] == []
    assert (await voucher_action(client, f"{url}/audit", headers=auth_headers_user2)).status_code == 409
    assert (await client.post(f"{url}/submit", headers=auth_headers)).status_code == 200
    with pytest.raises(DBAPIError, match="Cannot downgrade 008"):
        async with engine.begin() as connection:
            await connection.run_sync(_check_downgrade_guard, "008")
    result = await client.post(f"{url}/reject", headers=auth_headers_user2, json={"reason": "补齐票据"})
    assert result.status_code == 200
    assert (await client.put(url, headers=auth_headers, json={"attachments": 3})).json()["status"] == "draft"
    with pytest.raises(DBAPIError, match="Cannot downgrade 008"):
        async with engine.begin() as connection:
            await connection.run_sync(_check_downgrade_guard, "008")
    saved = (await client.get(url, headers=auth_headers)).json()
    assert saved["rejections"] == result.json()["rejections"]
