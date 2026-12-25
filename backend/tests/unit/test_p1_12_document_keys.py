"""P1-12: compare stable server-owned identifiers, never the upload name."""

from app.services.document_duplicates import content_key, invoice_key, storage_name


def test_invoice_key_handles_ocr_spacing_and_fullwidth_numbers():
    assert invoice_key(" ＩＮＶ－０ ０１ ") == invoice_key("Inv-001")
    assert invoice_key("001") != invoice_key("1")
    assert invoice_key(None) == invoice_key("　") == ""


async def test_independent_storage_keys_and_legacy_files_share_a_content_identity(monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    root = tmp_path / "original_documents"
    root.mkdir()
    (root / "old.pdf").write_bytes(b"same")
    one, two = storage_name(b"same", ".pdf"), storage_name(b"same", ".png")
    assert one != two
    assert await content_key(one) == await content_key(two) == await content_key("old.pdf")
    assert await content_key(one) != await content_key(storage_name(b"else", ".pdf"))
    assert await content_key("missing.pdf") is None
    assert await content_key("../original_documents/old.pdf") is None
