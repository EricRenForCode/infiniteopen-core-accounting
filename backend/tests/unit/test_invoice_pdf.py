"""Fabricated fields only. No production documents are fixtures."""
from io import BytesIO

from PIL import Image
from pypdf import PdfReader
import pytest
import zxingcpp

from app.ai import invoice_ocr, invoice_pdf

QR = ["32", "", "3" * 20, "106.00", "20261123"]
BLOCKS = [
    (35, 91, "电子发票(普通发票)"), (73, 91, "发票号码:"), (81, 91, "3" * 20),
    (81, 87, "2026年11月23日"), (10, 75, "示例购买方"), (58, 75, "示例销售方"),
    (26, 69, "B" * 18), (75, 69, "S" * 18),
    (3, 59, "*服务*示例"), (3, 56, "*服务*示例"),
    (68, 33, "100.00"), (93, 33, "6.00"), (76, 27, "¥106.00"),
]


def test_checks_qr_total_date_number_and_text_layer():
    result = invoice_pdf._read_layout(BLOCKS, QR)
    assert result["fields"]["total_amount"] == "106.00"
    assert result["fields"]["buyer_tax_id"] == "B" * 18
    assert not result["issues"]
    for index, value in [(2, "9" * 20), (3, "999"), (4, "20260101")]:
        changed = list(QR)
        changed[index] = value
        assert invoice_pdf._read_layout(BLOCKS, changed)["issues"][0]["code"] == "PDF_CONFLICT"


def test_legacy_qr_uses_net_and_separate_invoice_code():
    legacy = ["10", "0" * 12, "7" * 8, "100.00", "20261123"]
    blocks = [*BLOCKS[:2], (79,94,"0"*12), (79,91,"7"*8), (79,87,"20261123"),
              (18,76,"示例购买方"), (18,72,"B"*18), (18,23,"示例销售方"), (18,19,"S"*18),
              *BLOCKS[8:]]
    result = invoice_pdf._read_layout(blocks, legacy)
    assert result["fields"]["invoice_no"] == "7" * 8
    assert result["fields"]["invoice_code"] == "0" * 12
    assert not result["issues"]


@pytest.mark.parametrize("change,code", [
    ([(5, 51, "*其他*商品")], "OCR_FIELD"),
    ([(20, 91, "作废")], "UNSUPPORTED_INVOICE"),
    ([(90, 33, "999.00")], "OCR_FIELD"),
])
def test_conflicting_evidence_requires_review(change, code):
    result = invoice_pdf._read_layout([*BLOCKS, *change], QR)
    assert code in {issue["code"] for issue in result["issues"]}


async def test_embedded_qr_leaves_worker_only_for_unreadable_files(monkeypatch, tmp_path):
    # Exercise native QR codec and PDF image extraction with generated data.
    barcode = zxingcpp.create_barcode("01," + ",".join(QR), zxingcpp.BarcodeFormat.QRCode)
    image = Image.fromarray(zxingcpp.write_barcode_to_image(barcode, scale=6)).convert("RGB")
    stream = BytesIO()
    image.save(stream, format="PDF")
    content = stream.getvalue()
    assert invoice_pdf._read_qr(PdfReader(BytesIO(content)).pages[0]) == [QR]
    monkeypatch.setattr(invoice_pdf, "_blocks", lambda page: BLOCKS)
    monkeypatch.setattr(invoice_ocr, "is_configured", lambda s: True)
    monkeypatch.setattr(invoice_ocr, "recognize_mixed_invoices", lambda *a: pytest.fail("external OCR"))
    path = tmp_path / "sample.pdf"
    path.write_bytes(content)
    assert (await invoice_ocr.recognize_invoice(path))["source"] == "pdf_qr"
    monkeypatch.setattr(invoice_pdf, "_read_qr", lambda page: [QR, QR])
    result = await invoice_ocr.recognize_invoice(path)
    assert result["issues"][0]["code"] == "MULTIPLE_INVOICES"
