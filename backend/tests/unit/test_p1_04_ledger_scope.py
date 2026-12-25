from decimal import Decimal

import pytest

from app.services.ledger_scope import balance_direction


@pytest.mark.parametrize(("amount", "dc", "expected"), [
    (0, "D", "借"), (0, "C", "贷"), (250, "C", "借"), (-250, "D", "贷"),
])
def test_direction_uses_net_debit_and_root_direction_for_zero(amount, dc, expected):
    assert balance_direction(Decimal(amount), dc) == expected
