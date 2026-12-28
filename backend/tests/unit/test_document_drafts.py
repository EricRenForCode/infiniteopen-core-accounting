"""Untrusted OCR suggestions must pass through the voucher schema."""

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.document_drafts import _entry


def test_legacy_editor_empty_side_and_canonical_preview_are_compatible():
    account_id = uuid4()
    raw = {"account_code": " 1001 ", "credit_amount": "5.50", "debit_amount": ""}
    entry = _entry(raw, 2, {"1001": account_id}, "办公费")
    assert entry.account_id == account_id
    assert entry.credit_amount == Decimal("5.50")
    assert entry.debit_amount == 0 and entry.summary == "办公费"
    assert _entry(entry.model_dump(mode="json"), 2, {}, None) == entry


@pytest.mark.parametrize("invalid", [
    {"account_code": "missing"},
    {"account_id": str(uuid4())},
    {"debit_amount": "-1"},
    {"debit_amount": "1.234"},
    {"debit_amount": "NaN"},
    {"credit_amount": "garbage"},
    {"credit_amount": "1"},
    {"quantity": "0.00001"},
    {"auxiliaries": [{"aux_type": "部门"}]},
])
def test_invalid_suggestion_must_not_be_coerced_or_silently_dropped(invalid):
    line = {"account_code": "6602", "debit_amount": "42.00", **invalid}
    with pytest.raises(HTTPException) as exc:
        _entry(line, 1, {"6602": uuid4()}, "费用")
    assert exc.value.status_code == 409
