"""Synthetic Aliyun payloads. Never transmit an invoice to a provider in tests."""

from io import BytesIO

import pytest

from app.ai import invoice_ocr
from app.ai.aliyun_ocr import AliyunOcrError
from evaluate_invoice_ocr import evaluate


def response(**overrides):
    data = {
        "invoiceNumber": "00004256", "invoiceCode": "012345678901", "invoiceDate": "2026年6月3日",
        "invoiceAmountPreTax": "￥1,000", "invoiceTax": "130", "totalAmount": "1130.00",
        "sellerName": "模拟供应商", "sellerTaxNumber": "A" * 18,
        "purchaserName": "模拟买方", "purchaserTaxNumber": "B" * 18, "itemName": "纸张",
        **overrides,
    }
    return {"count": 1, "subMsgs": [{
        "op": "invoice", "type": "增值税电子普通发票",
        "result": {"data": {k: {"value": v, "valueProb": 0.99} for k, v in data.items()}},
    }]}


def test_50_labelled_responses():
    cases = []
    for i in range(50):
        label = {
            "invoice_no": f"{i:08d}", "invoice_code": "012345678901", "issue_date": "2026-06-03",
            "amount": "1000.00", "tax_amount": "130.00", "total_amount": "1130.00",
            "counterparty_name": "模拟供应商", "seller_tax_id": "A" * 18,
            "buyer_name": "模拟买方", "buyer_tax_id": "B" * 18, "summary": "纸张",
        }
        sample = response(invoiceNumber=label["invoice_no"])
        if i >= 42:
            sample["subMsgs"][0]["result"]["data"].pop("invoiceNumber")
        cases.append({"pages": 1, "response": sample, "expected": label, "expected_clear": i < 42})
    report = evaluate(cases)
    assert report["totals"] == {"processed": 50, "review": 8, "unsafe_clear": 0, "missed_invoice": 0}
    assert report["field_mismatches"] == {"invoice_no": 8}
    cases[0]["expected"]["invoice_no"] = "10000000"
    assert evaluate(cases)["totals"]["unsafe_clear"] == 1


def test_separate_raw_evidence_and_fields():
    result = invoice_ocr.parse_invoice(response())
    assert not result["issues"]
    assert result["fields"]["invoice_no"] == "00004256"
    assert result["fields"]["invoice_code"] == "012345678901"
    assert result["evidence"]["amount"] == {
        "raw": "￥1,000", "key": "invoiceAmountPreTax", "score": "0.99", "value": "1000.00",
    }
    assert "entries" not in result


@pytest.mark.parametrize("source, missing", [
    ({"invoiceNumber": ""}, "invoice_no"), ({"totalAmount": ""}, "total_amount"),
    ({"totalAmount": "1,13,0"}, "total_amount"), ({"invoiceDate": "2026-02-30"}, "issue_date"),
    ({"invoiceTax": ""}, "tax_amount"), ({"invoiceTax": "NaN"}, "tax_amount"),
    ({"invoiceAmountPreTax": "1000.001"}, "amount"), ({"invoiceAmountPreTax": "-1000.00"}, "amount"),
])
def test_missing_or_invalid_values_never_inferred(source, missing):
    result = invoice_ocr.parse_invoice(response(**source))
    assert missing not in result["fields"]
    assert result["issues"][0]["field"] == missing


@pytest.mark.parametrize("score", [None, 0.8, -1, "NaN", 98, True])
def test_require_actual_value_confidence(score):
    payload = response()
    number = payload["subMsgs"][0]["result"]["data"]["invoiceNumber"]
    number.update({"keyProb": 1, "valueProb": score})
    assert invoice_ocr.parse_invoice(payload)["issues"][0]["code"] == "OCR_SCORE"


def test_amount_difference_zero_tax_and_foreign_currency():
    assert invoice_ocr.parse_invoice(response(totalAmount="1130.01"))["issues"][0]["code"] == "AMOUNT_MISMATCH"
    assert invoice_ocr.parse_invoice(response(currency="USD"))["issues"][0]["code"] == "FOREIGN_CURRENCY"
    valid = response(invoiceNumber="0" * 20, invoiceCode="", invoiceTax="0", totalAmount="1000")
    assert not invoice_ocr.parse_invoice(valid)["issues"]


def test_multiple_invoices_never_returns_first_even_with_wrong_count():
    payload = response()
    payload["subMsgs"] *= 2
    result = invoice_ocr.parse_invoice(payload)
    assert result["count"] == 2
    assert result["issues"][0]["code"] == "MULTIPLE_INVOICES"
    assert result["fields"] == {}
    payload = response()
    payload["count"] = 3
    assert invoice_ocr.parse_invoice(payload)["count"] == 3


async def test_unconfigured_or_failed_ocr_never_guesses_from_filename(monkeypatch, tmp_path):
    path = tmp_path / "办公_2026-12-01_100.jpg"
    path.write_bytes(b"fixture")
    monkeypatch.setattr(invoice_ocr, "is_configured", lambda s: False)
    unavailable = await invoice_ocr.recognize_invoice(path)
    assert unavailable["issues"][0]["code"] == "OCR_UNAVAILABLE" and not unavailable["fields"]

    def fail(*args):
        raise AliyunOcrError("secret")

    monkeypatch.setattr(invoice_ocr, "is_configured", lambda s: True)
    monkeypatch.setattr(invoice_ocr, "recognize_mixed_invoices", fail)
    with pytest.raises(AliyunOcrError, match="暂时不可用") as error:
        await invoice_ocr.recognize_invoice(path)
    assert "secret" not in str(error.value)


async def test_bad_pdf_not_sent(monkeypatch, tmp_path):
    path = tmp_path / "invoice.pdf"
    path.write_bytes(b"%PDF-1.4\n/Type /Page")
    monkeypatch.setattr(invoice_ocr, "is_configured", lambda s: True)
    monkeypatch.setattr(invoice_ocr, "recognize_mixed_invoices", lambda *args: pytest.fail("unexpected OCR"))
    assert (await invoice_ocr.recognize_invoice(path))["issues"][0]["code"] == "PDF_PAGES"


@pytest.mark.parametrize("pages", [1, 2])
async def test_pdf_coverage(monkeypatch, tmp_path, pages):
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(100, 100)
    payload = BytesIO()
    writer.write(payload)
    path = tmp_path / "invoice.pdf"
    path.write_bytes(payload.getvalue())
    monkeypatch.setattr(invoice_ocr, "is_configured", lambda s: True)
    monkeypatch.setattr(invoice_ocr, "recognize_mixed_invoices", lambda *args: response())
    result = await invoice_ocr.recognize_invoice(path)
    assert result["pages"] == pages
    assert bool(result["issues"]) == (pages != 1)


def test_aliyun_prism_percentage_requires_matching_value_and_single_item():
    payload = response()
    sub = payload["subMsgs"][0]
    sub["type"] = "增值税发票"
    data = {key: obj["value"] for key, obj in sub["result"]["data"].items()}
    data["invoiceDetails"] = [{"itemName": data.pop("itemName")}]
    prism = [{"key": k, "value": v, "valueProb": 98, "keyProb": 100} for k, v in data.items()]
    sub["result"] = {"data": data, "prism_keyValueInfo": prism}
    result = invoice_ocr.parse_invoice(payload)
    assert not result["issues"] and result["fields"]["summary"] == "纸张"
    prism[0]["value"] = "00000000"
    prism[1]["valueProb"] = 1
    data["invoiceDetails"].append({"itemName": "设备"})
    assert {i["field"] for i in invoice_ocr.parse_invoice(payload)["issues"]} == {
        "invoice_no", "invoice_code", "summary",
    }
