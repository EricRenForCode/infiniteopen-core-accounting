from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.carry_review import carry_accounts, remaining_amount
from app.services.voucher_validation import VoucherValidationError


def test_carry_residuals_cannot_cancel_across_sources_or_auxiliaries():
    a, b, customer = uuid4(), uuid4(), uuid4()
    totals = {
        a: {(): Decimal("-100.33"), (("单位", customer),): Decimal("70.12")},
        b: {(): Decimal("30.21")},
    }
    assert remaining_amount([a, b], totals) == Decimal("200.66")
    assert remaining_amount([b], totals) == Decimal("30.21")


def test_carry_accounts_deduplicate_sources_and_reject_self_transfer():
    a, b = uuid4(), uuid4()
    rules = {"from_accounts": [str(a), str(a)], "to_account": str(b)}
    assert carry_accounts(rules) == ([a], b)
    with pytest.raises(VoucherValidationError):
        carry_accounts({**rules, "to_account": str(a)})
