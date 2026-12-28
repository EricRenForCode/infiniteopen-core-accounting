"""Exercise the API and durable handlers with synthetic responses, no OCR credentials."""

from collections import Counter
from uuid import UUID

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.invoice_ocr import parse_invoice
from app.models.invoice_batch import BatchJob, InvoiceBatch, InvoiceBatchItem
from app.models.original_document import OriginalDocument
from app.models.system_param import SystemParam
from app.models.voucher import Voucher, VoucherTemplate
from app.services import invoice_analysis
from app.services.invoice_jobs import run_job
from app.services.invoice_review import verify_item

URL = "/api/v1/invoice-batches"


def sample(index, **overrides):
    data = {
        "invoiceNumber": f"{index:020d}", "invoiceDate": "2026-06-01",
        "invoiceAmountPreTax": str(100 + index), "invoiceTax": "2", "totalAmount": str(102 + index),
        "buyerName": "模拟买家", "buyerTaxNumber": "B" * 18, "sellerTaxNumber": "A" * 18,
        "sellerName": "模拟卖家", "itemName": "纸张", **overrides,
    }
    return parse_invoice({"count": 1, "subMsgs": [{
        "type": "增值税普通发票", "op": "invoice",
        "result": {"data": {k: {"value": v, "valueProb": 0.99} for k, v in data.items()}},
    }]})


@pytest_asyncio.fixture
async def company(monkeypatch, tmp_path, client, auth_headers, async_session, test_accounts):
    monkeypatch.setenv("INVOICE_BATCH_ENABLED", "true")
    monkeypatch.setenv("INVOICE_BATCH_LLM_ENABLED", "false")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    for key, value in (("company_name", "模拟买家"), ("company_tax_id", "B" * 18)):
        row = await async_session.scalar(select(SystemParam).where(SystemParam.key == key))
        if row:
            row.value = value
        else:
            async_session.add(SystemParam(key=key, value=value))
    cash, expense, payable = test_accounts
    template = VoucherTemplate(name="办公耗材到货未付", entries=[
        {"dc_side": "debit", "account_id": str(expense.id)},
        {"dc_side": "credit", "account_id": str(payable.id)},
    ])
    async_session.add(template)
    await async_session.commit()
    rule = await client.post(URL + "/rules", headers=auth_headers, json={
        "seller_tax_id": "A" * 18, "keyword": "纸张", "template_id": str(template.id),
    })
    assert rule.status_code == 201, rule.text
    return rule.json()


async def analyze(client, headers, period, engine, monkeypatch, recognize, count=1):
    files = [{"client_file_id": str(i), "file_name": f"{i}.jpg"} for i in range(count)]
    created = await client.post(URL, headers=headers, json={"period_id": str(period.id), "files": files})
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]
    path = f"{URL}/{batch_id}"
    for i, slot in enumerate(files):
        result = await client.put(f"{path}/files/{i}", headers=headers,
                                  files={"file": (slot["file_name"], b"\xff\xd8\xff" + bytes([i]), "image/jpeg")})
        assert result.status_code == 200, result.text
    assert (await client.post(path + "/finalize", headers=headers)).status_code == 200
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        jobs = list(await db.scalars(select(BatchJob.id).where(BatchJob.batch_id == UUID(batch_id))))
    assert len(jobs) == count
    monkeypatch.setattr(invoice_analysis, "recognize_invoice", recognize)
    for job in jobs:
        await run_job(factory, job)
    data = (await client.get(path, headers=headers)).json()
    assert data["status"] == "review", [(item["status"], item["error"]) for item in data["items"]]
    return path, data["items"]


async def test_50_analyzed_and_46_ready_only_after_group_correction(
    company, async_session, client, auth_headers, test_user, test_period, engine, monkeypatch, draft_voucher,
):
    for index in (46, 47, 48):
        async_session.add(OriginalDocument(
            file_name=f"stored-{index}.jpg", storage_key=f"legacy-{index}.jpg",
            file_size=300, content_type="image/jpeg", invoice_no=f"{index:020d}",
            uploader_id=test_user.id, voucher_id=draft_voucher.id,
        ))
    await async_session.commit()

    async def recognize(file_path):
        index = file_path.read_bytes()[-1]
        if index == 49:
            return sample(index, totalAmount=None)
        return sample(index, itemName="包装" if 42 <= index < 46 else "纸张")

    path, items = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize, 50)
    assert Counter(item["status"] for item in items) == {"ready": 42, "review": 8}
    corrections = [i for i in items if any(e["code"] == "RULE_MISSING" for e in i["issues"])]
    duplicates = [i for i in items if any(e["code"] == "DUPLICATE" for e in i["issues"])]
    assert len(corrections) == 4 and len(duplicates) == 3
    dup = duplicates[0]
    assert dup["issues"][0]["matches"][0]["voucher_id"] == str(draft_voucher.id)
    rejected = await client.patch(f"{path}/items/{dup['id']}", headers=auth_headers, json={
        "version": dup["version"], "action": "edit", "confirm_duplicate": True, "reason": "拆分",
    })
    assert rejected.status_code == 409
    body = {"items": [{"id": i["id"], "version": i["version"]} for i in corrections],
            "debit_code": "6602", "credit_code": "2202"}
    applied = await client.post(path + "/apply", headers=auth_headers, json=body)
    assert applied.status_code == 200, applied.text
    updated = applied.json()["items"]
    assert Counter(i["status"] for i in updated) == {"ready": 46, "review": 4}
    assert (await client.post(path + "/apply", headers=auth_headers, json=body)).status_code == 409
    for item in updated:
        if item["status"] == "ready":
            assert item["entries"][1]["account_code"] == "2202"
            assert item["entries"][0]["debit_amount"] == item["fields"]["total_amount"]
    assert await async_session.scalar(select(func.count(Voucher.id))) == 1  # only the seeded draft


async def test_same_batch_duplicate_group_and_owner_scope(
    company, client, auth_headers, auth_headers_user2, test_period, engine, monkeypatch,
):
    async def recognize(file_path):
        return sample(1)

    path, items = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize, 2)
    assert all(i["issues"][0]["code"] == "DUPLICATE" and i["issues"][0]["blocked"] for i in items)
    endpoint = f"{path}/items/{items[0]['id']}"
    request = {"action": "exclude", "version": items[0]["version"], "reason": "保留另一张"}
    assert (await client.patch(endpoint, headers=auth_headers_user2, json=request)).status_code == 404
    result = await client.patch(endpoint, headers=auth_headers, json=request)
    assert [item["status"] for item in result.json()["items"]] == ["excluded", "ready"]
    restored = await client.patch(endpoint, headers=auth_headers, json={
        "action": "restore", "version": result.json()["items"][0]["version"],
    })
    assert all(i["status"] == "review" for i in restored.json()["items"])


async def test_weak_duplicate_requires_specific_reason_and_rechecks_new_matches(
    company, client, auth_headers, test_user, test_period, engine, monkeypatch, async_session,
):
    async def recognize(file_path):
        return sample(3, invoiceNumber=f"{file_path.read_bytes()[-1]:020d}")

    path, items = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize, 2)
    first, second = items
    assert not first["issues"][0]["blocked"]
    correction = {"action": "edit", "version": first["version"], "confirm_duplicate": True}
    endpoint = f"{path}/items/{first['id']}"
    assert (await client.patch(endpoint, headers=auth_headers, json=correction)).status_code == 422
    correction["reason"] = "已核对两张不同订单"
    result = await client.patch(endpoint, headers=auth_headers, json=correction)
    assert [i["status"] for i in result.json()["items"]] == ["ready", "review"]
    async_session.add(OriginalDocument(
        file_name="other.jpg", storage_key="old.jpg", file_size=300, content_type="image/jpeg",
        invoice_no=first["fields"]["invoice_no"], uploader_id=test_user.id,
    ))
    await async_session.commit()
    batch = await async_session.get(InvoiceBatch, UUID(first["batch_id"]))
    item = await async_session.get(InvoiceBatchItem, UUID(first["id"]))
    with pytest.raises(HTTPException, match="疑似重复"):
        await verify_item(async_session, batch, item)


async def test_stale_ocr_cannot_overwrite_human_edit(
    company, client, auth_headers, test_period, engine, monkeypatch, async_session,
):
    async def recognize(file_path):
        doc = await async_session.scalar(select(OriginalDocument))
        doc.summary = "人工修订"
        await async_session.commit()
        return sample(4)

    _, [item] = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize)
    assert item["issues"][0]["code"] == "DOCUMENT_CHANGED"
    doc = await async_session.get(OriginalDocument, UUID(item["document_id"]))
    assert doc.summary == "人工修订" and not doc.invoice_no


async def test_field_corrections_and_rule_revision_invalidate_preview(
    company, client, auth_headers, test_period, engine, monkeypatch, async_session,
):
    async def recognize(file_path):
        return sample(1, buyerName="其他主体", totalAmount="103.01")

    path, [item] = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize)
    assert {i["code"] for i in item["issues"]} >= {"BUYER_MISMATCH", "AMOUNT_MISMATCH"}
    result = await client.patch(f"{path}/items/{item['id']}", headers=auth_headers, json={
        "version": item["version"], "action": "edit", "fields": {"total_amount": "103", "buyer_name": "模拟买家"},
    })
    assert result.json()["items"][0]["status"] == "ready"
    assert (await client.delete(f"{URL}/rules/{company['id']}", headers=auth_headers)).status_code == 200
    batch = await async_session.get(InvoiceBatch, UUID(item["batch_id"]))
    subject = await async_session.get(InvoiceBatchItem, UUID(item["id"]))
    with pytest.raises(HTTPException, match="缺少适用"):
        await verify_item(async_session, batch, subject)


async def test_unconfigured_service_is_retryable_and_allows_reviewed_manual_entry(
    company, client, auth_headers, test_period, engine, monkeypatch,
):
    monkeypatch.setenv("ALIYUN_OCR_ACCESS_KEY_ID", "")
    monkeypatch.setenv("ALIYUN_OCR_ACCESS_KEY_SECRET", "")
    path, [item] = await analyze(
        client, auth_headers, test_period, engine, monkeypatch, invoice_analysis.recognize_invoice,
    )
    assert item["status"] == "failed" and not item["entries"]
    assert item["issues"][0]["code"] == "OCR_UNAVAILABLE"
    result = await client.patch(f"{path}/items/{item['id']}", headers=auth_headers, json={
        "version": item["version"], "action": "edit", "fields": sample(2)["fields"],
    })
    manual = result.json()["items"][0]
    assert manual["status"] == "ready"
    assert manual["evidence"]["ocr_issues"][0]["code"] == "OCR_UNAVAILABLE"
    assert (await client.post(path + "/retry", headers=auth_headers,
                              json={"item_ids": [item["id"]]})).status_code == 409


async def test_draft_totals_and_cross_period_require_explicit_review(
    company, client, auth_headers, test_period, engine, monkeypatch,
):
    async def recognize(file_path):
        return sample(1, invoiceDate="2026-05-31")

    path, [item] = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize)
    assert item["status"] == "review"
    endpoint = f"{path}/items/{item['id']}"
    corrected = await client.patch(endpoint, headers=auth_headers, json={
        "version": item["version"], "action": "edit", "fields": {"voucher_date": "2026-06-01"},
    })
    item = corrected.json()["items"][0]
    assert item["status"] == "review"
    response = await client.patch(endpoint, headers=auth_headers, json={
        "version": item["version"], "action": "edit", "fields": {"confirm_date_change": True},
    })
    item = response.json()["items"][0]
    assert item["status"] == "ready"
    entries = item["entries"]
    entries[0]["debit_amount"] = entries[1]["credit_amount"] = "101.00"
    changed = await client.patch(endpoint, headers=auth_headers, json={
        "version": item["version"], "action": "edit", "entries": entries,
    })
    assert changed.json()["items"][0]["status"] == "review"
    assert "价税合计不一致" in changed.json()["items"][0]["issues"][0]["message"]


@pytest.mark.parametrize("manual", [True, False])
async def test_source_edits_require_separate_review_of_existing_manual_posting_choices(
    company, client, auth_headers, test_period, engine, monkeypatch, manual,
):
    async def recognize(file_path):
        return sample(0, invoiceTax="13", totalAmount="113")

    path, [item] = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize)
    endpoint = f"{path}/items/{item['id']}"

    async def edit(current, **kwargs):
        response = await client.patch(endpoint, headers=auth_headers, json={
            "action": "edit", "version": current["version"], **kwargs,
        })
        assert response.status_code == 200, response.text
        return response.json()["items"][0]

    if manual:
        expense, credit = item["entries"]
        previous = {"entries": [
            dict(expense, debit_amount="100.00"),
            dict(expense, debit_amount="13.00", summary="税额"),
            credit,
        ]}
        # Same gross amount, but a different tax allocation.
        change = {"amount": "110", "tax_amount": "3"}
    else:
        previous = {"fields": {"debit_code": "6602", "credit_code": "2202"}}
        change = {"summary": "另一种用途"}
    item = await edit(item, **previous)
    assert item["status"] == "ready"
    submitted = {**previous, "fields": {**previous.get("fields", {}), **change}}
    item = await edit(item, **submitted)
    assert item["status"] == "review"
    assert any(issue["code"] == "ENTRIES_STALE" for issue in item["issues"])
    item = await edit(item, **submitted)
    assert item["status"] == "review"  # merely echoing the form cannot confirm
    if manual:
        submitted["entries"][0]["debit_amount"] = "110.00"
        submitted["entries"][1]["debit_amount"] = "3.00"
    item = await edit(item, **submitted, confirm_entries=True)
    assert item["status"] == "ready"
    if manual:
        assert item["entries"][1]["debit_amount"] == "3.00"


@pytest.mark.parametrize("manual", [True, False])
async def test_empty_ocr_can_be_retried_or_fully_reviewed(
    company, client, auth_headers, test_period, engine, monkeypatch, manual,
):
    from app.ai.invoice_ocr import parse_invoice

    async def recognize(file_path):
        return parse_invoice({"count": 1, "subMsgs": [{
            "type": "增值税普通发票", "op": "invoice", "result": {"data": {}},
        }]})

    path, [item] = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize)
    assert item["status"] == "failed" and item["issues"][0]["code"] == "OCR_EMPTY"
    if manual:
        result = await client.patch(f"{path}/items/{item['id']}", headers=auth_headers, json={
            "version": item["version"], "action": "edit", "fields": sample(1)["fields"],
        })
        row = result.json()["items"][0]
        assert row["status"] == "ready" and row["evidence"]["ocr_issues"][0]["code"] == "OCR_EMPTY"
    else:
        retried = await client.post(path + "/retry", headers=auth_headers, json={"item_ids": [item["id"]]})
        assert retried.status_code == 200 and retried.json()["items"][0]["status"] == "uploaded"


@pytest.mark.parametrize("replace", ["same-size", "symlink"])
async def test_untrusted_file_never_reaches_ocr_or_manual_approval(
    company, client, auth_headers, test_period, engine, monkeypatch, tmp_path, replace,
):
    verify = invoice_analysis._verified_source

    def tamper(key, size):
        path = tmp_path / "original_documents" / key
        if replace == "symlink":
            target = path.rename(tmp_path / "other.jpg")
            path.symlink_to(target)
        else:
            data = path.read_bytes()
            path.write_bytes(data[:-1] + b"!")
        return verify(key, size)

    async def recognize(file_path):
        pytest.fail("OCR must never receive a modified or linked file")

    monkeypatch.setattr(invoice_analysis, "_verified_source", tamper)
    path, [item] = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize)
    assert item["status"] == "failed" and item["issues"][0]["code"] == "FILE_INTEGRITY"
    response = await client.patch(f"{path}/items/{item['id']}", headers=auth_headers, json={
        "version": item["version"], "action": "edit", "fields": sample(1)["fields"],
    })
    assert response.status_code == 409
