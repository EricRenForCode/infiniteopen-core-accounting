"""Bank statement routes (§3.10)."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_permission
from app.models.cashier import BankJournal
from app.models.user import User
from app.schemas.cashier import BankJournalImportRequest, BankJournalImportResponse, BankJournalResponse
from app.services.bank_reconciliation import register_import_links
from app.services.journals import read_journal, write_journal

router = APIRouter(dependencies=[Depends(get_current_user), Depends(require_permission("cashier:use"))])


@router.get("", response_model=BankJournalResponse)
async def list_bank_journals(
    account_id: UUID = Query(...),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    period_id: UUID | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await read_journal(db, BankJournal, account_id, period_id, date_from, date_to)


@router.post("/import", response_model=BankJournalImportResponse)
async def import_bank_journals(
    body: BankJournalImportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BankJournalImportResponse:
    """Import one statement atomically, with or without links to posted vouchers."""
    rows = await write_journal(
        db, BankJournal, body.period_id, body.account_id, body.rows, opening_balance=body.opening_balance,
    )
    if any(row.voucher_id for row in rows):
        await register_import_links(
            db, body.period_id, body.account_id, current_user, imported_ids={row.id for row in rows},
        )
    return BankJournalImportResponse(imported=len(rows))
