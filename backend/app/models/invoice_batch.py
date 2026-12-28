"""Durable invoice work queues. A batch item survives document/voucher deletion."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class InvoiceBatch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "invoice_batches"

    owner_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("users.id"))
    period_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("periods.id"))
    status: Mapped[str] = mapped_column(String(20), default="uploading")
    context: Mapped[dict] = mapped_column(JSONB, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)

    __table_args__ = (Index("ix_invoice_batches_owner_created", "owner_id", "created_at"),)


class InvoiceBatchItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "invoice_batch_items"

    batch_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("invoice_batches.id"))
    client_file_id: Mapped[str] = mapped_column(String(100))
    file_name: Mapped[str] = mapped_column(String(255))
    document_id: Mapped[UUID | None] = mapped_column(
        PG_UUID, ForeignKey("original_documents.id", ondelete="SET NULL"), index=True,
    )
    status: Mapped[str] = mapped_column(String(20), default="pending")
    version: Mapped[int] = mapped_column(Integer, default=1)
    fields: Mapped[dict] = mapped_column(JSONB, default=dict)
    entries: Mapped[list] = mapped_column(JSONB, default=list)
    issues: Mapped[list] = mapped_column(JSONB, default=list)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict)
    decision: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Historical receipt. Deleting a draft must never re-arm a previous confirmation.
    voucher_id: Mapped[UUID | None] = mapped_column(PG_UUID)
    voucher_no: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(String(255))

    __table_args__ = (
        UniqueConstraint("batch_id", "client_file_id", name="uq_invoice_batch_file"),
    )


class BatchJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Outbox plus execution lease. Only the job id is sent to the broker."""

    __tablename__ = "batch_jobs"

    key: Mapped[str] = mapped_column(String(255), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    batch_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("invoice_batches.id"), index=True)
    item_id: Mapped[UUID | None] = mapped_column(PG_UUID, ForeignKey("invoice_batch_items.id"))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # For pending jobs, when to send/re-send. For running jobs, when the lease expires.
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_id: Mapped[UUID | None] = mapped_column(PG_UUID)
    error: Mapped[str | None] = mapped_column(String(255))

    __table_args__ = (Index("ix_batch_jobs_due", "status", "due_at"),)
