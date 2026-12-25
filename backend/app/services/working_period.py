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
