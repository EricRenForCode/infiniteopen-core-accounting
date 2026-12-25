"""Migrate a populated 004 schema and verify both downgrade guards on PostgreSQL."""

from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.models.asset import FixedAsset, FixedAssetDepreciation
from app.models.cashier import BankJournal, CashJournal


def _migrate(connection, operation, revision):
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    cfg.attributes["connection"] = connection
    operation(cfg, revision)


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
    for journal in (CashJournal, BankJournal):
        async_session.add(journal(**attrs, voucher_id=posted_voucher.id))
    await async_session.commit()

    await migrate(command.upgrade, "006")
    await async_session.refresh(asset)
    assert (asset.accumulated_depreciation, asset.net_value) == (200, 1000)
    assert await async_session.scalar(select(FixedAssetDepreciation.id)) is None
    for journal in (CashJournal, BankJournal):
        assert await async_session.scalar(select(journal.voucher_id)) == posted_voucher.id
        with pytest.raises(IntegrityError):
            async with async_session.begin_nested():
                async_session.add(journal(**attrs, voucher_id=uuid4()))
                await async_session.flush()
        async_session.add(journal(**attrs, voucher_id=None))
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
