"""Each balance belongs to one line selected by account type, then code."""

from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.api.v1.reports import _balance_sheet_line, _export_balance_sheet_excel
from app.schemas.report import BalanceSheetResponse, StatementItem, StatementSection


@pytest.mark.parametrize("kind, code, expected", [
    ("equity", "4003", "其他权益"),
    ("equity", "400301", "其他权益"),
    ("equity", "EQ-A", "其他权益"),
    ("equity", "100201", "其他权益"),
    ("equity", "2202-A", "其他权益"),
    ("equity", "400101", "实收资本"),
    ("equity", "4002", "资本公积"),
    ("equity", "410101", "盈余公积"),
    ("equity", "4103", "未分配利润"),
    ("equity", "4104-A", "未分配利润"),
    ("expense", "4001", "未分配利润"),
    ("revenue", "1001-A", "未分配利润"),
    ("asset", "1602-A", "累计折旧"),
    ("liability", "2501-A", "长期借款"),
])
def test_balance_sheet_line_respects_account_type(kind, code, expected):
    assert _balance_sheet_line(kind, code) == expected


def test_excel_preserves_exact_equity_amounts_and_totals():
    # Valid NUMERIC(18, 2) values must not lose the cent through a float conversion.
    amounts = {"closing": "9007199254740991.99", "opening": "0.01"}
    equity = StatementItem(name="其他权益", closing=Decimal(amounts["closing"]), opening=Decimal("0.01"))
    sheet = Workbook().active
    _export_balance_sheet_excel(sheet, 1, BalanceSheetResponse(
        period={}, template={},
        sections=[StatementSection(label="所有者权益", items=[equity], subtotal=amounts)],
        totals={"assets": amounts, "liabilities_equity": amounts},
    ))
    rows = {row[0].strip(): row[1:] for row in sheet.values if row[0]}
    for label in ("其他权益", "所有者权益合计", "负债及所有者权益总计"):
        assert rows[label] == ("9,007,199,254,740,991.99", "0.01")
