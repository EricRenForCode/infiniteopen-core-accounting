"""Cash allocation uses both sides of each voucher, without parsing prose."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.cash_flow import CashFlowError, Line, Posting, allocate, cash_items


PERIOD = uuid4()


def cash(value):
    return Line("1002", "asset", True, Decimal(value))


def test_only_external_fee_survives_internal_bank_transfer():
    statement = allocate(Posting("T", PERIOD, lines=[
        cash("-205.35"), Line("1001", "asset", True, Decimal("200")),
        Line("6602", "expense", False, Decimal("5.35")),
    ]))
    assert statement == {("operating", "购买商品、接受劳务支付的现金"): Decimal("-5.35")}


def test_preserve_real_gross_receipts_and_payments_when_net_is_zero():
    statement = allocate(Posting("G", PERIOD, lines=[
        cash(400), cash(-400), Line("200101", "liability", False, Decimal(-400)),
        Line("160101", "asset", False, Decimal(400)),
    ]))
    assert statement == {
        ("financing", "取得借款收到的现金"): 400,
        ("investing", "购建固定资产、无形资产支付的现金"): -400,
    }


def test_only_allocate_a_partial_payment_when_counterpart_is_unambiguous():
    equipment = Line("1601", "asset", False, Decimal(300))
    payable = Line("2202", "liability", False, Decimal(-200))
    office = Line("6602", "expense", False, Decimal(50))
    purchase = ("investing", "购建固定资产、无形资产支付的现金")
    assert allocate(Posting("P", PERIOD, lines=[cash(-100), payable, equipment])) == {purchase: -100}
    full = allocate(Posting("F", PERIOD, lines=[cash(-350), equipment, office]))
    assert full == {purchase: -300, ("operating", "购买商品、接受劳务支付的现金"): -50}
    partial = Posting("M", PERIOD, lines=[cash(-150), equipment, office, payable])
    assert allocate(partial) == {("unclassified", "待核对付款（凭证 M）"): -150}


def test_chain_reinstates_original_category_and_rejects_orphan_or_inconsistent_links():
    original, reverse, restore = uuid4(), uuid4(), uuid4()
    loan = Line("2501", "liability", False, Decimal(-900))
    entries = [cash(900), loan]
    postings = {
        original: Posting("A", PERIOD, lines=entries),
        reverse: Posting("B", PERIOD, original, [cash(-900), loan._replace(amount=Decimal(900))]),
        restore: Posting("C", PERIOD, reverse, entries),
    }
    amounts = cash_items(postings, PERIOD, Decimal(900))
    assert amounts["financing", "取得借款收到的现金"] == 900
    assert amounts["financing", "偿还债务支付的现金"] == 0
    with pytest.raises(CashFlowError, match="发生额不一致"):
        cash_items(postings, PERIOD, Decimal(0))
    with pytest.raises(CashFlowError, match="冲销关系不完整"):
        cash_items({reverse: postings[reverse]}, PERIOD, Decimal(-900))
    postings[reverse].lines[1] = loan._replace(code="6001", amount=Decimal(900))
    with pytest.raises(CashFlowError, match="原凭证不符"):
        cash_items(postings, PERIOD, Decimal(900))
