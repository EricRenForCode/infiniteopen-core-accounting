"""Offline replay of labelled, authorized OCR responses. Never reads images or calls OCR."""

import argparse
from collections import Counter
import json
from pathlib import Path

from app.ai.invoice_ocr import FIELD_KEYS, normalize_field, parse_invoice


def evaluate(cases: list) -> dict:
    totals, mismatches, rows = Counter(), Counter(), []
    if not isinstance(cases, list) or not cases:
        raise ValueError("需要非空 JSON 数组")
    for index, case in enumerate(cases, 1):
        if not isinstance(case, dict) or type(case.get("expected_clear")) is not bool:
            raise ValueError(f"第 {index} 项缺 expected_clear")
        expected = case.get("expected")
        if (not isinstance(expected, dict) or expected.keys() - FIELD_KEYS.keys()
                or not isinstance(case.get("response"), dict) or "pages" not in case):
            raise ValueError(f"第 {index} 项数据结构有误")
        required = set(FIELD_KEYS)
        if len(str(expected.get("invoice_no", ""))) == 20:
            required.remove("invoice_code")
        normalized = {k: normalize_field(k, v) for k, v in expected.items()}
        if case["expected_clear"] and any(not normalized.get(k) for k in required):
            raise ValueError(f"第 {index} 项标准答案不完整")
        result = parse_invoice(case["response"], pages=case["pages"])
        errors = [k for k, v in normalized.items() if v != result["fields"].get(k)]
        mismatches.update(errors)
        passed = not result["issues"]
        unsafe = bool(passed and (errors or not case["expected_clear"]))
        totals["processed"] += 1
        totals["review"] += not passed
        totals["missed_invoice"] += not result["count"] and case["expected_clear"]
        totals["unsafe_clear"] += unsafe
        rows.append({"index": index, "mismatched": errors, "unsafe_clear": unsafe,
                     "issues": sorted({issue["code"] for issue in result["issues"]})})
    return {"totals": dict(totals), "field_mismatches": dict(mismatches), "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="仅在本机对照已标注的 OCR 响应")
    parser.add_argument("cases", type=Path)
    args = parser.parse_args()
    try:
        report = evaluate(json.loads(args.cases.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(1 if report["totals"]["unsafe_clear"] else 0)
