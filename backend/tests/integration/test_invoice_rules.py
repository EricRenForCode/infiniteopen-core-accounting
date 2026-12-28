from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.original_document import OriginalDocument
from app.models.system_param import SystemParam
from app.models.voucher import VoucherTemplate
from app.services.document_duplicates import storage_name
from app.services.invoice_rules import propose, recommend, sources_for

RULES = "/api/v1/invoice-batches/rules"
FIELDS = {
    "seller_tax_id": "A" * 18, "buyer_name": "样例买方", "buyer_tax_id": "B" * 18,
    "amount": "100.00", "tax_amount": "13.00", "total_amount": "113.00", "summary": "耗材纸张",
}


def test_amounts_must_cover_gross_once_on_each_side():
    template = SimpleNamespace(entries=[{"account_id": "example", "dc_side": side}
                                       for side in ["debit", "credit", "debit"]])
    sources = ["tax_amount", "total_amount", "amount"]
    assert sources_for(template, sources) == sources
    for invalid in (None, ["total_amount"], ["amount", "total_amount", "amount"]):
        with pytest.raises(ValueError):
            sources_for(template, invalid)


async def test_rule_lifecycle_and_no_silent_template_changes(
    client, async_session, test_accounts, auth_headers, monkeypatch,
):
    monkeypatch.setenv("INVOICE_BATCH_ENABLED", "true")
    db = async_session
    cash, expense, _ = test_accounts
    template = VoucherTemplate(name="办公耗材（合计）", entries=[
        {"dc_side": "debit", "account_id": str(expense.id)},
        {"dc_side": "credit", "account_id": str(cash.id)},
    ])
    db.add(template)
    assert "COMPANY_MISSING" in {i["code"] for i in (await propose(db, FIELDS, {}))["issues"]}
    for key, val in [("company_name", "样例买方"), ("company_tax_id", "B" * 18)]:
        param = await db.scalar(select(SystemParam).where(SystemParam.key == key))
        if param:
            param.value = val
        else:
            db.add(SystemParam(key=key, value=val))
    await db.commit()
    body = {"template_id": str(template.id), "keyword": "纸张", "seller_tax_id": "A" * 18}
    response = await client.post(RULES, headers=auth_headers, json=body)
    assert response.status_code == 201, response.text
    rule = response.json()
    assert (await client.get(RULES, headers=auth_headers)).json() == [rule]
    result = await propose(db, FIELDS, {})
    assert not result["issues"] and result["rule_id"] == rule["id"]
    assert result["entries"][0]["debit_amount"] == result["entries"][1]["credit_amount"] == "113.00"
    for fields, context, issue in [
        (dict(FIELDS, buyer_tax_id="Z" * 18), {}, "BUYER_MISMATCH"),
        (dict(FIELDS, summary="餐饮"), {}, "RULE_MISSING"),
        (FIELDS, {"credit_code": "2202"}, "ACCOUNT_CONFLICT"),
    ]:
        assert (await propose(db, fields, context))["issues"][0]["code"] == issue
    template.entries = [dict(template.entries[0], summary="变更"), template.entries[1]]
    await db.commit()
    assert (await propose(db, FIELDS, {}))["issues"][0]["code"] == "TEMPLATE_CHANGED"
    await db.commit()
    assert (await client.delete(f"{RULES}/{rule['id']}", headers=auth_headers)).json()["enabled"] is False
    assert (await propose(db, FIELDS, {}))["issues"][0]["code"] == "RULE_MISSING"


async def test_hint_is_advisory_and_identity_is_refreshed(async_session, posted_voucher, test_user):
    doc = OriginalDocument(
        file_name="receipt.jpg", content_type="image/jpeg", storage_key=storage_name(b"a", ".jpg"), uploader_id=test_user.id,
        file_size=1, invoice_no=" Ａ 123 ", counterparty_name="供应商甲", voucher_id=posted_voucher.id,
    )
    async_session.add(doc)
    await async_session.flush()
    assert doc.invoice_key == "a123" and len(doc.content_key) == 64
    doc.invoice_no = "B 456"
    await async_session.flush()
    assert doc.invoice_key == "b456"
    result = await recommend(async_session, {"counterparty_name": doc.counterparty_name})
    assert result["voucher_id"] == str(posted_voucher.id) and "entries" not in result
    posted_voucher.status = "reversed"
    await async_session.flush()
    assert await recommend(async_session, {"counterparty_name": doc.counterparty_name}) == {}


async def test_llm_opt_in_and_candidates_only(async_session, test_accounts, monkeypatch):
    called = []
    async def fake(prompt, **kwargs):
        called.append(prompt)
        return '{"code":"1001"}' if len(called) == 1 else '{"code":"6602"}'
    monkeypatch.setattr("app.ai.llm_client.invoke_structured", fake)
    monkeypatch.setenv("INVOICE_BATCH_LLM_ENABLED", "false")
    assert not await recommend(async_session, FIELDS) and not called
    monkeypatch.setenv("INVOICE_BATCH_LLM_ENABLED", "true")
    assert not await recommend(async_session, FIELDS)
    assert (await recommend(async_session, FIELDS))["debit_code"] == "6602"
    assert FIELDS["buyer_tax_id"] not in called[0] and FIELDS["buyer_name"] not in called[0]


async def test_selected_template_resolves_gross_and_tax_sources(
    client, async_session, test_accounts, auth_headers, monkeypatch,
):
    monkeypatch.setenv("INVOICE_BATCH_ENABLED", "true")
    cash, expense, liability = test_accounts
    template = VoucherTemplate(name="三行示例", entries=[
        {"dc_side": "debit", "account_id": str(expense.id)},
        {"dc_side": "debit", "account_id": str(liability.id)},
        {"dc_side": "credit", "account_id": str(cash.id)},
    ])
    async_session.add(template)
    await async_session.commit()
    req = {"template_id": str(template.id), "keyword": "纸张", "seller_tax_id": FIELDS["seller_tax_id"],
           "amount_sources": ["amount", "tax_amount", "total_amount"]}
    assert (await client.post(RULES, json=req, headers=auth_headers)).status_code == 201
    proposal = await propose(async_session, FIELDS, {"template_id": str(template.id)})
    assert [row["debit_amount"] for row in proposal["entries"]] == ["100.00", "13.00", "0.00"]
