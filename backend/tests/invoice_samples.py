"""Shared deterministic batch fixtures. No external service calls."""

from uuid import UUID

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.invoice_ocr import parse_invoice
from app.models.invoice_batch import BatchJob
from app.models.system_param import SystemParam
from app.models.voucher import VoucherTemplate
from app.services import invoice_analysis
from app.services.invoice_jobs import run_job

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
