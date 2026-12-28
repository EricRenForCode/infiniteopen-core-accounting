"""Offline evidence for a narrow set of Chinese electronic VAT invoice layouts.

The printed text, including the amount summary row, must agree with the
embedded invoice QR. This is a consistency check, not an authenticity check.
No URLs or other instructions contained in a QR are followed.
"""
import re
import unicodedata
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from app.ai.invoice_ocr import FIELD_KEYS, LABELS, normalize_field


def _read_qr(page):
    import zxingcpp

    # Avoid rendering pages or decoding arbitrary large page photographs.
    objects = page["/Resources"].get("/XObject", {})
    objects = objects.get_object() if objects else {}
    if len(objects) > 24:
        return []
    codes = []
    for key, ref in objects.items():
        obj = ref.get_object()
        size = obj.get("/Width", 0)
        if (obj.get("/Subtype") != "/Image" or size != obj.get("/Height")
                or not 48 <= size <= 1024):
            continue
        for barcode in zxingcpp.read_barcodes(page.images[key].image, formats=zxingcpp.BarcodeFormat.QRCode):
            parts = [part.strip() for part in barcode.text[:512].split(",")]
            if len(parts) >= 6 and parts[0] == "01" and parts[1] in {"10", "31", "32"}:
                codes.append(parts[1:6])
    return codes


def _blocks(page):
    """Text fragments in percentages of page width/height, origin at bottom left."""
    blocks = []
    width, height = float(page.mediabox.width), float(page.mediabox.height)

    def collect(text, cm, tm, font, size):
        value = "".join(unicodedata.normalize("NFKC", text).split())
        if not value:
            return
        x = (tm[4] * cm[0] + tm[5] * cm[2] + cm[4]) / width * 100
        y = (tm[4] * cm[1] + tm[5] * cm[3] + cm[5]) / height * 100
        if 0 <= x <= 100 and 0 <= y <= 100:
            blocks.append((round(x, 2), round(y, 2), value))

    page.extract_text(visitor_text=collect)
    return sorted(blocks)


def _one(options):
    return options[0] if len(options) == 1 else ""


def _conflict():
    return {"source": "pdf_qr", "pages": 1, "count": 1, "fields": {}, "evidence": {},
            "issues": [{"code": "PDF_CONFLICT", "message": "文字与二维码不符，请核实原件后单独处理"}]}


def _read_layout(blocks, qr):
    kind, qr_code, qr_number, qr_amount, qr_date = qr
    legacy = kind == "10"
    header = [(x, y, t) for x, y, t in blocks if x >= 76 and y >= 76]
    number = _one([(x, y, t) for x, y, t in header if re.fullmatch(r"[0-9]{8}" if legacy else r"[0-9]{20}", t)
                   and t == qr_number])
    if not number:
        return _conflict() if any("发票号码" in t for x, y, t in blocks) else None
    _, number_y, _ = number
    date = "".join(t for x, y, t in header if 2 < number_y - y < 5.8 and re.fullmatch("[0-9年月日./-]+", t))
    date_digits = re.sub("[年月日./-]", "", date)
    # Some forms split the date labels into separately positioned glyphs.
    wanted = {"invoice_no": qr_number, "issue_date": date_digits}
    if legacy:
        wanted["invoice_code"] = _one([t for x, y, t in header if y > number_y and re.fullmatch(r"[0-9]{10,12}", t)])
    if date_digits != qr_date or (legacy and wanted["invoice_code"] != qr_code):
        return _conflict()

    for buyer in (True, False):
        if legacy:
            area = [(x,y,t) for x,y,t in blocks if 16 <= x <= 23 and
                    (69 <= y <= 78 if buyer else 17 <= y <= 24)]
        else:
            area = [(x,y,t) for x,y,t in blocks if (9 <= x <= 47 if buyer else 56 <= x <= 96)
                    and 64 <= y <= 81]
        identity = _one([(x,y,t) for x,y,t in area if re.fullmatch("[A-Za-z0-9]{15,20}", t)])
        if identity:
            _, baseline, tax_id = identity
            wanted["buyer_tax_id" if buyer else "seller_tax_id"] = tax_id
            wanted["buyer_name" if buyer else "counterparty_name"] = _one([
                t for x,y,t in area if 1.5 <= y-baseline <= 8.5
                and re.search(r"[\u4e00-\u9fff]{2}", t) and ":" not in t
            ])

    # Find the summary by matching its gross to the adjacent row of net + tax.
    money = [(x,y,t) for x,y,t in blocks if x > 60 and 18 < y < 51 and
             re.fullmatch(r"¥?[0-9,]+\.[0-9]{2}", t)]
    gross = _one([(x,y,t) for x,y,t in money if y < 30 and x > 70])
    if not gross:
        return None
    wanted["total_amount"] = gross[2]
    net = _one([(y,t) for x,y,t in money if y >= 30 and x < 79])
    if not net:
        return None
    wanted["amount"] = net[1]
    wanted["tax_amount"] = _one([t for x,y,t in money if x > 81 and abs(y-net[0]) <= 0.8])
    qr_key = "amount" if legacy else "total_amount"
    if normalize_field(qr_key, wanted[qr_key]) != normalize_field(qr_key, qr_amount):
        return _conflict()

    starts = [(x,y,t) for x,y,t in blocks if x < 8 and net[0] < y < 70 and t.startswith("*")]
    names = {"".join(v for u,h,v in blocks if x <= u < 20 and abs(h-y) <= 0.45)
             for x,y,t in starts}
    # More than one distinct item can require an expense allocation.
    if len(names) == 1:
        summary = next(iter(names))
        if len(starts) == 1:
            # Capture a wrapped product description in the same narrow column.
            x, y, _ = starts[0]
            summary += "".join(t for u,h,t in blocks if abs(u-x) <= 0.5 and 1 < y-h < 4)
        wanted["summary"] = summary

    issues, fields, evidence = [], {}, {}
    if any(any(term in t for term in ("红字发票", "负数发票", "销项负数", "作废")) for _, _, t in blocks):
        issues.append({"code": "UNSUPPORTED_INVOICE", "message": "红字或作废票据请单独核实"})
    complete_title = any("发票" in t and ("增值税" in t or "普通发票" in t) for _,_,t in blocks)
    for key in FIELD_KEYS:
        if key == "invoice_code" and not legacy:
            continue
        raw = wanted.get(key, "")
        value = normalize_field(key, raw)
        if value:
            fields[key] = value
        else:
            issues.append({"code": "OCR_FIELD", "field": key, "message": f"请核对{LABELS[key]}"})
        evidence[key] = {"raw": raw[:200], "value": value, "score": None,
                         "source": "pdf+qr" if key in {"invoice_no", "invoice_code", "issue_date", qr_key} else "pdf"}
    if not complete_title:
        issues.append({"code": "OCR_SCORE", "field": "summary", "message": "无法核实发票标题，请对照原件"})
    if all(k in fields for k in ("amount", "tax_amount", "total_amount")):
        if Decimal(fields["amount"]) + Decimal(fields["tax_amount"]) != Decimal(fields["total_amount"]):
            issues.append({"code": "AMOUNT_MISMATCH", "message": "票面金额与税额无法勾稽"})
    return {"source": "pdf_qr", "type": "电子发票", "pages": 1, "count": 1,
            "fields": fields, "issues": issues, "evidence": evidence}


def read_invoice_pdf(content: bytes):
    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted or len(reader.pages) != 1:
            return None
        page = reader.pages[0]
        if page.rotation:
            return None
        codes = _read_qr(page)
        if not codes:
            return None
        blocks = _blocks(page)
        if len(codes) != 1 or sum("发票号码" in text for _, _, text in blocks) > 1:
            return {"source": "pdf_qr", "pages": 1, "count": len(codes), "fields": {}, "evidence": {},
                    "issues": [{"code": "MULTIPLE_INVOICES", "message": "请拆分多票 PDF 后重传"}]}
        return _read_layout(blocks, codes[0])
    except Exception:
        # Unknown font encodings, unsupported images and malformed forms must
        # never yield a partial automatic pass.
        return None
