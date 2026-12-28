"""The single and batch paths share validation, permissions and draft persistence."""

import asyncio
from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.ai.document_recognizer import RecognitionResult
from app.api.v1 import original_documents
from app.models.account import Account
from app.models.auxiliary import Department
from app.models.original_document import OriginalDocument
from app.models.voucher import Voucher
from app.schemas.original_document import CreateVoucherDraftRequest
from app.services.document_drafts import create_document_draft, validate_document_draft


@pytest.fixture
async def source(async_session, test_user):
    document = OriginalDocument(
        file_name="expense.pdf", storage_key="invoice.pdf", content_type="application/pdf",
        uploader_id=test_user.id, status="recognized", issue_date=date(2026, 6, 20),
        summary="费用", total_amount=20, recognized_fields={"suggested_entries": [
            {"account_code": "6602", "debit_amount": "20"},
            {"account_code": "1001", "credit_amount": "20"},
        ]},
    )
    async_session.add(document)
    await async_session.commit()
    return document


async def test_preview_then_create_with_auxiliaries_and_quantity(
    async_session, source, test_user, test_period, test_accounts,
):
    _, expense, _ = test_accounts
    expense.aux_types = ["部门"]
    expense.is_quantity = True
    dept = Department(code="D", name="研发部")
    async_session.add(dept)
    await async_session.commit()
    body = CreateVoucherDraftRequest(
        period_id=test_period.id, voucher_date=source.issue_date, issue_date=source.issue_date,
    )
    args = (async_session, source.id, test_user.id, body)
    debit, credit = source.recognized_fields["suggested_entries"]
    proposed = [
        {**debit, "auxiliaries": [{"aux_type": "部门", "department_id": str(dept.id)}],
         "quantity": "2", "price": "10"}, credit,
    ]
    version = source.updated_at
    plan = await validate_document_draft(*args, entries=proposed, expected_updated_at=version)
    assert await async_session.scalar(select(Voucher.id)) is None
    assert plan.document.voucher_id is None
    approved = [entry.model_dump(mode="json") for entry in plan.entries]
    voucher = await create_document_draft(*args, entries=approved, expected_updated_at=version)
    await async_session.commit()
    assert voucher.id == source.voucher_id and voucher.creator_id == test_user.id
    assert (voucher.source, voucher.status, voucher.attachments) == ("document", "draft", 1)
    assert voucher.voucher_no.endswith("-001")
    line = voucher.entries[0]
    assert line.account_id == expense.id
    assert line.quantity == 2 and line.price == 10
    assert line.auxiliaries[0].department_id == dept.id


@pytest.mark.parametrize("invalid", ["parent", "missing_aux", "disabled_aux", "quantity", "bad_json"])
async def test_single_document_rejects_invalid_entries_without_creating_a_voucher(
    async_session, source, test_period, test_accounts, client, auth_headers, invalid,
):
    _, expense, _ = test_accounts
    if invalid == "parent":
        async_session.add(Account(
            code="660201", name="明细", parent_id=expense.id, level=3, type="expense", dc_type="D",
        ))
    elif invalid == "quantity":
        expense.is_quantity = True
    elif invalid == "bad_json":
        source.recognized_fields = {"suggested_entries": ["6602", "1001"]}
    else:
        expense.aux_types = ["部门"]
        if invalid == "disabled_aux":
            dept = Department(id=uuid4(), code="D", name="研发部", is_enabled=False)
            async_session.add(dept)
            debit, credit = source.recognized_fields["suggested_entries"]
            source.recognized_fields = {"suggested_entries": [
                {**debit, "auxiliaries": [{"aux_type": "部门", "department_id": str(dept.id)}]},
                credit,
            ]}
    await async_session.commit()
    url = f"/api/v1/original-documents/{source.id}/create-voucher-draft"
    response = await client.post(url, headers=auth_headers)
    assert response.status_code == 409, response.text
    await async_session.refresh(source)
    assert source.voucher_id is None and await async_session.scalar(select(Voucher.id)) is None


async def test_explicit_entries_require_unchanged_source_total_and_live_permission(
    async_session, source, test_period, test_user, test_accounts, test_role,
):
    args = (async_session, source.id, test_user.id, None)
    entries = source.recognized_fields["suggested_entries"]
    with pytest.raises(HTTPException) as stale:
        await create_document_draft(*args, entries=entries, expected_updated_at=source.updated_at - timedelta(seconds=1))
    assert stale.value.status_code == 409 and "变更" in stale.value.detail
    different = [{**entries[0], "debit_amount": "2"}, {**entries[1], "credit_amount": "2"}]
    with pytest.raises(HTTPException) as mismatch:
        await create_document_draft(*args, entries=different)
    assert mismatch.value.status_code == 409 and "价税合计" in mismatch.value.detail
    test_role.permissions = {"voucher:create": False}
    await async_session.commit()
    with pytest.raises(HTTPException) as revoked:
        await create_document_draft(*args, entries=entries)
    assert revoked.value.status_code == 403
    assert await async_session.scalar(select(Voucher.id)) is None


async def test_delayed_recognition_does_not_overwrite_manual_changes(
    client, auth_headers, source, monkeypatch,
):
    started, resume = asyncio.Event(), asyncio.Event()

    async def delayed_ocr(*args, **kwargs):
        started.set()
        await resume.wait()
        return RecognitionResult(summary="旧识别结果")

    monkeypatch.setattr(original_documents, "recognize_document", delayed_ocr)
    url = f"/api/v1/original-documents/{source.id}"
    async with asyncio.timeout(10):
        pending = asyncio.create_task(client.post(f"{url}/recognize", headers=auth_headers))
        await started.wait()
        try:
            saved = await client.put(url, headers=auth_headers, json={"summary": "人工校对"})
            assert saved.status_code == 200, saved.text
        finally:
            resume.set()
        result = await pending
    assert result.status_code == 409, result.text
    assert (await client.get(url, headers=auth_headers)).json()["summary"] == "人工校对"
