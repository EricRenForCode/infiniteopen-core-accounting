"""Pure review checks independent of task timing and database ordering."""

import pytest
from fastapi import HTTPException

from app.api.v1.invoice_reviews import Review, _edit
from app.models.invoice_batch import InvoiceBatchItem
from app.services.invoice_matches import duplicate_issues, match_signature
from app.services.invoice_review import field_issues


def subject():
    return InvoiceBatchItem(fields={
        "invoice_no": "1" * 20, "issue_date": "2026-06-03", "voucher_date": "2026-06-30",
        "confirm_date_change": True, "amount": "20.00", "tax_amount": "2.00", "total_amount": "22.00",
        "counterparty_name": "模拟卖家", "seller_tax_id": "A" * 18, "buyer_name": "模拟买家",
        "buyer_tax_id": "B" * 18, "summary": "办公用品",
    }, decision={}, evidence={"ocr_issues": []})


def test_review_one_field_cannot_approve_other_fields():
    item = subject()
    item.evidence["ocr_issues"] = [
        {"code": "OCR_SCORE", "field": "issue_date"},
        {"code": "OCR_SCORE", "field": "amount"},
    ]
    _edit(item, Review(version=1, action="edit", fields={"issue_date": "2026-06-02"}))
    assert item.fields["voucher_date"] == "2026-06-02"
    assert not item.fields["confirm_date_change"]
    assert field_issues(item) == [{"code": "OCR_SCORE", "field": "amount"}]
    _edit(item, Review(version=1, action="edit", fields={"amount": "20.00"}))
    assert field_issues(item) == []


@pytest.mark.parametrize("code", ["MULTIPLE_INVOICES", "PDF_PAGES", "UNSUPPORTED_INVOICE", "FOREIGN_CURRENCY"])
def test_manual_fields_do_not_bypass_structural_errors(code):
    item = subject()
    item.evidence["ocr_issues"] = [{"code": code}]
    _edit(item, Review(version=1, action="edit", fields=item.fields))
    assert field_issues(item) == [{"code": code}]


@pytest.mark.parametrize("patch", [
    {"reviewed_fields": ["amount"]}, {"confirm_date_change": "false"}, {"amount": "22.001"},
    {"buyer_tax_id": "wrong"}, {"duplicate_matches": []}, {"manual_entries": [{}]},
])
def test_cannot_patch_internal_state_or_round_money(patch):
    with pytest.raises(HTTPException) as err:
        _edit(subject(), Review(version=1, action="edit", fields=patch))
    assert err.value.status_code == 422


def test_duplicates_are_bound_to_reviewed_identities():
    match = {
        "document_id": "A", "voucher_id": None, "reason": "同号", "blocked": False,
        "identity": ["number", "file", None], "same_batch": False,
    }
    decision = {"duplicate_matches": match_signature([match])}
    assert not duplicate_issues([match], decision)
    assert duplicate_issues([{**match, "voucher_id": "new"}], decision)
    assert duplicate_issues([{**match, "blocked": True}], decision)
    assert duplicate_issues([{**match, "identity": ["different"]}], decision)


def test_modified_fields_must_be_saved_before_posting_choices_are_reconfirmed():
    item = subject()
    item.decision = {"debit_code": "6602", "entries_stale": True}
    with pytest.raises(HTTPException, match="先保存票面"):
        _edit(item, Review(version=1, action="edit", fields={"summary": "另一种用途"}, confirm_entries=True))


def test_verified_input_uses_exact_checked_bytes(monkeypatch, tmp_path):
    from app.services.document_duplicates import storage_name
    from app.services.invoice_analysis import _verified_source

    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    content = b"\xff\xd8\xffapproved"
    key = storage_name(content, ".jpg")
    path = tmp_path / "original_documents" / key
    path.parent.mkdir()
    path.write_bytes(content)
    verified = _verified_source(key, len(content))
    path.write_bytes(b"another file")
    assert verified.read_bytes() == content
    assert _verified_source(key, len(content)) is None
    assert _verified_source("../" + key, len(content)) is None
