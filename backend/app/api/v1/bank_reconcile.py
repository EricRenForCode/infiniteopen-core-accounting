"""Bank reconciliation routes (§3.10)."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_permission
from app.models.user import User
from app.schemas.cashier import BankPairRequest, BankReconcileRequest, BankReconcileResponse
from app.services.bank_reconciliation import run_reconciliation

router = APIRouter(dependencies=[Depends(require_permission("cashier:use"))])


@router.post("")
async def reconcile_bank(
    body: BankReconcileRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BankReconcileResponse:
    """Recompute and persist unique pairs in an open period. Closed periods are read-only."""
    return await run_reconciliation(db, body.period_id, body.account_id, current_user)


@router.post("/match")
async def match_bank(
    body: BankPairRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BankReconcileResponse:
    return await run_reconciliation(db, body.period_id, body.account_id, current_user, pair=body)


@router.post("/unmatch")
async def unmatch_bank(
    body: BankPairRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BankReconcileResponse:
    return await run_reconciliation(db, body.period_id, body.account_id, current_user, pair=body, release=True)
