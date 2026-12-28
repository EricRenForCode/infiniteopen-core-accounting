"""Server-owned snapshots and durable per-item results of invoice approvals."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class InvoiceConfirmation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "invoice_confirmations"

    batch_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("invoice_batches.id"))
    owner_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("users.id"))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="preview")

    __table_args__ = (
        UniqueConstraint("batch_id", "idempotency_key", name="uq_invoice_confirmation_key"),
    )


class InvoiceReceipt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "invoice_receipts"

    confirmation_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("invoice_confirmations.id"))
    item_id: Mapped[UUID] = mapped_column(PG_UUID, ForeignKey("invoice_batch_items.id"))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    error: Mapped[str | None] = mapped_column(String(255))
    # Never release a successful command if its draft is deleted later.
    voucher_id: Mapped[UUID | None] = mapped_column(PG_UUID)
    voucher_no: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        UniqueConstraint("confirmation_id", "item_id", name="uq_invoice_receipt"),
        Index(
            "uq_invoice_active_receipt", "item_id", unique=True,
            postgresql_where=text("status IN ('pending','generated')"),
            sqlite_where=text("status IN ('pending','generated')"),
        ),
    )
