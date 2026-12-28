"""Owner-scoped file manifests and durable invoice preparation requests."""

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.original_documents import _sanitize_file_name, _upload_root
from app.config import Settings
from app.core.database import get_db
from app.core.security import get_current_user, get_user_permissions, require_permission
from app.models.audit import AuditLog
from app.models.invoice_batch import BatchJob, InvoiceBatch, InvoiceBatchItem
from app.models.original_document import OriginalDocument
from app.models.period import Period
from app.models.user import User
from app.schemas.voucher import AuxiliaryRef
from app.services.document_duplicates import content_key
from app.services.invoice_confirmations import cancel_generation
from app.services.invoice_files import FORMATS, stage_file
from app.services.invoice_jobs import enqueue_job

router = APIRouter()


class FileSlot(BaseModel):
    client_file_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    file_name: str = Field(min_length=1, max_length=255)


class BatchContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credit_code: str | None = Field(None, max_length=50)
    template_id: UUID | None = None
    auxiliaries: list[AuxiliaryRef] = Field(default_factory=list, max_length=4)


class CreateBatch(BaseModel):
    period_id: UUID
    files: list[FileSlot] = Field(min_length=1, max_length=50)
    context: BatchContext = Field(default_factory=BatchContext)


class FinalizeBatch(BaseModel):
    exclude_file_ids: list[str] = Field(default_factory=list, max_length=50)


class RetryBatch(BaseModel):
    item_ids: list[UUID] = Field(min_length=1, max_length=50)


def require_batch_enabled() -> None:
    if not Settings().INVOICE_BATCH_ENABLED:
        raise HTTPException(403, "发票批量制单未启用")


async def ensure_batch_actor(db: AsyncSession, user_id: UUID) -> User:
    """Worker and API both check the current role, not only a cached JWT."""
    user = await db.scalar(
        select(User).options(selectinload(User.role)).where(User.id == user_id)
        .execution_options(populate_existing=True)
    )
    if user is None or not user.is_enabled or "voucher:create" not in get_user_permissions(user):
        raise HTTPException(403, "当前用户无权使用发票批量制单")
    db.info["audit_user_id"] = user.id
    return user


async def batch_user(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:create")),
    enabled: None = Depends(require_batch_enabled),
) -> User:
    return await ensure_batch_actor(db, user.id)


Actor = Annotated[User, Depends(batch_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


async def owned_batch(
    db: AsyncSession, batch_id: UUID, user_id: UUID, *, lock: bool = False,
) -> InvoiceBatch:
    query = select(InvoiceBatch).where(InvoiceBatch.id == batch_id, InvoiceBatch.owner_id == user_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    batch = await db.scalar(query)
    if batch is None:
        raise HTTPException(404, "发票批次不存在")
    return batch


async def _items(db: AsyncSession, batch_id: UUID) -> list[InvoiceBatchItem]:
    return list(await db.scalars(
        select(InvoiceBatchItem).where(InvoiceBatchItem.batch_id == batch_id)
        .order_by(InvoiceBatchItem.created_at, InvoiceBatchItem.id)
    ))


def _utc(value):
    # SQLite returns UTC-naive timestamps on reload; keep retries identical.
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _response(batch: InvoiceBatch, items: list[InvoiceBatchItem]) -> dict:
    return {
        "id": batch.id, "period_id": batch.period_id, "status": batch.status,
        "created_at": _utc(batch.created_at), "version": batch.version, "context": batch.context,
        "items": [{c.name: _utc(getattr(item, c.name)) for c in InvoiceBatchItem.__table__.columns}
                  for item in items],
    }


async def batch_response(db: AsyncSession, batch: InvoiceBatch) -> dict:
    await db.flush()
    return _response(batch, await _items(db, batch.id))


async def commit_batch_response(db: AsyncSession, batch: InvoiceBatch) -> dict:
    """Do not acknowledge a write until commit succeeds (the dependency exits after response)."""
    result = await batch_response(db, batch)
    await db.commit()
    return result


def _audit(db: AsyncSession, batch: InvoiceBatch, action: str, **values) -> None:
    db.add(AuditLog(
        user_id=batch.owner_id, resource_type="invoice_batches", resource_id=batch.id,
        action=action, new_values={"version": batch.version, **values},
    ))


@router.get("/capabilities")
async def capabilities(
    db: Database, user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:create")),
) -> dict:
    await ensure_batch_actor(db, user.id)
    settings = Settings()
    return {
        "enabled": settings.INVOICE_BATCH_ENABLED,
        "ocr_configured": settings.aliyun_ocr_configured,
        "write_enabled": settings.INVOICE_BATCH_ENABLED and settings.INVOICE_BATCH_WRITE_ENABLED,
    }


@router.post("", status_code=201)
async def create_batch(body: CreateBatch, db: Database, user: Actor) -> dict:
    if len({slot.client_file_id for slot in body.files}) != len(body.files):
        raise HTTPException(422, "文件标识重复")
    period = await db.get(Period, body.period_id)
    if not period or period.status != "open":
        raise HTTPException(409, "请选择开放的入账期间")
    batch = InvoiceBatch(
        owner_id=user.id, period_id=period.id, context=body.context.model_dump(
            mode="json", exclude_none=True, exclude_unset=True,
        ),
    )
    db.add(batch)
    await db.flush()
    for slot in body.files:
        name = _sanitize_file_name(slot.file_name)
        if Path(name).suffix.lower() not in FORMATS:
            raise HTTPException(422, "批量制单仅支持 JPG、PNG 和 PDF")
        db.add(InvoiceBatchItem(batch_id=batch.id, client_file_id=slot.client_file_id, file_name=name))
    _audit(db, batch, "CREATE_INVOICE_BATCH", file_count=len(body.files))
    return await commit_batch_response(db, batch)


@router.get("")
async def list_batches(
    db: Database, user: Actor, limit: int = Query(10, ge=1, le=50), offset: int = Query(0, ge=0),
) -> list[dict]:
    batches = list(await db.scalars(
        select(InvoiceBatch).where(InvoiceBatch.owner_id == user.id)
        .order_by(InvoiceBatch.created_at.desc(), InvoiceBatch.id).limit(limit).offset(offset)
    ))
    grouped = defaultdict(list)
    if batches:
        for item in await db.scalars(
            select(InvoiceBatchItem).where(InvoiceBatchItem.batch_id.in_([b.id for b in batches]))
            .order_by(InvoiceBatchItem.created_at, InvoiceBatchItem.id)
        ):
            grouped[item.batch_id].append(item)
    return [_response(batch, grouped[batch.id]) for batch in batches]


@router.get("/{batch_id}")
async def detail(batch_id: UUID, db: Database, user: Actor) -> dict:
    return await batch_response(db, await owned_batch(db, batch_id, user.id))


@router.put("/{batch_id}/files/{client_file_id}")
async def upload_file(
    batch_id: UUID, client_file_id: str, file: UploadFile, db: Database, user: Actor,
) -> dict:
    await owned_batch(db, batch_id, user.id)
    name = _sanitize_file_name(file.filename)
    # No row lock while reading the client file. Concurrent slots only serialize
    # their short final registration, under the same lock as finalize/cancel.
    async with stage_file(file, name, _upload_root(), Settings().UPLOAD_MAX_BYTES) as staged:
        batch = await owned_batch(db, batch_id, user.id, lock=True)
        item = await db.scalar(select(InvoiceBatchItem).where(
            InvoiceBatchItem.batch_id == batch.id, InvoiceBatchItem.client_file_id == client_file_id,
        ).with_for_update())
        if not item or item.file_name != name:
            raise HTTPException(409, "文件与初始清单不符")
        if item.document_id:
            doc = await db.get(OriginalDocument, item.document_id)
            if not doc or staged.digest != await content_key(doc.storage_key):
                raise HTTPException(409, "该文件标识已上传不同内容，请重新创建批次")
            return await commit_batch_response(db, batch)
        if batch.status != "uploading" or item.status != "pending":
            raise HTTPException(409, "清单已封存或原文件已被删除")
        target = staged.publish()
        event.listen(db.sync_session, "after_rollback", lambda _: target.unlink(missing_ok=True), once=True)
        doc = OriginalDocument(
            file_name=name, storage_key=target.name, file_size=staged.size,
            content_type=staged.media_type, uploader_id=user.id, document_type="invoice",
        )
        db.add(doc)
        await db.flush()
        item.document_id = doc.id
        item.evidence = {"document_updated_at": doc.updated_at.isoformat()}
        item.status = "uploaded"
        item.version += 1
        batch.version += 1
        _audit(db, batch, "UPLOAD_INVOICE", item_id=str(item.id), document_id=str(doc.id))
        return await commit_batch_response(db, batch)


async def _analyze(db: AsyncSession, item: InvoiceBatchItem) -> None:
    await enqueue_job(
        db, kind="analyze", batch_id=item.batch_id, item_id=item.id,
        payload={"version": item.version}, key=f"analyze:{item.id}:{item.version}",
    )


@router.post("/{batch_id}/finalize")
async def finalize(
    batch_id: UUID, db: Database, user: Actor, body: FinalizeBatch | None = None,
) -> dict:
    batch = await owned_batch(db, batch_id, user.id, lock=True)
    items = await _items(db, batch.id)
    excluded = set(body.exclude_file_ids) if body else set()
    if batch.status != "uploading":
        if batch.status != "cancelled" and excluded == {
            i.client_file_id for i in items if i.decision.get("upload_excluded")
        }:
            return _response(batch, items)
        raise HTTPException(409, "清单已封存或批次已取消")
    missing = {i.client_file_id for i in items if i.document_id is None}
    if missing != excluded or len(missing) == len(items):
        raise HTTPException(409, "请上传至少一张发票，并补传或明确排除每个缺失的文件")
    for item in items:
        if item.client_file_id in excluded:
            item.status = "excluded"
            item.decision = {"upload_excluded": True, "reason": "未上传，封存时排除"}
            item.version += 1
        else:
            await _analyze(db, item)
    batch.status = "processing"
    batch.version += 1
    _audit(db, batch, "FINALIZE_INVOICE_BATCH", excluded=sorted(excluded))
    return await commit_batch_response(db, batch)


@router.post("/{batch_id}/retry")
async def retry(batch_id: UUID, body: RetryBatch, db: Database, user: Actor) -> dict:
    batch = await owned_batch(db, batch_id, user.id, lock=True)
    items = [i for i in await _items(db, batch.id) if i.id in body.item_ids]
    if batch.status not in {"processing", "review"} or len(items) != len(body.item_ids):
        raise HTTPException(409, "请刷新并选择本批次中识别失败的票据")
    for item in items:
        if item.status != "failed" or item.voucher_id or not item.document_id or item.decision:
            raise HTTPException(409, "只能重试未人工修改的识别失败项")
        item.version += 1
        item.status = "uploaded"
        item.issues, item.error = [], None
        await _analyze(db, item)
    batch.version += 1
    batch.status = "processing"
    _audit(db, batch, "RETRY_INVOICE_BATCH", item_ids=[str(i.id) for i in items])
    return await commit_batch_response(db, batch)


@router.post("/{batch_id}/cancel")
async def cancel(batch_id: UUID, db: Database, user: Actor) -> dict:
    batch = await owned_batch(db, batch_id, user.id, lock=True)
    if batch.status == "cancelled":
        return await commit_batch_response(db, batch)
    if batch.status == "completed":
        raise HTTPException(409, "批次已完成")
    if batch.status == "generating":
        await cancel_generation(db, batch)
    batch.status = "cancelled"
    batch.version += 1
    for item in await _items(db, batch.id):
        if item.status not in {"generated", "excluded", "deferred"}:
            item.status = "deferred"
            item.version += 1
    await db.execute(
        update(BatchJob).where(
            BatchJob.batch_id == batch.id, BatchJob.status.in_(["pending", "dispatched", "running"]),
        ).values(status="cancelled", lease_id=None)
    )
    _audit(db, batch, "CANCEL_INVOICE_BATCH")
    return await commit_batch_response(db, batch)
