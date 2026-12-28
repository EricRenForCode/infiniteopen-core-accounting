"""Approved supplier/product to template mapping for the current company."""
import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class InvoiceRule(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "invoice_rules"

    seller_tax_id: Mapped[str] = mapped_column(String(20), index=True)
    keyword: Mapped[str] = mapped_column(String(100))
    template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("voucher_templates.id"))
    template_digest: Mapped[str] = mapped_column(String(64))
    amount_sources: Mapped[list] = mapped_column(JSONB)
    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
