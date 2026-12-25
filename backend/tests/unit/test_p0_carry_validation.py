"""An automatic carry must clear auxiliary balances without inventing allocations."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.models.account import Account
from app.services.carry_forward import _offset_entries
from app.services.voucher_validation import VoucherValidationError


@pytest.mark.parametrize("second", [-500, -100])
def test_offset_each_customer_even_when_the_source_nets_to_zero(second):
    source, first_id, second_id = uuid4(), uuid4(), uuid4()
    target = Account(id=uuid4(), code="4103", aux_types=[])
    entries = _offset_entries({source: {
        (("单位", first_id),): Decimal(500),
        (("单位", second_id),): Decimal(second),
    }}, target, "结转")

    assert {
        entry.auxiliaries[0].counterparty_id: entry.debit_amount - entry.credit_amount
        for entry in entries if entry.account_id == source
    } == {first_id: -500, second_id: -second}
    assert all(not entry.auxiliaries for entry in entries if entry.account_id == target.id)
    assert len(entries) == (2 if second == -500 else 3)
    assert sum(e.debit_amount - e.credit_amount for e in entries) == 0


def test_target_retains_only_required_dimensions_and_groups_their_net():
    unit, sales, research, project, employee = (uuid4() for _ in range(5))
    target = Account(id=uuid4(), code="1122", aux_types=["项目", "单位"])
    source = uuid4()
    entries = _offset_entries({source: {
        (("个人", employee), ("单位", unit), ("部门", dept), ("项目", project)): Decimal(net)
        for dept, net in ((sales, 60), (research, -20))
    }}, target, "结转")

    assert [e.row_number for e in entries] == [1, 2, 3]
    assert [len(e.auxiliaries) for e in entries] == [4, 4, 2]
    assert entries[-1].account_id == target.id and entries[-1].debit_amount == 40
    assert {a.counterparty_id or a.project_id for a in entries[-1].auxiliaries} == {unit, project}


def test_missing_target_dimension_cannot_be_borrowed_from_another_source():
    target = Account(id=uuid4(), code="1122", aux_types=["单位"])
    with pytest.raises(VoucherValidationError, match="1122 缺少单位"):
        _offset_entries({
            uuid4(): {(("单位", uuid4()),): Decimal("90.10")},
            uuid4(): {(): Decimal("-90.10")},
        }, target, "结转")
