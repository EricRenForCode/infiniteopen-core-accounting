"""Bank reconciliation routes (§3.10)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_permission
from app.models.account import Account
from app.models.period import Period
from app.schemas.cashier import BankReconcileRequest, BankReconcileResponse
from app.services.bank_reconciliation import reconcile_accounts

router = APIRouter(dependencies=[Depends(get_current_user), Depends(require_permission("cashier:use"))])


@router.post("", response_model=BankReconcileResponse)
async def reconcile_bank(
    body: BankReconcileRequest,
    db: AsyncSession = Depends(get_db),
) -> BankReconcileResponse:
    """Compare movements for an account without linking or posting automatically."""
    account = await db.get(Account, body.account_id)
    if not account:
        raise HTTPException(404, "科目不存在")
    if not await db.get(Period, body.period_id):
        raise HTTPException(404, "会计期间不存在")
    results = await reconcile_accounts(db, body.period_id, account.id)
    return results.get(account.code, BankReconcileResponse())
