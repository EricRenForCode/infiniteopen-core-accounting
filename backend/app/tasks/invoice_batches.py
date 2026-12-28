"""Celery only transports IDs. A fresh, fork-safe async engine serves each task."""

import asyncio
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.core.audit import install_audit_listeners
from app.services.invoice_jobs import reserve_due_jobs, run_job
from app.tasks import celery_app


@asynccontextmanager
async def _sessions(settings: Settings):
    install_audit_listeners()
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def _due(settings: Settings):
    async with _sessions(settings) as factory:
        return await reserve_due_jobs(factory)


async def _execute(settings: Settings, job_id: UUID):
    async with _sessions(settings) as factory:
        await run_job(factory, job_id)


@celery_app.task(name="invoices.dispatch")
def dispatch():
    settings = Settings()
    if settings.INVOICE_BATCH_ENABLED:
        for job_id in asyncio.run(_due(settings)):
            execute.delay(str(job_id))


@celery_app.task(name="invoices.execute", soft_time_limit=100, time_limit=120)
def execute(job_id: str):
    settings = Settings()
    if settings.INVOICE_BATCH_ENABLED:
        asyncio.run(_execute(settings, UUID(job_id)))
