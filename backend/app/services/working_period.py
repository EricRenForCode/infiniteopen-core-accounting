"""Default work month shared by the calendar and dashboard."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.period import Period


async def default_period(db: AsyncSession) -> Period | None:
    """Start with the earliest open period, or show the latest closed period."""
    period = await db.scalar(
        select(Period).where(Period.status == "open")
        .order_by(Period.year, Period.month).limit(1)
    )
    if period is not None:
        return period
    return await db.scalar(
        select(Period).order_by(Period.year.desc(), Period.month.desc()).limit(1)
    )


def period_metadata(period: Period, first_open: Period | None) -> dict:
    """Identify *this report's* provisional amounts, even for a direct link."""
    pending = (
        period.status == "open" and first_open is not None
        and (first_open.year, first_open.month) < (period.year, period.month)
    )
    info = {"year": period.year, "month": period.month, "provisional": pending}
    if pending:
        info["pending_close"] = {"year": first_open.year, "month": first_open.month}
        info["warning"] = (
            f"暂定报表 · {first_open.year}年{first_open.month}月未结账，"
            "期初及期末余额可能变化，请在前期结账后重新生成"
        )
    return info


async def report_period(db: AsyncSession, period: Period) -> dict:
    first_open = await default_period(db) if period.status == "open" else None
    return period_metadata(period, first_open)
