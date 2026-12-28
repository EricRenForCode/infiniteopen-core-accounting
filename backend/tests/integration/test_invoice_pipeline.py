"""Exercise real routes and transaction/lease boundaries, without external OCR."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.main import app
from app.models.invoice_batch import BatchJob, InvoiceBatchItem
from app.models.original_document import OriginalDocument
from app.models.voucher import Voucher
from app.services.invoice_handlers import FAILURE_HANDLERS, HANDLERS
from app.services.invoice_jobs import _claim, _finish, enqueue_job, reserve_due_jobs, run_job

URL = "/api/v1/invoice-batches"


@pytest.fixture(autouse=True)
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("INVOICE_BATCH_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    monkeypatch.setenv("ALIYUN_OCR_ACCESS_KEY_ID", "")
    monkeypatch.setenv("INVOICE_BATCH_WRITE_ENABLED", "false")
    return tmp_path / "original_documents"


def manifest(period, count):
    return {
        "period_id": str(period.id),
        "files": [{"file_name": f"发票 {n}.pdf", "client_file_id": str(n)} for n in range(count)],
    }


async def create(client, headers, period, count=1):
    response = await client.post(URL, headers=headers, json=manifest(period, count))
    assert response.status_code == 201, response.text
    batch = response.json()
    assert batch["status"] == "uploading"
    assert len(batch["items"]) == count
    return URL + "/" + batch["id"]


async def upload(client, headers, batch, n=0, content=b"%PDF-1.4 sample"):
    return await client.put(
        f"{batch}/files/{n}", headers=headers,
        files={"file": (f"发票 {n}.pdf", content, "application/octet-stream")},
    )


async def test_feature_permissions_ownership_and_manifest(
    client, auth_headers, auth_headers_user2, test_period, monkeypatch, test_role, async_session,
):
    monkeypatch.setenv("INVOICE_BATCH_ENABLED", "false")
    assert (await client.get(URL + "/capabilities", headers=auth_headers)).json() == {
        "enabled": False, "ocr_configured": False, "write_enabled": False,
    }
    assert (await client.get(URL, headers=auth_headers)).status_code == 403
    monkeypatch.setenv("INVOICE_BATCH_ENABLED", "true")
    duplicate = manifest(test_period, 2)
    duplicate["files"][1] = duplicate["files"][0]
    for body in [manifest(test_period, 0), manifest(test_period, 51), duplicate]:
        assert (await client.post(URL, headers=auth_headers, json=body)).status_code == 422
    batch = await create(client, auth_headers, test_period)
    assert (await client.get(batch, headers=auth_headers_user2)).status_code == 404
    assert (await upload(client, auth_headers_user2, batch)).status_code == 404
    assert (await client.get(URL, headers=auth_headers_user2)).json() == []
    test_role.permissions = {"voucher:create": False}
    await async_session.commit()
    # The old bearer token still grants create, but role revocation wins.
    assert (await client.get(batch, headers=auth_headers)).status_code == 403


async def test_50_files_no_lost_slots_no_vouchers(
    client, auth_headers, test_period, upload_dir, async_session,
):
    batch = await create(client, auth_headers, test_period, 50)
    for n in range(50):
        response = await upload(client, auth_headers, batch, n)
        assert response.status_code == 200, response.text
    replay = await upload(client, auth_headers, batch)
    assert replay.json() == response.json()
    assert (await upload(client, auth_headers, batch, content=b"%PDF-replace")).status_code == 409
    assert len(list(upload_dir.iterdir())) == 50
    assert await async_session.scalar(select(func.count()).select_from(OriginalDocument)) == 50
    assert await async_session.scalar(select(func.count()).select_from(BatchJob)) == 0
    for _ in range(2):
        finalized = await client.post(batch + "/finalize", headers=auth_headers)
        assert finalized.status_code == 200, finalized.text
        assert finalized.json()["status"] == "processing"
    assert (await client.get(URL, headers=auth_headers)).json() == [finalized.json()]
    assert await async_session.scalar(select(func.count()).select_from(BatchJob)) == 50
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 0


async def test_partial_upload_cancel_and_stale_worker(
    client, auth_headers, test_period, engine, monkeypatch, upload_dir,
):
    factory = async_sessionmaker(engine, expire_on_commit=False)
    batch = await create(client, auth_headers, test_period, 2)
    assert (await upload(client, auth_headers, batch, content=b"fake")).status_code == 422
    assert not list(upload_dir.iterdir())
    assert (await upload(client, auth_headers, batch)).status_code == 200
    assert (await client.post(batch + "/finalize", headers=auth_headers)).status_code == 409
    response = await client.post(batch + "/finalize", headers=auth_headers, json={"exclude_file_ids": ["1"]})
    assert sorted(i["status"] for i in response.json()["items"]) == ["excluded", "uploaded"]
    assert (await upload(client, auth_headers, batch, n=1)).status_code == 409
    job_id, = await reserve_due_jobs(factory)
    stale = await _claim(factory, job_id)
    assert (await client.post(batch + "/cancel", headers=auth_headers)).status_code == 200
    await _finish(factory, stale, "done")
    monkeypatch.setitem(HANDLERS, "analyze", lambda *_: pytest.fail("cancelled task"))
    await run_job(factory, job_id)
    async with factory() as db:
        assert (await db.get(BatchJob, job_id)).status == "cancelled"
    assert len(list(upload_dir.iterdir())) == 1
    assert (await client.get(batch, headers=auth_headers)).json()["status"] == "cancelled"


async def expire(factory, job_id):
    async with factory.begin() as db:
        await db.execute(update(BatchJob).where(BatchJob.id == job_id)
                         .values(due_at=datetime.now(timezone.utc) - timedelta(seconds=1)))


async def test_worker_lease_recovery_and_dedup(engine, client, auth_headers, test_period, monkeypatch):
    factory = async_sessionmaker(engine)
    batch = await create(client, auth_headers, test_period)
    await upload(client, auth_headers, batch)
    await client.post(batch + "/finalize", headers=auth_headers)
    job_id, = await reserve_due_jobs(factory)
    assert await reserve_due_jobs(factory) == []  # prevent duplicate sends
    await expire(factory, job_id)  # broker lost the first send
    assert await reserve_due_jobs(factory) == [job_id]
    first = await _claim(factory, job_id)
    assert await _claim(factory, job_id) is None
    await expire(factory, job_id)  # worker terminated without completion
    assert await reserve_due_jobs(factory) == [job_id]
    calls = []

    async def analyze(factory, batch_id, item_id, payload):
        calls.append((batch_id, item_id, payload))
        await _finish(factory, first, "failed")  # lease fencing

    monkeypatch.setitem(HANDLERS, "analyze", analyze)
    await run_job(factory, job_id)
    await run_job(factory, job_id)
    assert calls == [(first.batch_id, first.item_id, first.payload)]
    async with factory.begin() as db:
        job = await db.get(BatchJob, job_id)
        assert (job.status, job.attempts) == ("done", 2)
        assert await enqueue_job(db, kind=job.kind, batch_id=job.batch_id, item_id=job.item_id,
                                 payload=job.payload, key=job.key) == job_id


async def test_retry_budget_terminal_failure_and_manual_requeue(
    engine, client, auth_headers, test_period, monkeypatch,
):
    factory = async_sessionmaker(engine)
    batch = await create(client, auth_headers, test_period)
    await upload(client, auth_headers, batch)
    await client.post(batch + "/finalize", headers=auth_headers)
    job_id, = await reserve_due_jobs(factory)

    async def fail(*args):
        raise TimeoutError("Private upstream response not safe for logs")

    monkeypatch.setitem(HANDLERS, "analyze", fail)
    for _ in range(3):
        await expire(factory, job_id)
        await run_job(factory, job_id)
    async with factory() as db:
        job = await db.get(BatchJob, job_id)
        assert (job.status, job.error) == ("failed", "TimeoutError")
        assert await db.scalar(select(BatchJob.id).where(BatchJob.kind == "refresh"))
    response = (await client.get(batch, headers=auth_headers)).json()
    item, = response["items"]
    assert item["status"] == "failed" and "Private" not in item["error"]
    for expected in (200, 409):
        retry = await client.post(batch + "/retry", headers=auth_headers, json={"item_ids": [item["id"]]})
        assert retry.status_code == expected, retry.text
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(BatchJob).where(BatchJob.kind == "analyze")) == 2


async def test_terminal_callback_on_lost_final_attempt(
    engine, client, auth_headers, test_period, monkeypatch,
):
    factory = async_sessionmaker(engine)
    batch = await create(client, auth_headers, test_period)
    async with factory.begin() as db:
        row = await db.scalar(select(InvoiceBatchItem))
        job_id = await enqueue_job(
            db, kind="generate", batch_id=UUID(batch.split("/")[-1]), item_id=row.id,
            payload={}, key=str(uuid4()),
        )
    for _ in range(3):
        await _claim(factory, job_id)
        await expire(factory, job_id)
    seen = []

    async def failed(factory, batch_id, item_id, payload):
        seen.append(item_id)

    monkeypatch.setitem(HANDLERS, "generate", lambda *_: pytest.fail("must respect budget"))
    monkeypatch.setitem(FAILURE_HANDLERS, "generate", failed)
    await run_job(factory, job_id)
    await run_job(factory, job_id)
    assert len(seen) == 1


async def test_failed_registration_cleans_upload(
    client, auth_headers, test_period, monkeypatch, upload_dir,
):
    batch = await create(client, auth_headers, test_period)

    async def fail_commit(session):
        await session.flush()
        raise RuntimeError("rollback")

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", fail_commit)
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=client.base_url,
        ) as test_client:
            assert (await upload(test_client, auth_headers, batch)).status_code == 500
    assert not list(upload_dir.iterdir())
    assert (await client.get(batch, headers=auth_headers)).json()["items"][0]["status"] == "pending"


async def test_pg_concurrent_same_slot_and_dispatch(
    engine, client, auth_headers, test_period, upload_dir,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    batch = await create(client, auth_headers, test_period)
    first, second = await asyncio.gather(*[upload(client, auth_headers, batch) for _ in range(2)])
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(list(upload_dir.iterdir())) == 1
    await asyncio.gather(*[client.post(batch + "/finalize", headers=auth_headers) for _ in range(2)])
    factory = async_sessionmaker(engine)
    jobs = await asyncio.gather(*[reserve_due_jobs(factory) for _ in range(2)])
    job_id, = jobs[0] + jobs[1]
    claims = await asyncio.gather(*[_claim(factory, job_id) for _ in range(2)])
    assert sum(c is not None for c in claims) == 1
