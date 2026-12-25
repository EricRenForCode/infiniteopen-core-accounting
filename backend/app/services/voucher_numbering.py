"""Month-local voucher serials for all automatic voucher writers."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import BigInteger, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.period import Period
from app.models.system_param import SystemParam
from app.models.voucher import Voucher


MAX_VOUCHER_NO_LENGTH = 20


async def lock_period_for_write(db: AsyncSession, period_id: UUID) -> Period | None:
    """Acquire before validation, then recheck the returned period's current status."""
    return await db.scalar(
        select(Period).where(Period.id == period_id)
        .with_for_update().execution_options(populate_existing=True)
    )


async def _next_number(db: AsyncSession, period: Period) -> str:
    configured = await db.scalar(select(SystemParam.value).where(SystemParam.key == "voucher_no_prefix"))
    prefix = (configured or "").strip() or "JZ"
    stem = f"{prefix}-{period.year}-{period.month:02d}-"

    # voucher_no is globally unique. A manual import in any month can occupy
    # this namespace. Soft-deleted numbers also remain permanently reserved.
    # Exact substring comparison treats '%' and '_' literally. Match only the
    # entire ASCII decimal suffix before casting (up to 10 digits in VARCHAR(20)).
    suffix = func.substr(Voucher.voucher_no, len(stem) + 1)
    last = await db.scalar(
        select(func.max(cast(suffix, BigInteger))).where(
            func.substr(Voucher.voucher_no, 1, len(stem)) == stem,
            suffix.regexp_match("^[0-9]+$"),
        )
    )
    number = f"{stem}{(last or 0) + 1:03d}"
    if len(number) > MAX_VOUCHER_NO_LENGTH:
        raise HTTPException(status_code=409, detail="下一凭证号超过 20 个字符，请缩短凭证号前缀")
    return number


async def save_numbered_voucher(db: AsyncSession, period: Period, voucher: Voucher) -> None:
    """Insert under the caller's period lock, without releasing it before commit."""
    if period.status != "open" or period.id != voucher.period_id:
        raise HTTPException(status_code=409, detail="请在已打开的会计期间内生成凭证")
    voucher.voucher_no = await _next_number(db, period)
    db.add(voucher)
    try:
        await db.flush()
    except IntegrityError as exc:
        # A concurrent import under another period lock can claim this exact
        # number. Abort this transaction; a retry will see the committed number.
        if (
            getattr(exc.orig, "sqlstate", None) == "23505"
            or getattr(exc.orig, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_UNIQUE"
        ):
            raise HTTPException(status_code=409, detail="凭证号已被占用，请重新生成") from exc
        raise
