"""Fixed Assets routes (§3.11).

GET    /fixed-assets               — asset list
POST   /fixed-assets               — create asset
PUT    /fixed-assets/{id}          — update asset
POST   /fixed-assets/{id}/depreciate    — single depreciation
POST   /fixed-assets/depreciate-batch   — batch depreciation
POST   /fixed-assets/{id}/dispose       — dispose asset
GET    /fixed-assets/reports            — asset reports
"""

import uuid as _uuid
from calendar import monthrange
from datetime import date
from decimal import Decimal as D

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import exists, select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_permission
from app.models.user import User
from app.models.asset import FixedAsset, FixedAssetDepreciation, FixedAssetDisposal
from app.models.period import Period
from app.schemas.cashier import (
    AssetReportResponse,
    DepreciateBatchRequest,
    DepreciateRequest,
    DepreciateResponse,
    DisposeRequest,
    FixedAssetCreate,
    FixedAssetResponse,
    FixedAssetUpdate,
)
from app.schemas.common import PaginatedResponse
from app.services.asset_depreciation import (
    ChargeHistory, charge_histories, charge_summary, month_index, month_label,
    monthly_charge as _calc_monthly_depreciation, status_at,
)
from app.services.voucher_numbering import lock_period_for_write

router = APIRouter()


def _month_end(period: Period) -> date:
    return date(period.year, period.month, monthrange(period.year, period.month)[1])


async def _calendar_start(db: AsyncSession) -> int:
    return await db.scalar(select(func.min(Period.year * 12 + Period.month)))


def _needs_legacy_months(asset: FixedAsset) -> bool:
    # Older clients could confirm a straight-line opening by balance alone.
    # This remains exact only for a whole number of unrounded monthly charges.
    basis = asset.purchase_amount - asset.salvage_value
    if asset.depreciation_method != "straight" or basis <= 0:
        return True
    return bool(
        basis * 100 % asset.useful_life_months
        or asset.accumulated_depreciation % (basis / asset.useful_life_months)
    )


def _depreciation_status(
    asset: FixedAsset, period: Period, history: ChargeHistory, calendar_start: int,
    *, disposed_later: bool = False,
) -> str:
    target = month_index(period)
    if target in history.months:
        return "recorded"
    if period.status != "open":
        return "closed"
    if history.legacy_start and target < history.legacy_start:
        return "later_recorded"
    if month_index(asset.purchase_date) > target:
        return "before_purchase"
    if asset.status != "in_use" and not disposed_later:
        return "inactive"
    if asset.net_value <= asset.salvage_value:
        return "fully_depreciated"
    if not history.months and asset.accumulated_depreciation > 0:
        return "legacy_review"
    if history.elapsed >= asset.useful_life_months:
        return "expired_review"
    if history.next_due(asset.purchase_date, calendar_start) < target:
        return "earlier_missing"
    if history.latest_month > target:
        return "catch_up_review"
    if history.legacy_start and history.legacy_months is None and _needs_legacy_months(asset):
        return "legacy_review"
    return "available"


def _card_response(
    asset: FixedAsset, event: FixedAssetDisposal | None = None,
    *, end: date | None = None, future: D | None = None,
) -> FixedAssetResponse:
    card = FixedAssetResponse.model_validate(asset)
    card.accumulated_depreciation -= future or D("0")
    card.net_value = card.purchase_amount - card.accumulated_depreciation
    if event:
        if end and event.disposal_date > end:
            card.status = "in_use"
        else:
            card.disposal_date = event.disposal_date
            card.disposal_amount = event.disposal_amount
            card.disposal_period_id = event.period_id
    return card


async def _lock_card_periods(db: AsyncSession, purchase_date: date) -> bool:
    """A card affects all reports since purchase. Lock those months before the card."""
    statuses = await db.scalars(
        select(Period.status)
        .where(Period.year * 12 + Period.month >= purchase_date.year * 12 + purchase_date.month)
        .order_by(Period.year, Period.month)
        .with_for_update(read=True)
    )
    return "closed" in statuses


# ── List ────────────────────────────────────────────────────────


@router.get("", response_model=PaginatedResponse[FixedAssetResponse])
async def list_assets(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str = Query(None),
    dept_id: _uuid.UUID = Query(None),
    category: str = Query(None),
    period_id: _uuid.UUID | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("assets:manage")),
) -> PaginatedResponse[FixedAssetResponse]:
    """List fixed assets with optional filters."""
    period = await db.get(Period, period_id) if period_id else None
    if period_id and period is None:
        raise HTTPException(404, "会计期间不存在")
    end = _month_end(period) if period else None
    q = select(FixedAsset, FixedAssetDisposal).outerjoin(FixedAssetDisposal)
    if status:
        q = q.where((status_at(end) if end else FixedAsset.status) == status)
    if dept_id:
        q = q.where(FixedAsset.dept_id == dept_id)
    if category:
        q = q.where(FixedAsset.category == category)

    total = await db.scalar(select(func.count()).select_from(q.subquery())) or 0
    if period:
        charges = charge_summary(period)
        q = q.outerjoin(charges, charges.c.asset_id == FixedAsset.id).add_columns(charges.c.future)
    rows = (await db.execute(
        q.order_by(FixedAsset.code).offset((page - 1) * page_size).limit(page_size)
    )).all()
    history = await charge_histories(db, period, [row[0].id for row in rows]) if period else {}
    calendar_start = await _calendar_start(db) if period else None
    cards = []
    for row in rows:
        item, event = row[:2]
        card = _card_response(item, event, end=end, future=row[2] if period else None)
        if period:
            tracked = history.get(item.id, ChargeHistory())
            card.depreciation_status = _depreciation_status(
                item, period, tracked, calendar_start, disposed_later=bool(event and event.disposal_date > end),
            )
            if card.depreciation_status == "earlier_missing":
                card.missing_depreciation_month = month_label(tracked.next_due(item.purchase_date, calendar_start))
        cards.append(card)

    return PaginatedResponse(
        items=cards,
        total=total,
        page=page,
        page_size=page_size,
        pages=((total + page_size - 1) // page_size) if total > 0 else 0,
    )


# ── Create ──────────────────────────────────────────────────────


@router.post("", response_model=FixedAssetResponse, status_code=201)
async def create_asset(
    body: FixedAssetCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("assets:manage")),
) -> FixedAssetResponse:
    """Create a new fixed asset card with initial depreciation calculation."""
    if body.salvage_value > body.purchase_amount:
        raise HTTPException(400, "残值不能超过原值")
    if await _lock_card_periods(db, body.purchase_date):
        raise HTTPException(409, "购置月份或后续期间已结账，不能补录资产卡片")

    # Check code uniqueness
    existing = await db.execute(
        select(FixedAsset).where(FixedAsset.code == body.code)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(409, f"资产编码 {body.code} 已存在")

    # Calculate initial depreciation
    monthly = _calc_monthly_depreciation(
        body.purchase_amount,
        body.salvage_value,
        body.useful_life_months,
        body.depreciation_method,
    )
    net_value = body.purchase_amount

    asset = FixedAsset(
        code=body.code,
        name=body.name,
        category=body.category,
        purchase_date=body.purchase_date,
        purchase_amount=body.purchase_amount,
        salvage_value=body.salvage_value,
        useful_life_months=body.useful_life_months,
        depreciation_method=body.depreciation_method,
        monthly_depreciation=monthly,
        accumulated_depreciation=D("0"),
        net_value=net_value,
        status="in_use",
        dept_id=body.dept_id,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)

    return FixedAssetResponse.model_validate(asset)


# ── Update ──────────────────────────────────────────────────────


@router.put("/{asset_id}", response_model=FixedAssetResponse)
async def update_asset(
    asset_id: _uuid.UUID,
    body: FixedAssetUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("assets:manage")),
) -> FixedAssetResponse:
    """Update a fixed asset card."""
    purchase_date = await db.scalar(select(FixedAsset.purchase_date).where(FixedAsset.id == asset_id))
    if purchase_date is None:
        raise HTTPException(404, "资产不存在")
    closed = await _lock_card_periods(db, purchase_date)
    asset = await db.scalar(
        select(FixedAsset).where(FixedAsset.id == asset_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if not asset:
        raise HTTPException(404, "资产不存在")
    updates = {
        k: v for k, v in body.model_dump(exclude_unset=True).items() if v != getattr(asset, k)
    }
    if "status" in updates or asset.status != "in_use":
        raise HTTPException(409, "不能直接变更资产状态或修改已处置资产，请使用处置流程")
    if "purchase_date" in updates:
        raise HTTPException(409, "不能直接修改购置日期")
    if any(v is None for k, v in updates.items() if k != "dept_id"):
        raise HTTPException(422, "资产卡片必填字段不能为空")

    basis = {"purchase_amount", "salvage_value", "useful_life_months", "depreciation_method"}
    if updates.keys() & (basis | {"category"}):
        if closed or asset.accumulated_depreciation or await db.scalar(
            select(FixedAssetDepreciation.id).where(FixedAssetDepreciation.asset_id == asset.id).limit(1)
        ):
            raise HTTPException(409, "已有折旧或已结账期间，不能直接修改资产类别、金额或折旧参数")
    if "code" in updates and await db.scalar(
        select(FixedAsset.id).where(FixedAsset.code == body.code, FixedAsset.id != asset_id)
    ):
        raise HTTPException(409, f"资产编码 {body.code} 已存在")

    for key, value in updates.items():
        setattr(asset, key, value)
    if updates.keys() & basis:
        if asset.salvage_value > asset.purchase_amount:
            raise HTTPException(400, "残值不能超过原值")
        asset.net_value = asset.purchase_amount - asset.accumulated_depreciation
        asset.monthly_depreciation = _calc_monthly_depreciation(
            asset.purchase_amount, asset.salvage_value, asset.useful_life_months,
            asset.depreciation_method, asset.accumulated_depreciation,
        )

    await db.flush()
    return _card_response(asset)


# ── Depreciation ────────────────────────────────────────────────


async def _depreciate(
    db: AsyncSession, period_id: _uuid.UUID, user_id: _uuid.UUID,
    asset_id: _uuid.UUID | None = None, confirmed_balance: D | None = None,
    confirmed_months: int | None = None, confirm_catch_up: bool = False,
) -> list[DepreciateResponse]:
    """Lock the period first, then cards in a stable order across concurrent batches."""
    period = await db.scalar(
        select(Period).where(Period.id == period_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if period is None:
        raise HTTPException(404, "会计期间不存在")
    if period.status != "open":
        raise HTTPException(409, "会计期间已结账，无法计提折旧")

    # A backfill also changes later cumulative balances. Take calendar locks
    # in the same order as close, then recheck charges under the asset lock.
    later = Period.year * 12 + Period.month > month_index(period)
    later_statuses = await db.scalars(
        select(Period.status).where(later).order_by(Period.year, Period.month)
        .with_for_update(read=True)
    )
    if "closed" in later_statuses:
        raise HTTPException(409, "后续期间已结账，不能修改历史折旧")
    batch = asset_id is None
    disposed_later = exists().where(
        FixedAssetDisposal.asset_id == FixedAsset.id,
        FixedAssetDisposal.disposal_date > _month_end(period),
    )
    cards = select(FixedAsset).where(
        or_(FixedAsset.status == "in_use", disposed_later) if batch else FixedAsset.id == asset_id
    )
    assets = (await db.scalars(
        cards.order_by(FixedAsset.id).with_for_update().execution_options(populate_existing=True)
    )).all()
    if not batch and not assets:
        raise HTTPException(404, "资产不存在")

    # Read history only after waiting for any previous charge to commit.
    histories = await charge_histories(db, period, None if batch else [asset_id])
    calendar_start = await _calendar_start(db)
    disposed_ids = [a.id for a in assets if a.status == "disposed"]
    later_disposals = set(await db.scalars(
        select(FixedAssetDisposal.asset_id).where(
            FixedAssetDisposal.asset_id.in_(disposed_ids),
            FixedAssetDisposal.disposal_date > _month_end(period),
        )
    )) if disposed_ids else set()
    responses: list[DepreciateResponse] = []
    for asset in assets:
        history = histories.get(asset.id, ChargeHistory())
        status = _depreciation_status(
            asset, period, history, calendar_start, disposed_later=asset.id in later_disposals,
        )
        if status == "earlier_missing":
            due = month_label(history.next_due(asset.purchase_date, calendar_start))
            raise HTTPException(409, f"资产 {asset.code} 缺少 {due} 折旧，请先按月补提。已结期间需先反结账")
        if status == "expired_review":
            raise HTTPException(409, f"资产 {asset.code} 已到使用期限仍有余额，请核对历史折旧")
        if status == "catch_up_review" and not confirm_catch_up:
            raise HTTPException(409, f"资产 {asset.code} 后续期间已有折旧，请单独核对并确认补提")
        if confirm_catch_up and status != "catch_up_review":
            raise HTTPException(409, "折旧记录已变更，请刷新后重新核对")
        if batch and status != "available":
            continue
        if status == "recorded":
            raise HTTPException(409, "该资产本期已计提折旧")
        if status == "later_recorded":
            raise HTTPException(409, "该资产在后续期间已有折旧记录，不可倒序计提")
        if status == "before_purchase":
            raise HTTPException(400, "计提期间早于资产购置月份")
        if status == "inactive":
            raise HTTPException(400, "该资产不在使用中，无法折旧")
        if status == "fully_depreciated":
            raise HTTPException(400, "资产净值已等于或低于残值，无需折旧")

        if status == "legacy_review":
            if confirmed_balance != asset.accumulated_depreciation:
                raise HTTPException(409, "旧卡片缺少分期记录，请先核对累计折旧并确认本期尚未计提")
            if _needs_legacy_months(asset) and confirmed_months is None:
                raise HTTPException(409, "请核对旧卡片的历史已计提月数")
            if confirmed_months is not None and confirmed_months <= len(history.months):
                raise HTTPException(400, "已计提总月数须包含旧卡片期初和已记录月份")
            if confirmed_months is not None and confirmed_months >= asset.useful_life_months:
                raise HTTPException(400, "已计提月数应小于使用月数")
            if history.months and confirmed_months is not None:
                # A pre-upgrade accelerated card could lack its opening term.
                # Record the verified offset here, preserving prior rows.
                confirmed_months -= len(history.months)
                confirmed_balance = None
        elif confirmed_balance is not None or confirmed_months is not None:
            raise HTTPException(409, "卡片已有分期记录或无历史折旧，请刷新后重试")

        # Preserve later recorded amounts on an explicitly confirmed backfill.
        # Their running balances change only in the locked, open periods.
        elapsed = history.elapsed + (confirmed_months or 0)
        prior = sum(m < month_index(period) for m in history.months)
        sequence = prior + (history.legacy_months or confirmed_months or 0) + 1
        before = asset.accumulated_depreciation - history.future
        remaining = asset.purchase_amount - asset.accumulated_depreciation - asset.salvage_value
        amount = _calc_monthly_depreciation(
            asset.purchase_amount, asset.salvage_value, asset.useful_life_months,
            asset.depreciation_method, before, sequence,
        )
        if elapsed + 1 == asset.useful_life_months:
            amount = remaining
        amount = min(amount, remaining)
        if amount <= 0:
            raise HTTPException(409, "折旧余额与历史不一致，请核对资产卡片")

        asset.accumulated_depreciation += amount
        asset.net_value = asset.purchase_amount - asset.accumulated_depreciation
        if confirm_catch_up:
            subsequent = await db.scalars(
                select(FixedAssetDepreciation)
                .join(Period, Period.id == FixedAssetDepreciation.period_id)
                .where(FixedAssetDepreciation.asset_id == asset.id, later)
                .order_by(Period.year, Period.month)
            )
            for entry in subsequent:
                entry.accumulated_depreciation += amount
                entry.net_value -= amount
        else:
            asset.monthly_depreciation = amount
        accumulated = before + amount
        net = asset.purchase_amount - accumulated
        db.add(FixedAssetDepreciation(
            asset_id=asset.id, period_id=period.id, amount=amount,
            accumulated_depreciation=accumulated, net_value=net,
            recorded_by=user_id, confirmed_legacy_accumulated=confirmed_balance,
            confirmed_legacy_months=confirmed_months,
        ))
        responses.append(DepreciateResponse(
            asset_id=asset.id, asset_name=asset.name, monthly_depreciation=amount,
            accumulated_depreciation=accumulated, net_value=net,
        ))

    # The card and its charge commit together via get_db.
    await db.flush()
    return responses


@router.post("/{asset_id}/depreciate", response_model=DepreciateResponse)
async def depreciate_asset(
    asset_id: _uuid.UUID,
    body: DepreciateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("assets:manage")),
) -> DepreciateResponse:
    """Depreciate a single asset for one open period."""
    results = await _depreciate(
        db, body.period_id, current_user.id, asset_id,
        body.confirmed_legacy_accumulated, body.confirmed_legacy_months, body.confirm_catch_up,
    )
    return results[0]


@router.post("/depreciate-batch", response_model=list[DepreciateResponse])
async def depreciate_batch(
    body: DepreciateBatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("assets:manage")),
) -> list[DepreciateResponse]:
    """Return only newly charged cards. Legacy balances require individual review."""
    return await _depreciate(db, body.period_id, current_user.id)


# ── Dispose ─────────────────────────────────────────────────────


@router.post("/{asset_id}/dispose", response_model=FixedAssetResponse)
async def dispose_asset(
    asset_id: _uuid.UUID,
    body: DisposeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("assets:manage")),
) -> FixedAssetResponse:
    """Dispose (retire/sell) a fixed asset."""
    period = await lock_period_for_write(db, body.period_id)
    if period is None:
        raise HTTPException(404, "会计期间不存在")
    if period.status != "open":
        raise HTTPException(409, "会计期间已结账，不能处置资产")
    if (body.disposal_date.year, body.disposal_date.month) != (period.year, period.month):
        raise HTTPException(400, "处置日期不在所选期间")
    asset = await db.scalar(
        select(FixedAsset).where(FixedAsset.id == asset_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if not asset:
        raise HTTPException(404, "资产不存在")
    if asset.status != "in_use":
        raise HTTPException(409, "该资产已处置或已清理")
    if body.disposal_date < asset.purchase_date:
        raise HTTPException(400, "处置日期早于购置日期")
    history = (await charge_histories(db, period, [asset.id])).get(asset.id)
    if history and history.latest_month > period.year * 12 + period.month:
        raise HTTPException(409, "后续期间已有折旧，不能倒序处置")

    event = FixedAssetDisposal(
        asset_id=asset.id, period_id=period.id, disposal_date=body.disposal_date,
        disposal_amount=body.disposal_amount, recorded_by=current_user.id,
    )
    db.add(event)
    asset.status = "disposed"
    await db.flush()
    return _card_response(asset, event)


# ── Reports ─────────────────────────────────────────────────────


@router.get("/reports", response_model=AssetReportResponse)
async def asset_reports(
    period_id: _uuid.UUID = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("assets:manage")),
) -> AssetReportResponse:
    """Generate fixed asset summary report."""
    from collections import defaultdict

    # Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(404, "会计期间不存在")

    # The card holds today's balance. Remove only documented later charges;
    # a legacy opening balance cannot be allocated to individual past months.
    history = charge_summary(period)
    end = _month_end(period)
    assets = (await db.execute(
        select(
            FixedAsset, history.c.asset_id, history.c.future, history.c.legacy,
            status_at(end), FixedAssetDisposal.disposal_date,
        )
        .outerjoin(history, FixedAsset.id == history.c.asset_id)
        .outerjoin(FixedAssetDisposal, FixedAsset.id == FixedAssetDisposal.asset_id)
        .where(FixedAsset.purchase_date <= end)
        .order_by(FixedAsset.id)
    )).all()

    total_original = total_depr = total_net = D("0")
    legacy_count = undated_count = 0
    by_cat: dict[str, dict] = defaultdict(lambda: {
        "category": "", "count": 0, "original": D("0"),
        "depreciation": D("0"), "net": D("0"),
    })
    by_stat: dict[str, dict] = defaultdict(lambda: {
        "status": "", "count": 0, "net_value": D("0"),
    })
    for a, tracked_id, future, legacy, status, disposed_on in assets:
        if status in ("disposed", "cleared") and disposed_on is None:
            undated_count += 1
        if legacy is not None or (tracked_id is None and a.accumulated_depreciation > 0):
            legacy_count += 1
        depreciation = a.accumulated_depreciation - (future or D("0"))
        net = a.purchase_amount - depreciation
        total_original += a.purchase_amount
        total_depr += depreciation
        total_net += net
        c = by_cat[a.category]
        c["category"] = a.category
        c["count"] += 1
        c["original"] += a.purchase_amount
        c["depreciation"] += depreciation
        c["net"] += net
        s = by_stat[status]
        s["status"] = status
        s["count"] += 1
        s["net_value"] += net

    return AssetReportResponse(
        period={"year": period.year, "month": period.month},
        total_assets=len(assets),
        total_original_value=total_original,
        total_accumulated_depreciation=total_depr,
        total_net_value=total_net,
        legacy_balance_count=legacy_count,
        undated_disposal_count=undated_count,
        by_category=[
            {k: str(v) if isinstance(v, D) else v for k, v in c.items()}
            for c in by_cat.values()
        ],
        by_status=[
            {k: str(v) if isinstance(v, D) else v for k, v in s.items()}
            for s in by_stat.values()
        ],
    )
