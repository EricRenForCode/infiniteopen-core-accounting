"""Review versions cover visible master data and respect frozen labels."""

from datetime import datetime, timezone

import pytest

from app.api.v1.vouchers import _review_version
from app.models.account import Account
from app.models.user import User
from app.models.voucher import Voucher, VoucherEntry


@pytest.mark.parametrize(("field", "updated"), [
    ("name", "原材料"), ("quantity_unit", "吨"), ("is_quantity", False), ("aux_types", ["单位"]),
])
def test_review_version_tracks_unfrozen_account_settings(field, updated):
    account = Account(name="库存商品", code="1405", quantity_unit="件", is_quantity=True, aux_types=[])
    voucher = Voucher(updated_at=datetime.now(timezone.utc), entries=[VoucherEntry(account=account)])
    preview = _review_version(voucher)
    setattr(account, field, updated)
    assert _review_version(voucher) != preview


def test_null_historical_unit_and_signatures_never_fall_back_to_new_labels():
    account = Account(name="库存商品", code="1405", quantity_unit=None)
    entry = VoucherEntry(account=account)
    entry.freeze_account(account)
    voucher = Voucher(
        updated_at=datetime.now(timezone.utc), entries=[entry],
        creator=User(display_name="原制单人"), auditor=User(display_name="原审核人"),
        creator_name_snapshot="原制单人", auditor_name_snapshot="原审核人",
    )
    preview = _review_version(voucher)
    account.name = "新版库存"
    account.quantity_unit = "箱"
    voucher.creator.display_name = "新制单人"
    voucher.auditor.display_name = "新审核人"
    assert (entry.account_name, entry.quantity_unit) == ("库存商品", None)
    assert (voucher.creator_name, voucher.auditor_name) == ("原制单人", "原审核人")
    assert _review_version(voucher) == preview
