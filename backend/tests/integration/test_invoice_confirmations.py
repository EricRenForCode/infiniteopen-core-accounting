"""Exercise real approvals, job execution, replay and partial results."""

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.audit import AuditLog
from app.models.invoice_batch import BatchJob, InvoiceBatchItem
from app.models.invoice_confirmation import InvoiceConfirmation, InvoiceReceipt
from app.models.original_document import OriginalDocument
from app.models.voucher import Voucher
from app.services import invoice_confirmations as approvals
from app.services.invoice_jobs import run_job
from tests.invoice_samples import analyze, company, sample


@pytest_asyncio.fixture
async def ready(company, client, auth_headers, test_period, engine, monkeypatch):
    monkeypatch.setenv("INVOICE_BATCH_WRITE_ENABLED", "true")

    async def recognize(file_path):
        return sample(file_path.read_bytes()[-1])

    path, items = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize, 2)
    assert all(i["status"] == "ready" for i in items)
    return path, [i["id"] for i in items]


async def preview(client, headers, path, ids):
    response = await client.post(path + "/preview", headers=headers, json={"item_ids": ids})
    assert response.status_code == 200, response.text
    result = response.json()
    assert {i["item_id"] for i in result["items"]} == set(ids)
    return {"confirmation_id": result["id"], "idempotency_key": str(uuid4())}


async def approve(client, headers, path, ids):
    body = await preview(client, headers, path, ids)
    response = await client.post(path + "/confirm", json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "generating"
    return body


async def jobs(factory):
    async with factory() as db:
        return list(await db.scalars(select(BatchJob).where(
            BatchJob.kind == "generate", BatchJob.status == "pending",
        ).order_by(BatchJob.created_at)))


async def test_replay_after_commit_or_draft_deletion_is_read_only(
    ready, client, auth_headers, async_session, engine, test_user,
):
    path, ids = ready
    factory = async_sessionmaker(engine, expire_on_commit=False)
    body = await approve(client, auth_headers, path, ids)
    assert await async_session.scalar(select(Voucher.id)) is None
    work = await jobs(factory)
    assert len(work) == 2
    for job in work:
        await run_job(factory, job.id)
    vouchers = list(await async_session.scalars(select(Voucher)))
    assert len(vouchers) == 2
    assert all(v.status == "draft" and v.creator_id == test_user.id and v.source == "document" for v in vouchers)
    assert await async_session.scalar(select(func.count(OriginalDocument.voucher_id))) == 2
    actions = list(await async_session.scalars(select(AuditLog).where(
        AuditLog.action == "INVOICE_DRAFT_CREATED",
    )))
    assert len(actions) == 2 and all(a.user_id == test_user.id for a in actions)
    state = (await client.get(path, headers=auth_headers)).json()
    assert state["status"] == "completed"
    assert all(i["status"] == "generated" for i in state["items"])
    await async_session.commit()

    deleted = await client.delete(f"/api/v1/vouchers/{vouchers[0].id}", headers=auth_headers)
    assert deleted.status_code == 200, deleted.text
    for job in work:
        for handler in (approvals.generate_handler, approvals.generate_failed):
            await handler(factory, job.batch_id, job.item_id, job.payload)
    replay = await client.post(path + "/confirm", json=body, headers=auth_headers)
    assert replay.status_code == 200 and replay.json()["status"] == "completed"
    assert [r["voucher_id"] for r in replay.json()["items"] if r["deleted"]] == [str(vouchers[0].id)]
    assert await async_session.scalar(select(func.count(Voucher.id))) == 2
    assert not await jobs(factory)
    assert (await client.post(path + "/preview", json={"item_ids": ids}, headers=auth_headers)).status_code == 409


async def test_expired_disabled_changed_and_cross_user_commands_are_rejected(
    ready, client, auth_headers, auth_headers_user2, async_session, monkeypatch, engine,
):
    path, ids = ready
    for bad in [[ids[0]] * 2, [str(uuid4())]]:
        response = await client.post(path + "/preview", headers=auth_headers, json={"item_ids": bad})
        assert response.status_code == 409
    body = await preview(client, auth_headers, path, ids)
    url = path + "/confirm"
    assert (await client.post(url, headers=auth_headers_user2, json=body)).status_code == 404
    monkeypatch.setenv("INVOICE_BATCH_WRITE_ENABLED", "false")
    assert (await client.post(url, headers=auth_headers, json=body)).status_code == 403
    monkeypatch.setenv("INVOICE_BATCH_WRITE_ENABLED", "true")
    approval = await async_session.get(InvoiceConfirmation, UUID(body["confirmation_id"]))
    approval.expires_at = approvals.now() - timedelta(seconds=1)
    await async_session.commit()
    assert (await client.post(url, headers=auth_headers, json=body)).status_code == 409

    fresh = await preview(client, auth_headers, path, ids)
    item = await async_session.get(InvoiceBatchItem, UUID(ids[0]))
    result = await client.patch(f"{path}/items/{item.id}", headers=auth_headers, json={
        "action": "edit", "version": item.version, "fields": {"summary": "纸张采购"},
    })
    assert result.status_code == 200
    assert (await client.post(url, headers=auth_headers, json=fresh)).status_code == 409
    assert await async_session.scalar(select(Voucher.id)) is None
    assert not await jobs(async_sessionmaker(engine))


async def test_concurrent_confirm_and_workers_generate_once(
    ready, engine, client, auth_headers, async_session,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row locks required")
    path, ids = ready
    body = await preview(client, auth_headers, path, ids)
    async with asyncio.timeout(10):
        requests = await asyncio.gather(*(
            client.post(path + "/confirm", headers=auth_headers, json=body) for _ in range(3)
        ))
    assert [r.status_code for r in requests] == [200] * 3
    assert requests[0].json() == requests[1].json()
    factory = async_sessionmaker(engine)
    work = await jobs(factory)
    assert len(work) == 2
    async with asyncio.timeout(10):
        await asyncio.gather(*(run_job(factory, j.id) for j in work * 2))
    assert await async_session.scalar(select(func.count(Voucher.id))) == 2
    assert await async_session.scalar(select(func.count(InvoiceReceipt.id))) == 2


@pytest.mark.parametrize("change", ["file", "source", "duplicate", "exhausted"])
async def test_single_failure_allows_other_item_and_new_approval_only(
    ready, client, auth_headers, async_session, engine, test_user, tmp_path, change,
):
    path, ids = ready
    body = await approve(client, auth_headers, path, ids)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    first, second = await jobs(factory)
    item = await async_session.get(InvoiceBatchItem, first.item_id)
    doc = await async_session.get(OriginalDocument, item.document_id)
    if change == "file":
        (tmp_path / "original_documents" / doc.storage_key).write_bytes(b"oops")
    elif change == "source":
        doc.summary = "过期"
    elif change == "duplicate":
        async_session.add(OriginalDocument(
            file_name="different.jpg", storage_key="legacy.jpg", file_size=900, content_type="image/jpeg",
            invoice_no=doc.invoice_no, uploader_id=test_user.id,
        ))
    else:
        from app.services.invoice_jobs import MAX_ATTEMPTS

        job = await async_session.get(BatchJob, first.id)
        job.attempts = MAX_ATTEMPTS
    await async_session.commit()

    await run_job(factory, first.id)
    await run_job(factory, second.id)
    receipt = await client.get(f"{path}/confirmations/{body['confirmation_id']}", headers=auth_headers)
    assert receipt.status_code == 200 and receipt.json()["status"] == "partial", receipt.text
    assert [r["status"] for r in receipt.json()["items"]] == ["review", "generated"]
    assert await async_session.scalar(select(func.count(Voucher.id))) == 1
    await approvals.generate_handler(factory, first.batch_id, first.item_id, first.payload)
    assert await async_session.scalar(select(func.count(Voucher.id))) == 1
    state = (await client.get(path, headers=auth_headers)).json()
    assert state["status"] == "review"
    if change == "exhausted":
        failed = next(i for i in state["items"] if i["status"] == "review")
        result = await client.patch(f"{path}/items/{item.id}", headers=auth_headers, json={
            "version": failed["version"], "action": "edit",
        })
        assert result.status_code == 200, result.text
        await approve(client, auth_headers, path, [failed["id"]])
        [retry] = await jobs(factory)
        await run_job(factory, retry.id)
        assert await async_session.scalar(select(func.count(Voucher.id))) == 2


@pytest.mark.parametrize("change", ["expired", "closed", "revoked", "disabled", "cancelled"])
async def test_stop_remaining_items_on_permission_expiry_closure_or_cancel(
    ready, client, auth_headers, async_session, engine, test_period, test_role, monkeypatch, change,
):
    path, ids = ready
    body = await approve(client, auth_headers, path, ids)
    factory = async_sessionmaker(engine)
    first, second = await jobs(factory)
    expected = "review"
    if change == "closed":
        test_period.status = "closed"
    elif change == "revoked":
        test_role.permissions = {"voucher:create": False}
    elif change == "expired":
        approval = await async_session.get(InvoiceConfirmation, UUID(body["confirmation_id"]))
        approval.confirmed_at = approvals.now() - approvals.EXECUTION_TTL
    elif change == "disabled":
        monkeypatch.setenv("INVOICE_BATCH_WRITE_ENABLED", "false")
    else:
        expected = "cancelled"
        result = await client.post(path + "/cancel", headers=auth_headers)
        assert result.status_code == 200, result.text
    await async_session.commit()
    await run_job(factory, first.id)
    assert set(await async_session.scalars(select(InvoiceReceipt.status))) == {expected}
    await approvals.generate_handler(factory, second.batch_id, second.item_id, second.payload)
    assert await async_session.scalar(select(Voucher.id)) is None


@pytest.mark.parametrize("first_wave", [False, True])
async def test_50_invoices_yield_46_drafts_after_one_or_two_approvals(
    company, client, auth_headers, async_session, engine, test_period, test_user, monkeypatch, first_wave,
):
    """Synthetic OCR. The rest runs through the HTTP and job transaction boundaries."""
    from collections import Counter
    from decimal import Decimal
    from app.models.voucher import VoucherEntry

    monkeypatch.setenv("INVOICE_BATCH_WRITE_ENABLED", "true")
    for i in (46, 47, 48):
        async_session.add(OriginalDocument(
            file_name=f"prior-{i}.jpg", storage_key=f"historical-{i}.jpg", file_size=800,
            content_type="image/jpeg", invoice_no=f"{i:020d}", uploader_id=test_user.id,
        ))
    await async_session.commit()

    async def recognize(file_path):
        i = file_path.read_bytes()[-1]
        if i == 49:
            return sample(i, totalAmount=None)
        return sample(i, itemName="包装" if 42 <= i < 46 else "纸张")

    path, items = await analyze(client, auth_headers, test_period, engine, monkeypatch, recognize, 50)
    factory = async_sessionmaker(engine)
    assert Counter(i["status"] for i in items) == {"ready": 42, "review": 8}

    async def execute_ready(expected_count):
        current = (await client.get(path, headers=auth_headers)).json()
        ids = [i["id"] for i in current["items"] if i["status"] == "ready"]
        assert len(ids) == expected_count
        await approve(client, auth_headers, path, ids)
        pending = await jobs(factory)
        assert len(pending) == expected_count
        for job in pending:
            await run_job(factory, job.id)

    if first_wave:
        await execute_ready(42)
    corrections = [i for i in items if any(e["code"] == "RULE_MISSING" for e in i["issues"])]
    body = {"items": [{"id": i["id"], "version": i["version"]} for i in corrections],
            "debit_code": "6602", "credit_code": "2202"}
    applied = await client.post(path + "/apply", headers=auth_headers, json=body)
    assert applied.status_code == 200, applied.text
    for i in applied.json()["items"]:
        if i["status"] != "review":
            continue
        action = "exclude" if any(e["code"] == "DUPLICATE" for e in i["issues"]) else "defer"
        result = await client.patch(f"{path}/items/{i['id']}", headers=auth_headers, json={
            "version": i["version"], "action": action, "reason": "人工核对",
        })
        assert result.status_code == 200, result.text

    await execute_ready(4 if first_wave else 46)
    final = (await client.get(path, headers=auth_headers)).json()
    assert Counter(i["status"] for i in final["items"]) == {"generated": 46, "excluded": 3, "deferred": 1}
    assert len({i["voucher_id"] for i in final["items"] if i["voucher_id"]}) == 46
    assert await async_session.scalar(select(func.count(Voucher.id))) == 46
    assert await async_session.scalar(select(func.count(OriginalDocument.voucher_id))) == 46
    total = Decimal(sum(102 + i for i in range(46)))
    debit, credit = (await async_session.execute(select(
        func.sum(VoucherEntry.debit_amount), func.sum(VoucherEntry.credit_amount),
    ))).one()
    assert debit == credit == total


async def test_recheck_at_confirmation_moves_changed_original_to_review(
    ready, client, auth_headers, async_session, engine,
):
    path, ids = ready
    body = await preview(client, auth_headers, path, ids)
    item = await async_session.get(InvoiceBatchItem, UUID(ids[0]))
    doc = await async_session.get(OriginalDocument, item.document_id)
    doc.invoice_no = "modified"
    await async_session.commit()

    result = await client.post(path + "/confirm", headers=auth_headers, json=body)
    assert result.status_code == 409
    batch = (await client.get(path, headers=auth_headers)).json()
    assert [i["status"] for i in batch["items"]] == ["review", "ready"]
    assert not await jobs(async_sessionmaker(engine))
    assert await async_session.scalar(select(Voucher.id)) is None


async def test_rollback_on_late_duplicate_preserves_other_success(
    ready, client, auth_headers, async_session, engine, monkeypatch,
):
    from app.core.errors import AppException
    from app.services import document_drafts

    async def conflict(*args):
        raise AppException(409, "DOCUMENT_DUPLICATE", "发现并发重复制单")

    path, ids = ready
    await approve(client, auth_headers, path, ids)
    factory = async_sessionmaker(engine)
    first, second = await jobs(factory)
    with monkeypatch.context() as patch:
        patch.setattr(document_drafts, "check_document_link", conflict)
        await run_job(factory, first.id)
    await run_job(factory, second.id)
    assert list(await async_session.scalars(select(Voucher.voucher_no))) == ["JZ-2026-06-001"]
    assert await async_session.scalar(select(func.count(OriginalDocument.voucher_id))) == 1
    assert await async_session.scalar(select(InvoiceReceipt.error).where(
        InvoiceReceipt.item_id == first.item_id,
    )) == "发现并发重复制单"


async def test_auxiliary_rename_requires_new_preview_and_worker_fails_closed(
    ready, client, auth_headers, async_session, engine,
):
    from app.models.auxiliary import EntryAuxiliary
    from app.services.voucher_validation import AUXILIARIES

    path, ids = ready
    factory = async_sessionmaker(engine)
    # Same UUID in different archive tables must resolve to different labels.
    common_id = uuid4()
    archives, refs = {}, []
    for n, (kind, (field, model)) in enumerate(AUXILIARIES.items()):
        archives[kind] = model(id=common_id, code=f"A{n}", name=f"{kind}档案")
        refs.append({"aux_type": kind, f"{field}_id": str(common_id)})
    async_session.add_all(archives.values())
    await async_session.commit()
    item = await async_session.get(InvoiceBatchItem, UUID(ids[0]))
    result = await client.post(path + "/apply", headers=auth_headers, json={
        "items": [{"id": str(item.id), "version": item.version}], "auxiliaries": refs,
    })
    assert result.status_code == 200, result.text
    await async_session.commit()

    async def current_preview():
        response = await client.post(path + "/preview", headers=auth_headers, json={"item_ids": [ids[0]]})
        assert response.status_code == 200, response.text
        rows = response.json()["items"][0]["entries"][0]["auxiliaries"]
        return {r["aux_type"]: r for r in rows}, {
            "confirmation_id": response.json()["id"], "idempotency_key": str(uuid4()),
        }

    original, body = await current_preview()
    assert {kind: ref["name"] for kind, ref in original.items()} == {k: v.name for k, v in archives.items()}
    person = archives["个人"]
    person.name = "更名后的经办人"
    await async_session.commit()
    stale = await client.post(path + "/confirm", headers=auth_headers, json=body)
    assert stale.status_code == 409
    assert not await jobs(factory)
    state = (await client.get(path, headers=auth_headers)).json()
    assert state["items"][0]["status"] == "review" and state["items"][1]["status"] == "ready"
    assert state["items"][0]["issues"][0]["code"] == "AUXILIARY_CHANGED"

    current, body = await current_preview()
    assert current["个人"]["name"] == person.name
    assert current["个人"]["updated_at"] != original["个人"]["updated_at"]
    assert (await client.post(path + "/confirm", headers=auth_headers, json=body)).status_code == 200
    person.code = "NEW"
    await async_session.commit()
    [job] = await jobs(factory)
    await run_job(factory, job.id)
    assert await async_session.scalar(select(Voucher.id)) is None
    assert await async_session.scalar(select(InvoiceReceipt.status)) == "review"

    # After review, only the original auxiliary references enter the ledger.
    await async_session.refresh(item)
    result = await client.patch(f"{path}/items/{item.id}", headers=auth_headers, json={
        "action": "edit", "version": item.version,
    })
    assert result.status_code == 200, result.text
    current, body = await current_preview()
    assert current["个人"]["code"] == "NEW"
    assert (await client.post(path + "/confirm", headers=auth_headers, json=body)).status_code == 200
    [job] = await jobs(factory)
    await run_job(factory, job.id)
    assert await async_session.scalar(select(func.count(EntryAuxiliary.id))) == 4
    assert await async_session.scalar(select(EntryAuxiliary.individual_id).where(
        EntryAuxiliary.aux_type == "个人",
    )) == common_id


@pytest.mark.parametrize("delay", ["approval", "period", "write"])
async def test_expiry_during_a_wait_rolls_back_outbox_or_draft(
    ready, client, auth_headers, async_session, engine, monkeypatch, delay,
):
    path, ids = ready
    body = await preview(client, auth_headers, path, ids)
    factory = async_sessionmaker(engine)
    future = approvals.now() + approvals.EXECUTION_TTL + timedelta(seconds=5)
    operation = {"approval": "enqueue_job", "period": "lock_period_for_write", "write": "create_document_draft"}[delay]
    original = getattr(approvals, operation)
    reached = False

    async def finish_after_expiry(*args, **kwargs):
        nonlocal reached
        result = await original(*args, **kwargs)
        reached = True
        monkeypatch.setattr(approvals, "now", lambda: future)
        return result

    monkeypatch.setattr(approvals, operation, finish_after_expiry)
    confirmed = await client.post(path + "/confirm", headers=auth_headers, json=body)
    if delay == "approval":
        assert confirmed.status_code == 409
        assert not await jobs(factory)
        assert await async_session.scalar(select(InvoiceReceipt.id)) is None
        assert await async_session.scalar(select(InvoiceConfirmation.confirmed_at)) is None
    else:
        assert confirmed.status_code == 200
        first, second = await jobs(factory)
        await run_job(factory, first.id)
        assert set(await async_session.scalars(select(InvoiceReceipt.status))) == {"review"}
        await run_job(factory, second.id)
        assert set(await async_session.scalars(select(InvoiceReceipt.error))) == {approvals.EXECUTION_EXPIRED}
    assert reached
    assert await async_session.scalar(select(Voucher.id)) is None
    assert await async_session.scalar(select(func.count(OriginalDocument.voucher_id))) == 0
