"""Cash and Bank Journal models — §2.13"""

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional
from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin


class CashJournal(Base, UUIDPrimaryKeyMixin):
    """现金日记账 — §2.13"""

    __tablename__ = "cash_journals"

    date: Mapped[date] = mapped_column(Date, nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("periods.id"), nullable=False
    )
    voucher_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vouchers.id"), nullable=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False
    )
    summary: Mapped[str] = mapped_column(String(200), nullable=False)
    debit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    credit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    serial_no: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, comment="支票号/凭证号"
    )
    counterparty: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="对方单位/摘要"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        Index("idx_cash_journals_account_date", "account_id", "date"),
    )

    def __repr__(self) -> str:
        return f"<CashJournal {self.date} {self.summary}>"


class BankJournal(Base, UUIDPrimaryKeyMixin):
    """银行日记账 — §2.13"""

    __tablename__ = "bank_journals"

    date: Mapped[date] = mapped_column(Date, nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("periods.id"), nullable=False
    )
    voucher_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vouchers.id"), nullable=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False
    )
    summary: Mapped[str] = mapped_column(String(200), nullable=False)
    debit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    credit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    # NULL for historical rows and imports without bank-supplied balances.
    statement_balance: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    serial_no: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, comment="支票号/凭证号"
    )
    counterparty: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        Index("idx_bank_journals_account_date", "account_id", "date"),
        CheckConstraint(
            "statement_balance IS NULL OR balance = statement_balance",
            name="ck_bank_journal_statement_balance",
        ),
    )

    def __repr__(self) -> str:
        return f"<BankJournal {self.date} {self.summary}>"


class BankReconciliationMatch(Base, UUIDPrimaryKeyMixin):
    """A one-to-one pairing, retained after release for the audit history."""

    __tablename__ = "bank_reconciliation_matches"

    bank_entry_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bank_journals.id"), index=True)
    voucher_entry_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("voucher_entries.id"))
    source: Mapped[str] = mapped_column(String(10))
    # Only legacy explicit links lack a known operator.
    matched_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id"))
    matched_by_name: Mapped[str] = mapped_column(String(100))
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    released_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id"))
    released_by_name: Mapped[Optional[str]] = mapped_column(String(100))
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    release_reason: Mapped[Optional[str]] = mapped_column(String(10))

    __table_args__ = (
        CheckConstraint("source IN ('auto', 'manual', 'import')", name="ck_bank_match_source"),
        CheckConstraint("release_reason IN ('manual', 'refresh')", name="ck_bank_match_release"),
        Index("uq_bank_match_active_statement", "bank_entry_id", unique=True,
              postgresql_where=text("released_at IS NULL"), sqlite_where=text("released_at IS NULL")),
        Index("uq_bank_match_active_posting", "voucher_entry_id", unique=True,
              postgresql_where=text("released_at IS NULL"), sqlite_where=text("released_at IS NULL")),
    )
