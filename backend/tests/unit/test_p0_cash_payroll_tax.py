"""Operating cash rows follow counterpart accounts and signed cash movements."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.cash_flow import Line, Posting, allocate, cash_items


PERIOD = uuid4()
WAGES = ("operating", "支付给职工以及为职工支付的现金")
TAX = ("operating", "支付的各项税费")
REFUND = ("operating", "收到的税费返还")
SALE = ("operating", "销售商品、提供劳务收到的现金")
BUY = ("operating", "购买商品、接受劳务支付的现金")
EQUIPMENT = ("investing", "购建固定资产、无形资产支付的现金")
DISPOSAL = ("investing", "处置固定资产、无形资产收到的现金")


def bank(value):
    return Line("100201", "asset", True, Decimal(value))


def posting(*lines):
    return Posting("V1", PERIOD, lines=list(lines))


@pytest.mark.parametrize("code,kind,row", [
    ("2211", "liability", WAGES), ("22110201", "liability", WAGES),
    ("2221", "liability", TAX), ("222101", "liability", TAX),
    ("640301", "expense", TAX), ("6801", "expense", TAX),
    ("2202", "liability", BUY), ("1123", "asset", BUY),
    ("2211", "asset", BUY),
])
def test_standalone_payment(code, kind, row):
    paid = Decimal("105.19")
    assert allocate(posting(bank(-paid), Line(code, kind, False, paid))) == {row: -paid}


@pytest.mark.parametrize("code,kind,row", [
    ("6001", "revenue", SALE), ("1122", "asset", SALE),
    ("1405", "asset", BUY), ("1403", "asset", BUY),
    ("6601", "expense", BUY), ("6602", "expense", BUY),
    ("2202", "liability", BUY),
])
@pytest.mark.parametrize("sign", [1, -1])
def test_tax_inclusive_sale_purchase_or_return(code, kind, row, sign):
    voucher = posting(
        bank(sign * 113), Line(code, kind, False, Decimal(-sign * 100)),
        Line("222101", "liability", False, Decimal(-sign * 13)),
    )
    assert allocate(voucher) == {row: sign * 113}


@pytest.mark.parametrize("code", ["1601", "1701"])
def test_capital_vat_stays_with_purchase_or_disposal_but_reversal_offsets_purchase(code):
    asset = Line(code, "asset", False, Decimal(100))
    vat = Line("222101", "liability", False, Decimal(13))
    purchase = posting(bank(-113), asset, vat)
    receipt = posting(bank(113), vat._replace(amount=-13), asset._replace(amount=-100))
    assert allocate(purchase) == {EQUIPMENT: -113}
    assert allocate(receipt) == {DISPOSAL: 113}
    original = uuid4()
    receipt.reversal_of = original
    items = cash_items({original: purchase, uuid4(): receipt}, PERIOD, Decimal(0))
    assert items[EQUIPMENT] == 0 and DISPOSAL not in items and TAX not in items and REFUND not in items


def test_supplier_receipt_without_vat_requires_reversal_link_to_offset_payment():
    payable = Line("2202", "liability", False, Decimal(100))
    payment = posting(bank(-100), payable)
    receipt = posting(bank(100), payable._replace(amount=-100))
    assert allocate(receipt) == {SALE: 100}  # Legacy unlinked deposit.
    original = uuid4()
    receipt.reversal_of = original
    items = cash_items({original: payment, uuid4(): receipt}, PERIOD, Decimal(0))
    assert items[BUY] == items[SALE] == 0


def test_mixed_capital_and_office_purchase_does_not_guess_the_vat_split():
    asset = Line("1601", "asset", False, Decimal(100))
    office = Line("6602", "expense", False, Decimal(50))
    vat = Line("222101", "liability", False, Decimal(13))
    pending = ("unclassified", "待核对付款（凭证 V1）")
    assert allocate(posting(bank(-163), asset, office, vat)) == {EQUIPMENT: -100, BUY: -50, pending: -13}
    payable = Line("2202", "liability", False, Decimal(-100))
    assert allocate(posting(bank(-63), vat, office, asset, payable)) == {pending: -63}


def test_partial_payroll_withholding_mixed_settlement_and_ambiguous_partial_payment():
    payroll = Line("2211", "liability", False, Decimal(100))
    tax = Line("222101", "liability", False, Decimal(12))
    assert allocate(posting(bank(-88), payroll, tax._replace(amount=-12))) == {WAGES: -88}
    assert allocate(posting(bank(-112), payroll, tax)) == {WAGES: -100, TAX: -12}
    on_credit = Line("2241", "liability", False, Decimal(-50))
    assert allocate(posting(bank(-62), payroll, tax, on_credit)) == {
        ("unclassified", "待核对付款（凭证 V1）"): -62,
    }
    returned = payroll._replace(amount=-5)
    assert allocate(posting(bank(-100), payroll, bank(5), returned)) == {WAGES: -95}


def test_tax_refund_is_distinct_from_posted_reversal_of_an_ordinary_tax_payment():
    tax = Line("222101", "liability", False, Decimal(25))
    payment = posting(bank(-25), tax)
    refund = posting(bank(25), tax._replace(amount=-25))
    assert allocate(refund) == {REFUND: 25}
    original = uuid4()
    refund.reversal_of = original
    items = cash_items({original: payment, uuid4(): refund}, PERIOD, Decimal(0))
    assert items[TAX] == 0 and REFUND not in items
