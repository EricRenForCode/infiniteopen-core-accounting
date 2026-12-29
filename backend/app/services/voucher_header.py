"""Keep the print header from the voucher's review cycle."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_param import SystemParam
from app.models.voucher import Voucher


async def print_header(db: AsyncSession, voucher: Voucher) -> tuple[str | None, str]:
    # A blank company is a valid historical value. The currency always has a default.
    if voucher.currency_snapshot is not None:
        return voucher.company_name_snapshot, voucher.currency_snapshot
    settings = dict((await db.execute(
        select(SystemParam.key, SystemParam.value)
        .where(SystemParam.key.in_(("company_name", "base_currency")))
        .execution_options(autoflush=False)  # Keep the submission and header in the same flush.
    )).all())
    return settings.get("company_name") or None, settings.get("base_currency") or "CNY"


async def freeze_print_header(db: AsyncSession, voucher: Voucher) -> None:
    voucher.company_name_snapshot, voucher.currency_snapshot = await print_header(db, voucher)
