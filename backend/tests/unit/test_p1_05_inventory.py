from decimal import Decimal
from uuid import uuid4

import pytest

from app.models.account import Account
from app.services.carry_forward import _offset_entries
from app.services.voucher_validation import VoucherValidationError, validate_entry


def test_quantity_carry_keeps_each_allocation_and_weights_target_price():
    first, second, source = uuid4(), uuid4(), uuid4()
    a, b = (("单位", first),), (("单位", second),)
    target = Account(id=uuid4(), code="1405", is_quantity=True, aux_types=[])
    entries = _offset_entries(
        {source: {a: Decimal("100"), b: Decimal("300")}}, target, "转入库存",
        quantities={source: {a: Decimal("2"), b: Decimal("3")}},
    )
    assert {
        e.auxiliaries[0].counterparty_id: (e.quantity, e.price, e.credit_amount)
        for e in entries if e.account_id == source
    } == {first: (2, 50, 100), second: (3, 100, 300)}
    destination = entries[-1]
    assert destination.account_id == target.id
    assert (destination.quantity, destination.price, destination.debit_amount) == (5, 80, 400)


@pytest.mark.parametrize("amount,qty", [(20, 0), (-20, 2), (0, 2)])
def test_no_invented_inventory_when_quantity_and_value_disagree(amount, qty):
    source = uuid4()
    with pytest.raises(VoucherValidationError, match="数量"):
        _offset_entries(
            {source: {(): Decimal(amount)}}, Account(id=uuid4()), "结转",
            quantities={source: {(): Decimal(qty)}},
        )


def test_only_quantity_accounts_require_units_and_exact_legacy_reversals_are_possible():
    account = Account(id=uuid4(), code="1405", name="库存", is_enabled=True, is_quantity=True)
    entry = {"row_number": 1, "account_id": account.id, "summary": "历史冲销", "credit_amount": 200}
    with pytest.raises(VoucherValidationError, match="必须填写"):
        validate_entry(entry, account, False)
    assert validate_entry(entry, account, False, reversal=True).quantity is None
    account.is_quantity = False
    assert validate_entry(entry, account, False).quantity is None
