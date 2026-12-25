"""P1-07: a reliable serial is unique per account, a weak match needs review."""

import pytest
from pydantic import ValidationError

from app.core.errors import AppException
from app.schemas.cashier import BankJournalImportRow
from app.services.journals import _check_bank_duplicates


def row(**changes):
    return BankJournalImportRow.model_validate({
        "date": "2026-06-09", "summary": "收款", "debit": "500.00", **changes,
    })


def test_serial_cannot_be_confirmed_away_or_disguised_by_changing_amount():
    with pytest.raises(AppException) as exc:
        _check_bank_duplicates([], [
            row(serial_no=" A "), row(serial_no="A", debit=1, confirmed_matches=1),
        ], set())
    assert exc.value.code == "BANK_SERIAL_CONFLICT"
    assert exc.value.detail == {"row": 2, "serial_no": "A"}
    _check_bank_duplicates([], [row(serial_no="A"), row(serial_no="B")], set())


def test_missing_serial_requires_review_even_when_only_one_row_has_a_number():
    for first, second in [(None, "A"), ("A", " "), (None, "")]:
        with pytest.raises(AppException) as exc:
            _check_bank_duplicates([], [row(serial_no=first), row(serial_no=second)], set())
        assert exc.value.code == "BANK_REVIEW_REQUIRED"
        assert exc.value.detail == {"row": 2, "matches": 1}
        _check_bank_duplicates([], [
            row(serial_no=first), row(serial_no=second, confirmed_matches=1),
        ], set())


def test_same_amount_different_counterparties_and_directions_remain_distinct():
    _check_bank_duplicates([], [
        row(counterparty="甲"), row(counterparty="乙"), row(counterparty="甲", credit=500, debit=0),
    ], set())


@pytest.mark.parametrize("bad", [True, 0, -1, "1"])
def test_confirmation_requires_a_positive_integer_count(bad):
    with pytest.raises(ValidationError):
        row(confirmed_matches=bad)
