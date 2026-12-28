"""Evidence from one supplier VAT invoice. No filename inference or accounting defaults.

The batch worker stores this JSON separately from manual corrections. An empty
issues list means only that the OCR evidence passed the checks below. Identity,
account mapping, period and duplicate checks still belong to the batch service.
"""

import asyncio
import re
import unicodedata
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from app.ai.aliyun_ocr import AliyunOcrError, is_configured, recognize_mixed_invoices
from app.config import Settings

# Only value probabilities in [0, 1] are accepted. keyProb describes a label,
# so even a score of 1 there is no evidence for the extracted *value*.
MIN_VALUE_PROB = Decimal("0.98")
VAT_TYPES = {
    "增值税发票", "增值税普通发票", "增值税专用发票", "增值税电子普通发票", "增值税电子专用发票",
    "电子发票(普通发票)", "电子发票(增值税专用发票)",
}
FIELD_KEYS = {
    "invoice_no": ("invoiceNumber",),
    "invoice_code": ("invoiceCode",),
    "issue_date": ("invoiceDate",),
    "amount": ("invoiceAmountPreTax",),
    "tax_amount": ("invoiceTax",),
    "total_amount": ("totalAmount",),
    "counterparty_name": ("sellerName",),
    "seller_tax_id": ("sellerTaxNumber", "sellerTaxId"),
    "buyer_name": ("buyerName", "purchaserName"),
    "buyer_tax_id": ("buyerTaxNumber", "purchaserTaxNumber", "buyerTaxId"),
    "summary": ("itemName", "goodsName", "commodityName"),
}
LABELS = {
    "invoice_no": "发票号码", "invoice_code": "发票代码", "issue_date": "开票日期",
    "amount": "不含税金额", "tax_amount": "税额", "total_amount": "价税合计",
    "counterparty_name": "销售方名称", "seller_tax_id": "销售方税号",
    "buyer_name": "购买方名称", "buyer_tax_id": "购买方税号", "summary": "项目名称",
}
MONEY_FIELDS = ("amount", "tax_amount", "total_amount")


def _text(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    # Exclude characters not representable in PostgreSQL JSONB.
    return str(value).encode("utf-8", errors="replace").decode().replace("\x00", "").strip()


def _score(raw) -> str | None:
    value = _text(raw.get("valueProb", raw.get("confidence"))) if isinstance(raw, dict) else ""
    return value if re.fullmatch(r"(?:0(?:\.[0-9]{1,16})?|1(?:\.0{1,16})?)", value) else None


def normalize_field(name: str, raw) -> str | None:
    """Canonical JSON strings for both OCR and human input, never round money."""
    value = unicodedata.normalize("NFKC", _text(raw))
    if not value or len(value) > 200:
        return None
    if name in MONEY_FIELDS:
        if not re.fullmatch(r"¥?\s*(?:[0-9]{1,16}|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?", value):
            return None
        amount = Decimal(value.removeprefix("¥").replace(",", ""))
        if amount >= 10**16 or (amount == 0 and name != "tax_amount"):
            return None
        return f"{amount:.2f}"
    if name == "issue_date":
        match = re.fullmatch(r"(20[0-9]{2})(?:[-/.年]([0-9]{1,2})[-/.月]([0-9]{1,2})日?|([0-9]{2})([0-9]{2}))", value)
        if match:
            year, m, d, mm, dd = match.groups()
            try:
                return date(int(year), int(m or mm), int(d or dd)).isoformat()
            except ValueError:
                pass
        return None
    patterns = {
        "invoice_no": r"(?:[0-9]{8}|[0-9]{20})",
        "invoice_code": r"(?:[0-9]{10}|[0-9]{12})",
        "seller_tax_id": r"[A-Z0-9]{15,20}",
        "buyer_tax_id": r"[A-Z0-9]{15,20}",
    }
    if name in patterns:
        value = "".join(value.split()).upper()
        return value if re.fullmatch(patterns[name], value) else None
    return value


def _failure(code: str, message: str, *, count=None, pages=None) -> dict:
    return {
        "source": "aliyun", "count": count, "pages": pages, "fields": {}, "evidence": {},
        "issues": [{"code": code, "message": message}],
    }


def _raw_value(raw):
    return raw.get("value") if isinstance(raw, dict) else raw


def _structured_data(result: dict, data: dict) -> dict:
    """Reconcile Aliyun prism fields with their actual values, not just field labels."""
    data = dict(data)
    details = data.get("invoiceDetails")
    if isinstance(details, list) and details:
        # Do not classify a mixed order by its first product.
        for name in FIELD_KEYS["summary"]:
            data.pop(name, None)
        if len(details) == 1 and isinstance(details[0], dict):
            data["itemName"] = details[0].get("itemName")
    evidence = result.get("prism_keyValueInfo")
    if not isinstance(evidence, list):
        return data
    for field, aliases in FIELD_KEYS.items():
        key = next((name for name in aliases if name in data), None)
        if key is None or isinstance(data[key], dict):
            continue
        lookup = "invoiceDetails" if field == "summary" and details else key
        matches = [e for e in evidence if isinstance(e, dict) and e.get("key") == lookup]
        if len(matches) != 1:
            continue
        value, score = matches[0].get("value"), matches[0].get("valueProb")
        if type(score) is not int or not 0 <= score <= 100:
            continue
        if lookup == "invoiceDetails":
            if value != details:
                continue
        elif normalize_field(field, value) != normalize_field(field, data[key]):
            continue
        data[key] = {"value": data[key], "valueProb": str(Decimal(score) / 100)}
    return data


def parse_invoice(response: dict, *, pages: int | None = 1) -> dict:
    """Parse saved RecognizeMixedInvoices Data without calling any service."""
    if type(pages) is not int or pages != 1:
        return _failure("PDF_PAGES", "请拆分为单页 PDF，无法确认页数时请重新导出", pages=pages)
    response = response if isinstance(response, dict) else {}
    subs = response.get("subMsgs")
    count = response.get("count")
    subs = subs if isinstance(subs, list) else []
    if type(count) is not int or count != 1 or len(subs) != 1:
        detected = max(len(subs), count if type(count) is int else 0)
        if detected > 1:
            return _failure("MULTIPLE_INVOICES", f"检测到 {detected} 张票，请拆分后重传", count=detected, pages=pages)
        return _failure("OCR_COUNT", "无法确认单张发票，请检查原件", count=detected, pages=pages)
    sub = subs[0] if isinstance(subs[0], dict) else {}
    label = unicodedata.normalize("NFKC", _text(sub.get("type")))
    if sub.get("op") not in ("invoice", "vat_invoice") or label not in VAT_TYPES:
        return _failure("UNSUPPORTED_INVOICE", "该票种不支持批量制单", count=1, pages=pages)
    result = sub.get("result")
    data = result.get("data", result) if isinstance(result, dict) else None
    if not isinstance(data, dict) or not data:
        return _failure("OCR_EMPTY", "无法提取字段，请重试或补录", count=1, pages=pages)

    data = _structured_data(result, data)
    issues, fields, evidence = [], {}, {}
    currency = _text(_raw_value(data.get("currency"))).upper()
    if currency and currency not in {"CNY", "RMB", "人民币", "¥", "￥"}:
        issues.append({"code": "FOREIGN_CURRENCY", "message": "外币发票请单独处理"})
    for name, keys in FIELD_KEYS.items():
        key = next((k for k in keys if k in data), keys[0])
        raw = data.get(key)
        original = _text(_raw_value(raw))
        value = normalize_field(name, original)
        score = _score(raw)
        evidence[name] = {"key": key, "raw": original[:300], "value": value, "score": score}
        if value is not None:
            fields[name] = value
        if name == "invoice_code" and not original and len(fields.get("invoice_no", "")) == 20:
            continue
        if not value:
            issues.append({"code": "OCR_FIELD", "field": name, "message": f"{LABELS[name]}缺失或格式错误"})
        elif not score or Decimal(score) < MIN_VALUE_PROB:
            issues.append({"code": "OCR_SCORE", "field": name, "message": f"{LABELS[name]}识别依据不足"})
    if all(name in fields for name in MONEY_FIELDS):
        amount, tax, total = (Decimal(fields[name]) for name in MONEY_FIELDS)
        if amount + tax != total:
            issues.append({"code": "AMOUNT_MISMATCH", "message": "不含税金额与税额之和不等于价税合计"})
    return {
        "source": "aliyun", "type": label, "pages": pages, "count": count,
        "fields": fields, "evidence": evidence, "issues": issues,
    }


def _pdf_pages(content: bytes) -> int | None:
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(content), strict=True)
        return None if reader.is_encrypted else len(reader.pages)
    except Exception:
        # Encrypted, malformed or otherwise unreadable PDFs are never assumed
        # to be single page just because the OCR service returned one result.
        return None


async def recognize_invoice(file_path: Path, settings: Settings | None = None) -> dict:
    """Run outside the transaction. Transient errors propagate for bounded retries."""
    settings = settings or Settings()
    if file_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".pdf"}:
        return _failure("UNSUPPORTED_FILE", "只支持 JPG、PNG 或单页 PDF")
    content = await asyncio.to_thread(file_path.read_bytes)
    if file_path.suffix.lower() == ".pdf" or content.startswith(b"%PDF"):
        pages = await asyncio.to_thread(_pdf_pages, content)
        if type(pages) is not int or pages != 1:
            return parse_invoice({}, pages=pages)
        # Only a single page with matching embedded QR and invoice text
        # qualifies for local extraction. No file path or QR payload is logged.
        from app.ai.invoice_pdf import read_invoice_pdf

        local = await asyncio.to_thread(read_invoice_pdf, content)
        if local is not None:
            return local
    if not is_configured(settings):
        return _failure("OCR_UNAVAILABLE", "未配置 OCR，请联系管理员后重试", pages=1)
    try:
        response = await asyncio.to_thread(recognize_mixed_invoices, content, settings)
    except AliyunOcrError:
        raise AliyunOcrError("票据识别服务暂时不可用") from None
    return parse_invoice(response)
