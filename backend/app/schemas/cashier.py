"""Cashier and Asset schemas (§3.10, §3.11)."""

from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional
from pydantic import BaseModel, Field, StrictBool, model_validator
from uuid import UUID


# ── Cash Journal (§3.10) ──────────────────────────────────────


class CashJournalRow(BaseModel):
    """Row in cash journal."""

    id: UUID
    date: date
    voucher_id: Optional[UUID] = None
    voucher_no: Optional[str] = None
    account_id: UUID
    account_code: Optional[str] = None
    account_name: Optional[str] = None
    summary: str
    debit: Decimal
    credit: Decimal
    balance: Decimal
    serial_no: Optional[str] = None
    counterparty: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class JournalEntryInput(BaseModel):
    """A standalone movement may explicitly reference an existing posting."""

    date: date
    summary: str = Field(min_length=1, max_length=200)
    debit: Decimal = Field(default=Decimal("0"), ge=0, max_digits=18, decimal_places=2)
    credit: Decimal = Field(default=Decimal("0"), ge=0, max_digits=18, decimal_places=2)
    serial_no: Optional[str] = Field(default=None, max_length=50)
    counterparty: Optional[str] = Field(default=None, max_length=200)
    voucher_id: Optional[UUID] = None
    voucher_no: Optional[str] = Field(default=None, min_length=1, max_length=20)

    model_config = {"str_strip_whitespace": True}

    @model_validator(mode="after")
    def validate_movement(self):
        if (self.debit > 0) == (self.credit > 0):
            raise ValueError("借贷金额必须一方为正数，另一方为零")
        return self


class CashJournalCreate(JournalEntryInput):
    account_id: UUID
    opening_balance: Decimal | None = Field(default=None, max_digits=18, decimal_places=2)


class CashJournalResponse(BaseModel):
    """GET /cash-journals response."""

    account: dict
    period: dict
    opening_balance: Decimal = Decimal("0")
    can_set_opening: bool = False
    rows: List[CashJournalRow]
    total_debit: Decimal
    total_credit: Decimal
    closing_balance: Decimal = Decimal("0")


# ── Bank Journal (§3.10) ──────────────────────────────────────


class BankJournalRow(CashJournalRow):
    """Row in a bank statement."""


class BankJournalCreate(JournalEntryInput):
    account_id: UUID


class BankJournalImportRow(JournalEntryInput):
    """Single row in bank statement import."""

    # Only valid for the number of similar movements reviewed by the operator.
    confirmed_matches: int | None = Field(default=None, ge=1, strict=True)
    statement_balance: Decimal | None = Field(default=None, max_digits=18, decimal_places=2)


class BankJournalImportRequest(BaseModel):
    """POST /bank-journals/import request body."""
    account_id: UUID
    period_id: UUID
    rows: List[BankJournalImportRow] = Field(min_length=1)
    opening_balance: Decimal | None = Field(default=None, max_digits=18, decimal_places=2)


class BankJournalImportResponse(BaseModel):
    """Import result."""
    imported: int
    errors: List[dict] = Field(default_factory=list)


class BankJournalResponse(BaseModel):
    """GET /bank-journals response."""

    account: dict
    period: dict
    opening_balance: Decimal = Decimal("0")
    can_set_opening: bool = False
    rows: List[BankJournalRow]
    total_debit: Decimal
    total_credit: Decimal
    closing_balance: Decimal = Decimal("0")


# ── Bank Reconciliation (§3.10) ───────────────────────────────


class BankReconcileRequest(BaseModel):
    """POST /bank-reconcile request."""
    account_id: UUID
    period_id: UUID


class BankPairRequest(BankReconcileRequest):
    bank_entry_id: UUID
    voucher_entry_id: UUID


class BankPairDetails(BaseModel):
    bank_entry_id: UUID
    voucher_entry_id: UUID
    date: date
    amount: Decimal
    description: str
    direction: Literal["debit", "credit"]
    source: Literal["auto", "manual", "import"]
    voucher_no: str
    row_number: int


class BankReconcileMatch(BankPairDetails):
    voucher_date: date
    voucher_summary: str
    counterparty: str
    serial_no: str


class BankMatchEvent(BankPairDetails):
    action: Literal["match", "unmatch"]
    operator: str
    created_at: datetime
    release_reason: Literal["manual", "refresh"] | None = None


class BankReconcileResponse(BaseModel):
    """POST /bank-reconcile response."""

    can_edit: bool = False
    matched: List[BankReconcileMatch] = Field(default_factory=list)
    history: List[BankMatchEvent] = Field(default_factory=list)
    bank_only: List[dict] = Field(default_factory=list)   # 银行已记企业未记
    voucher_only: List[dict] = Field(default_factory=list) # 企业已记银行未记
    bank_balance: Decimal = Decimal("0")
    voucher_balance: Decimal = Decimal("0")
    reconciled_balance: Decimal = Decimal("0")
    # The three original fields above are net activity, not ending balances.
    bank_opening: Decimal = Decimal("0")
    voucher_opening: Decimal = Decimal("0")
    opening_difference: Decimal = Decimal("0")
    bank_closing: Decimal = Decimal("0")
    voucher_closing: Decimal = Decimal("0")
    closing_difference: Decimal = Decimal("0")


# ── Fixed Assets (§3.11) ──────────────────────────────────────


class FixedAssetCreate(BaseModel):
    """Create a fixed asset card."""
    code: str = Field(..., min_length=1, max_length=20)
    name: str = Field(..., min_length=1, max_length=100)
    category: str = Field(..., min_length=1, max_length=50)
    purchase_date: date
    purchase_amount: Decimal = Field(..., gt=0, max_digits=18, decimal_places=2)
    salvage_value: Decimal = Field(Decimal("0"), ge=0, max_digits=18, decimal_places=2)
    useful_life_months: int = Field(..., gt=0)
    depreciation_method: str = Field(default="straight", pattern="^(straight|double_declining|sum_of_years)$")
    dept_id: Optional[UUID] = None


class FixedAssetUpdate(BaseModel):
    """Update a fixed asset card."""
    code: Optional[str] = Field(None, min_length=1, max_length=20)
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    category: Optional[str] = Field(None, min_length=1, max_length=50)
    purchase_date: Optional[date] = None
    purchase_amount: Optional[Decimal] = Field(None, gt=0, max_digits=18, decimal_places=2)
    salvage_value: Optional[Decimal] = Field(None, ge=0, max_digits=18, decimal_places=2)
    useful_life_months: Optional[int] = Field(None, gt=0)
    depreciation_method: Optional[str] = Field(None, pattern="^(straight|double_declining|sum_of_years)$")
    dept_id: Optional[UUID] = None
    status: Optional[str] = Field(None, pattern="^(in_use|disposed|cleared)$")


class FixedAssetResponse(BaseModel):
    """Fixed asset card response."""
    id: UUID
    code: str
    name: str
    category: str
    purchase_date: date
    purchase_amount: Decimal
    salvage_value: Decimal
    useful_life_months: int
    depreciation_method: str
    monthly_depreciation: Decimal
    accumulated_depreciation: Decimal
    net_value: Decimal
    status: str
    dept_id: Optional[UUID] = None
    created_at: datetime
    depreciation_status: Optional[str] = None
    missing_depreciation_month: Optional[str] = None
    disposal_date: Optional[date] = None
    disposal_amount: Optional[Decimal] = None
    disposal_period_id: Optional[UUID] = None

    model_config = {"from_attributes": True}


class DepreciateRequest(BaseModel):
    """POST /fixed-assets/{id}/depreciate request."""
    period_id: UUID
    confirm_catch_up: StrictBool = False
    confirmed_legacy_accumulated: Optional[Decimal] = Field(
        None, gt=0, max_digits=18, decimal_places=2,
        description="旧卡片首次计提前核对的原累计折旧金额，确认本期尚未计提",
    )
    confirmed_legacy_months: Optional[int] = Field(
        None, gt=0, description="使用年数总和法时核对的历史计提月数",
    )


class DepreciateBatchRequest(BaseModel):
    """POST /fixed-assets/depreciate-batch request."""
    period_id: UUID


class DepreciateResponse(BaseModel):
    """Depreciation result."""
    asset_id: UUID
    asset_name: str
    monthly_depreciation: Decimal
    accumulated_depreciation: Decimal
    net_value: Decimal


class DisposeRequest(BaseModel):
    """POST /fixed-assets/{id}/dispose request."""
    period_id: UUID
    disposal_date: date
    disposal_amount: Decimal = Field(Decimal("0"), ge=0, max_digits=18, decimal_places=2)


class AssetReportResponse(BaseModel):
    """GET /fixed-assets/reports response."""
    period: dict
    total_assets: int
    total_original_value: Decimal
    total_accumulated_depreciation: Decimal
    total_net_value: Decimal
    legacy_balance_count: int = 0
    undated_disposal_count: int = 0
    by_category: List[dict]  # {category, count, original, depreciation, net}
    by_status: List[dict]    # {status, count, net_value}
