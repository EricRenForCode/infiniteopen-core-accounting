from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from app.api.v1.fixed_assets import _card_response
from app.models.asset import FixedAsset, FixedAssetDisposal


def test_card_before_disposal_excludes_future_charges_and_event():
    asset = FixedAsset(
        id=uuid4(), name="设备", code="A", category="电子", purchase_date=date(2026, 5, 1),
        purchase_amount=Decimal("1200"), accumulated_depreciation=Decimal("200"),
        net_value=Decimal("1000"), useful_life_months=12, monthly_depreciation=100,
        salvage_value=0, depreciation_method="straight", status="disposed",
        created_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
    )
    event = FixedAssetDisposal(
        asset_id=asset.id, period_id=uuid4(), disposal_date=date(2026, 7, 31),
        disposal_amount=Decimal("920.40"),
    )
    june = _card_response(asset, event, end=date(2026, 6, 30), future=Decimal("100"))
    assert (june.status, june.accumulated_depreciation, june.net_value) == ("in_use", 100, 1100)
    assert june.disposal_date is june.disposal_amount is june.disposal_period_id is None
    july = _card_response(asset, event, end=date(2026, 7, 31))
    assert (july.status, july.net_value) == ("disposed", 1000)
    assert july.disposal_date == event.disposal_date
    assert july.disposal_amount == Decimal("920.40")
    assert july.disposal_period_id == event.period_id
    assert asset.status == "disposed" and asset.accumulated_depreciation == 200
