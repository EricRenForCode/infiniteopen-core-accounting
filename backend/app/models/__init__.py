"""Models package — imports all ORM models for Alembic auto-detection."""

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.account import Account
from app.models.voucher import Voucher, VoucherEntry, VoucherTemplate
from app.models.auxiliary import (
    Department,
    Individual,
    Counterparty,
    Project,
    EntryAuxiliary,
)
from app.models.period import Period, AccountBalance, CarryTemplate, CarryForward
from app.models.user import User, Role, RefreshToken
from app.models.audit import AuditLog
from app.models.cashier import CashJournal, BankJournal, BankReconciliationMatch
from app.models.asset import FixedAsset, FixedAssetDepreciation, FixedAssetDisposal
from app.models.system_param import SystemParam
from app.models.original_document import OriginalDocument
from app.models.invoice_batch import BatchJob, InvoiceBatch, InvoiceBatchItem
from app.models.invoice_confirmation import InvoiceConfirmation, InvoiceReceipt

__all__ = [
    # Base
    "Base",
    "TimestampMixin",
    "UUIDPrimaryKeyMixin",
    # Account
    "Account",
    # Voucher
    "Voucher",
    "VoucherEntry",
    "VoucherTemplate",
    # Auxiliary
    "Department",
    "Individual",
    "Counterparty",
    "Project",
    "EntryAuxiliary",
    # Period
    "Period",
    "AccountBalance",
    "CarryTemplate",
    "CarryForward",
    # User
    "User",
    "Role",
    "RefreshToken",
    # Audit
    "AuditLog",
    # Cashier
    "CashJournal",
    "BankJournal",
    "BankReconciliationMatch",
    # Asset
    "FixedAsset",
    "FixedAssetDepreciation",
    "FixedAssetDisposal",
    # SystemParam
    "SystemParam",
    # OriginalDocument
    "OriginalDocument",
    "InvoiceBatch",
    "InvoiceBatchItem",
    "BatchJob",
    "InvoiceConfirmation",
    "InvoiceReceipt",
]
