"""Transactional outbox and fenced leases for invoice batch processing.

The broker can lose a message or deliver it twice. PostgreSQL owns scheduling,
leases and recovery. A worker never holds the job row lock during business I/O.
"""

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.invoice_batch import BatchJob, InvoiceBatch, InvoiceBatchItem

logger = logging.getLogger(__name__)
RESEND_SECONDS = 60
LEASE_SECONDS = 150
MAX_ATTEMPTS = 3

Factory = async_sessionmaker[AsyncSession]


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def enqueue_job(
    db: AsyncSession, *, kind: str, batch_id: UUID, item_id: UUID | None, payload: dict, key: str,
) -> UUID:
    """Persist within the caller's transaction. A repeated command has one job."""
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    await db.flush()
    job_id = await db.scalar(
        insert(BatchJob)
        .values(key=key, kind=kind, batch_id=batch_id, item_id=item_id, payload=payload, due_at=_now())
        .on_conflict_do_nothing(index_elements=["key"])
        .returning(BatchJob.id)
    )
    if job_id is not None:
        return job_id
    existing = await db.scalar(select(BatchJob).where(BatchJob.key == key))
    if (existing.kind, existing.batch_id, existing.item_id, existing.payload) != (
        kind, batch_id, item_id, payload,
    ):
        raise ValueError("Conflicting invoice job key")
    return existing.id


async def reserve_due_jobs(factory: Factory, limit: int = 100) -> list[UUID]:
    """Separate broker sends from the transaction. A lost send will be retried."""
    now = _now()
    async with factory.begin() as db:
        jobs = list(await db.scalars(
            select(BatchJob).where(
                BatchJob.status.in_(("pending", "dispatched", "running")), BatchJob.due_at <= now,
            ).order_by(BatchJob.due_at).limit(limit).with_for_update(skip_locked=True)
        ))
        for job in jobs:
            job.status = "dispatched"
            job.lease_id = None
            job.due_at = now + timedelta(seconds=RESEND_SECONDS)
        return [job.id for job in jobs]


async def _claim(factory: Factory, job_id: UUID) -> BatchJob | None:
    now = _now()
    async with factory.begin() as db:
        job = await db.scalar(select(BatchJob).where(
            BatchJob.id == job_id,
            (BatchJob.status == "dispatched") | (
                BatchJob.status.in_(("pending", "running")) & (BatchJob.due_at <= now)
            ),
        ).with_for_update())
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.lease_id = uuid4()
        job.due_at = now + timedelta(seconds=LEASE_SECONDS)
        await db.flush()
        db.expunge(job)  # claim fields remain accessible for expire_on_commit factories
        return job


async def _finish(factory: Factory, job: BatchJob, status: str, error: str | None = None) -> None:
    async with factory.begin() as db:
        current = await db.scalar(select(BatchJob).where(
            BatchJob.id == job.id, BatchJob.lease_id == job.lease_id,
            BatchJob.status == "running",
        ).with_for_update())
        if current is None:
            return  # cancelled or a new worker owns the lease
        current.status, current.lease_id, current.error = status, None, error
        if status == "pending":
            current.due_at = _now() + timedelta(seconds=5 * job.attempts)


async def _analysis_failed(factory: Factory, job: BatchJob) -> None:
    async with factory.begin() as db:
        batch = await db.scalar(select(InvoiceBatch).where(
            InvoiceBatch.id == job.batch_id,
        ).with_for_update())
        if not batch or batch.status != "processing":
            return
        db.info["audit_user_id"] = batch.owner_id
        items = list(await db.scalars(select(InvoiceBatchItem).where(
            InvoiceBatchItem.batch_id == batch.id,
        ).order_by(InvoiceBatchItem.id).with_for_update()))
        if job.kind == "refresh":
            # Do not leave the batch in processing forever if the final refresh fails.
            if any(i.status in {"uploaded", "processing"} for i in items):
                return
            failed = [i for i in items if i.status == "recognized"]
            batch.status = "review"
        else:
            failed = [i for i in items if i.id == job.item_id and i.version == job.payload["version"]
                      and i.status in {"uploaded", "processing"}]
            if not failed:
                return  # a completed business transaction or a later edit superseded this job
        for item in failed:
            item.status = "failed"
            item.version += 1
            item.error = "识别或检查未完成，请检查服务后重试"
            item.issues = [{"code": "ANALYSIS_FAILED", "message": item.error}]
        batch.version += 1
        if job.kind == "analyze":
            await enqueue_job(db, kind="refresh", batch_id=batch.id, item_id=None,
                              payload={}, key=f"refresh:{job.id}")


async def run_job(factory: Factory, job_id: UUID) -> None:
    """Invoke trusted idempotent handlers. Never publish exception details or OCR data."""
    from app.services.invoice_handlers import FAILURE_HANDLERS, HANDLERS

    job = await _claim(factory, job_id)
    if job is None:
        return
    handler = HANDLERS.get(job.kind)
    error = "MissingHandler" if handler is None else "LeaseExpired"
    if handler is not None and job.attempts <= MAX_ATTEMPTS:
        try:
            await handler(factory, job.batch_id, job.item_id, job.payload)
        except Exception as exc:
            error = type(exc).__name__
            logger.warning("Invoice job %s attempt %s failed (%s)", job.id, job.attempts, error)
            permanent = isinstance(exc, HTTPException) and exc.status_code in {400, 401, 403, 404, 409, 422}
            if not permanent and job.attempts < MAX_ATTEMPTS:
                await _finish(factory, job, "pending", error)
                return
        else:
            await _finish(factory, job, "done")
            return

    # Terminal callbacks are replayable too. If a callback itself crashes, leave
    # the lease intact so a later worker can still settle the item and receipt.
    callback = FAILURE_HANDLERS.get(job.kind)
    if callback is not None:
        await callback(factory, job.batch_id, job.item_id, job.payload)
    elif job.kind in {"analyze", "refresh"}:
        await _analysis_failed(factory, job)
    await _finish(factory, job, "failed", error)
