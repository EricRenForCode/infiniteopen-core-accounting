"""Cash journal routes (§3.10)."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_permission
from app.models.cashier import CashJournal
from app.schemas.cashier import CashJournalCreate, CashJournalResponse, CashJournalRow
from app.services.journals import read_journal, write_journal

router = APIRouter(dependencies=[Depends(get_current_user), Depends(require_permission("cashier:use"))])


@router.get("", response_model=CashJournalResponse)
async def list_cash_journals(
    account_id: UUID = Query(...),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    period_id: UUID | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await read_journal(db, CashJournal, account_id, period_id, date_from, date_to)


@router.post("", response_model=CashJournalRow, status_code=201)
async def create_cash_journal(
    body: CashJournalCreate,
    period_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
) -> CashJournalRow:
    """Record a movement, optionally linked to a posted voucher."""
    row, = await write_journal(
        db, CashJournal, period_id, body.account_id, [body], opening_balance=body.opening_balance,
    )
    return row
