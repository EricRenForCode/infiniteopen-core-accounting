"""Server-calculated, owner-scoped previews and explicit draft approvals."""

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.invoice_batches import Actor, Database, owned_batch
from app.services import invoice_confirmations as approvals

router = APIRouter()


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_ids: list[UUID] = Field(min_length=1, max_length=50)


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    confirmation_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=100)


@router.post("/{batch_id}/preview")
async def preview(batch_id: UUID, body: Preview, db: Database, user: Actor) -> dict:
    batch = await owned_batch(db, batch_id, user.id, lock=True)
    result = await approvals.preview(db, batch, body.item_ids)
    await db.commit()
    return result


@router.post("/{batch_id}/confirm")
async def confirm(batch_id: UUID, body: Confirm, db: Database, user: Actor) -> dict:
    batch = await owned_batch(db, batch_id, user.id, lock=True)
    result = await approvals.confirm(db, batch, body.confirmation_id, body.idempotency_key)
    await db.commit()
    return result


@router.get("/{batch_id}/confirmations/{confirmation_id}")
async def receipts(batch_id: UUID, confirmation_id: UUID, db: Database, user: Actor) -> dict:
    batch = await owned_batch(db, batch_id, user.id)
    approval = await approvals.confirmation(db, batch, confirmation_id)
    return await approvals.receipt_response(db, approval)
