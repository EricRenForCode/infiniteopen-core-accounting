"""A second upload must not silently create, submit or link a second voucher."""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models.audit import AuditLog
from app.models.original_document import OriginalDocument
from app.models.period import Period
from app.models.voucher import Voucher
from app.services import document_duplicates

DOCS = "/api/v1/original-documents"
VOUCHERS = "/api/v1/vouchers"
DAY = "2026-06-15"


@pytest.fixture
async def upload(client, auth_headers, tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))

    async def create(content=b"invoice", number=None, day=DAY, name="expense.pdf"):
        response = await client.post(
            DOCS + "/upload", headers=auth_headers,
            files={"file": (name, b"%PDF-1.4 " + content, "application/pdf")},
        )
        assert response.status_code == 201, response.text
        url = f"{DOCS}/{response.json()['id']}"
        result = await client.put(url, headers=auth_headers, json={
            "issue_date": day, "invoice_no": number, "total_amount": 200, "summary": "费用",
            "recognized_fields": {"suggested_entries": [
                {"account_code": "6602", "debit_amount": 200},
                {"account_code": "1001", "credit_amount": 200},
            ]},
        })
        assert result.status_code == 200, result.text
        return url

    return create


def draft(period, **extra):
    return {"period_id": str(period.id), "voucher_date": DAY, "issue_date": DAY, **extra}


async def test_repeat_upload_confirmation_and_stale_review(
    client, auth_headers, async_session, test_period, test_accounts, upload, test_user,
):
    first = await upload()
    second = await upload(name="renamed.pdf")
    third = await upload(number="another")
    create = "/create-voucher-draft"
    saved = await client.post(first + create, headers=auth_headers)
    assert saved.status_code == 201, saved.text
    known = saved.json()
    approved = {"confirmed_duplicate_voucher_ids": [known["voucher_id"]]}
    repeat = await client.post(second + create, headers=auth_headers)
    assert repeat.status_code == 409
    info = repeat.json()["error"]
    assert info["code"] == "DOCUMENT_DUPLICATE" and known["voucher_no"] in info["message"]
    assert info["detail"]["matches"][0]["reason"] == "文件内容相同"
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 1
    assert (await client.get(second, headers=auth_headers)).json()["voucher_id"] is None
    # Confirmation cannot override single-document protection or the date check.
    for url, body in [
        (first, draft(test_period, **approved)),
        (second, draft(test_period, voucher_date="2026-06-16", **approved)),
        (second, draft(test_period, confirmed_duplicate_voucher_ids=[str(uuid4())])),
    ]:
        denied = await client.post(url + create, headers=auth_headers, json=body)
        assert denied.status_code == 409
    allowed = await client.post(second + create, headers=auth_headers, json=draft(test_period, **approved))
    assert allowed.status_code == 201 and allowed.json()["voucher_id"] != known["voucher_id"]
    audit = await async_session.scalar(select(AuditLog).where(AuditLog.action == "CONFIRM_DOCUMENT_SPLIT"))
    assert audit.user_id == test_user.id and audit.new_values["voucher_id"] == allowed.json()["voucher_id"]
    stale = await client.post(third + create, headers=auth_headers, json=draft(test_period, **approved))
    assert stale.status_code == 409 and len(stale.json()["error"]["detail"]["matches"]) == 2


async def test_matching_invoice_rejects_form_and_link_but_ignores_deleted_voucher(
    client, auth_headers, async_session, test_period, test_accounts, draft_voucher, upload,
):
    cash, expense, _ = test_accounts
    first = await upload(number="Inv-001")
    other = await upload(b"new scan", " ＩＮＶ－０ ０１ ")
    created = await client.post(first + "/create-voucher-draft", headers=auth_headers)
    assert created.status_code == 201, created.text
    form = {
        "period_id": str(test_period.id), "date": DAY, "issue_date": DAY,
        "original_document_id": other.rsplit("/", 1)[1], "submit_for_review": True,
        "entries": [
            {"row_number": 1, "account_id": str(expense.id), "summary": "费用", "debit_amount": 200},
            {"row_number": 2, "account_id": str(cash.id), "summary": "现金", "credit_amount": 200},
        ],
    }
    attempt = await client.post(VOUCHERS, headers=auth_headers, json=form)
    assert attempt.status_code == 409, attempt.text
    assert attempt.json()["error"]["detail"]["matches"][0]["reason"] == "发票号相同"
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 2
    link = {"voucher_id": str(draft_voucher.id)}
    result = await client.post(other + "/link-voucher", headers=auth_headers, json=link)
    assert result.status_code == 409 and result.json()["error"]["code"] == "DOCUMENT_DUPLICATE"
    assert (await client.get(other, headers=auth_headers)).json()["voucher_id"] is None
    deleted = await client.delete(VOUCHERS + "/" + created.json()["voucher_id"], headers=auth_headers)
    assert deleted.status_code == 200, deleted.text
    linked = await client.post(other + "/link-voucher", headers=auth_headers, json=link)
    assert linked.status_code == 200 and linked.json()["voucher_id"] == link["voucher_id"]


@pytest.mark.parametrize("by_invoice", [False, True])
async def test_cross_period_creations_serialize_on_shared_identity(
    engine, async_session, client, auth_headers, test_period, test_accounts, upload, monkeypatch, by_invoice,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL transaction locks")
    async_session.add(Period(year=2026, month=7, status="open"))
    await async_session.commit()
    june = await upload(b"file", "INV-7")
    july = await upload(b"scan" if by_invoice else b"file", "inv-7" if by_invoice else None, "2026-07-01")
    barrier = asyncio.Barrier(2)
    real_lock = document_duplicates._lock_identities

    async def concurrent_lock(*args):
        await barrier.wait()
        await real_lock(*args)

    monkeypatch.setattr(document_duplicates, "_lock_identities", concurrent_lock)
    async with asyncio.timeout(10):
        results = await asyncio.gather(*[
            client.post(url + "/create-voucher-draft", headers=auth_headers) for url in (june, july)
        ])
    assert sorted(r.status_code for r in results) == [201, 409], [r.text for r in results]
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 1
    assert await async_session.scalar(select(func.count(OriginalDocument.voucher_id))) == 1
