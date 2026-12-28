"""Confirmation commands carry an approval ID only. The server owns the amounts."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.invoice_confirmations import Confirm
from app.services.invoice_confirmations import _totals


def test_confirm_rejects_empty_key_or_attempt_to_override_entries():
    request = {"confirmation_id": uuid4(), "idempotency_key": "same-key"}
    assert Confirm(**request).idempotency_key == "same-key"
    for changes in [{"entries": []}, {"item_ids": []}, {"idempotency_key": "   "}]:
        with pytest.raises(ValidationError):
            Confirm(**{**request, **changes})


def test_exact_totals_and_imbalance():
    def plan(amount):
        return {"total_amount": amount, "entries": [
            {"debit_amount": amount, "credit_amount": "0"},
            {"debit_amount": "0", "credit_amount": amount},
        ]}
    items = [plan("0.10"), plan("0.20")]
    assert _totals(items) == {"total_amount": "0.30", "total_debit": "0.30", "total_credit": "0.30"}
    items[1]["entries"][0]["debit_amount"] = "0.21"
    with pytest.raises(HTTPException, match="不一致"):
        _totals(items)


def test_verify_attachment_reads_bytes_and_rejects_symlinks_or_late_replacement(tmp_path, monkeypatch):
    from app.services.document_duplicates import storage_name
    from app.services.invoice_files import attachment_unchanged, verified_source

    data = b"test"
    key = storage_name(data, ".jpg")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    root = tmp_path / "original_documents"
    root.mkdir()
    path = root / key
    assert not verified_source(key, len(data))
    path.write_bytes(data)
    checked = verified_source(key, len(data))
    verified = checked.name, checked.revision
    assert attachment_unchanged(root, key, verified)
    assert not verified_source("../" + key, len(data))
    path.write_bytes(b"bad!")
    assert not verified_source(key, len(data))
    path.unlink()
    target = tmp_path / "elsewhere"
    target.write_bytes(data)
    path.symlink_to(target)
    assert not verified_source(key, len(data))
    assert not attachment_unchanged(root, key, verified)


@pytest.mark.parametrize("kind,field", [
    ("部门", "department_id"), ("个人", "individual_id"),
    ("单位", "counterparty_id"), ("项目", "project_id"),
])
def test_approved_archive_identity_is_scoped_to_auxiliary_type(kind, field):
    from app.services.invoice_confirmations import _auxiliary_key

    identity = uuid4()
    assert _auxiliary_key({"aux_type": kind, field: str(identity)}) == (kind, identity)
