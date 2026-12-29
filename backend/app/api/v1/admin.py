"""System administration routes (§3.13).

GET/POST      /admin/users         — list/create users
PUT/DELETE    /admin/users/{id}    — update/delete user
GET/POST      /admin/roles         — list/create roles
GET           /admin/audit-logs    — view audit trail
POST          /admin/backup        — manual backup
GET           /admin/backups       — list backups
GET           /admin/params        — system parameters
PUT           /admin/params        — update parameters
"""

import math
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.security import get_current_user, get_user_permissions, hash_password, require_permission, require_role
from app.models.audit import AuditLog
from app.services.web_backups import archive_path, create_archive, list_archives
from app.models.system_param import SystemParam
from app.models.user import Role, User
from app.models.voucher import Voucher
from app.schemas.common import PaginatedResponse
from app.schemas.period import (
    AuditLogFilter,
    AuditLogResponse,
    BackupResponse,
    RoleCreate,
    RoleSchema,
    RoleUpdate,
    SystemParams,
    UserCreate,
    UserResponse,
    UserUpdate,
)

router = APIRouter()


# ── User Management ───────────────────────────────────────────


@router.get("/users", response_model=PaginatedResponse[UserResponse])
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    is_enabled: Optional[bool] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:users")),
) -> PaginatedResponse[UserResponse]:
    """List all users (admin only)."""
    query = (
        select(User)
        .options(selectinload(User.role))
        .order_by(User.created_at.desc())
    )

    if is_enabled is not None:
        query = query.where(User.is_enabled == is_enabled)

    count_query = select(func.count()).select_from(User)
    if is_enabled is not None:
        count_query = count_query.where(User.is_enabled == is_enabled)

    total_result = await db.execute(count_query)
    total: int = total_result.scalar_one()

    query = query.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(query)
    users = result.scalars().all()

    items = [
        UserResponse(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            role_id=u.role_id,
            role_name=u.role.name if u.role else None,
            is_enabled=u.is_enabled,
            last_login_at=u.last_login_at,
            created_at=u.created_at,
            updated_at=u.updated_at,
        )
        for u in users
    ]

    return PaginatedResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=math.ceil(total / page_size) if total > 0 else 1,
    )


def _user_to_response(u: User) -> UserResponse:
    return UserResponse(
        id=u.id,
        username=u.username,
        display_name=u.display_name,
        role_id=u.role_id,
        role_name=u.role.name if u.role else None,
        is_enabled=u.is_enabled,
        last_login_at=u.last_login_at,
        created_at=u.created_at,
        updated_at=u.updated_at,
    )


@router.post("/users", response_model=UserResponse, status_code=201)
async def create_user(
    body: UserCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:users")),
) -> UserResponse:
    """Create a new user (admin only).

    Hashes password with bcrypt, assigns role.
    """
    # 1. Check username uniqueness
    existing = await db.execute(select(User).where(User.username == body.username))
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"用户名 '{body.username}' 已存在",
        )

    # 2. Verify role_id exists
    role_result = await db.execute(select(Role).where(Role.id == body.role_id))
    role = role_result.scalar_one_or_none()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"角色不存在",
        )

    # 3. Hash password and create user
    user = User(
        username=body.username,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        role_id=body.role_id,
        is_enabled=body.is_enabled,
    )
    db.add(user)
    await db.flush()

    # Reload with role relationship
    result = await db.execute(
        select(User).options(selectinload(User.role)).where(User.id == user.id)
    )
    user = result.scalar_one()

    return _user_to_response(user)


async def _change_user_access(
    db: AsyncSession, actor_id: UUID, user_id: UUID, *,
    enabled: bool | None = None, role_id: UUID | None = None,
) -> User:
    # Serialize changes to different administrators as well as concurrent
    # deactivation and draft creation. Always acquire user locks in ID order.
    locked = (await db.scalars(
        select(User).options(selectinload(User.role))
        .where(or_(User.id.in_([actor_id, user_id]), User.role.has(Role.name == "admin")))
        .order_by(User.id).with_for_update().execution_options(populate_existing=True)
    )).all()
    users = {u.id: u for u in locked}
    actor = users.get(actor_id)
    if not actor or not actor.is_enabled or "admin:users" not in get_user_permissions(actor):
        raise HTTPException(403, "用户管理权限已变更，请重新登录")
    user = users.get(user_id)
    if not user:
        raise HTTPException(404, "用户不存在")

    was_admin = user.is_enabled and user.role.name == "admin"
    disabling = user.is_enabled and enabled is False
    was_maker = user.is_enabled and "voucher:create" in get_user_permissions(user)
    if role_id is not None and role_id != user.role_id:
        role = await db.get(Role, role_id)
        if not role:
            raise HTTPException(404, "角色不存在")
        user.role = role
    if enabled is not None:
        user.is_enabled = enabled

    if was_admin and not any(
        u.is_enabled and u.role.name == "admin" and "admin:users" in get_user_permissions(u)
        for u in locked
    ):
        raise HTTPException(409, "必须保留至少一名启用的管理员，请先设置其他管理员")

    # A submitted or audited voucher can still be returned to its maker.
    if disabling or (was_maker and "voucher:create" not in get_user_permissions(user)):
        with db.no_autoflush:
            pending = await db.scalar(
                select(Voucher.voucher_no).where(
                    Voucher.creator_id == user_id, Voucher.deleted_at.is_(None),
                    Voucher.status.in_(("draft", "rejected", "submitted", "audited")),
                ).order_by(Voucher.date, Voucher.voucher_no).limit(1)
            )
        if pending is not None:
            raise HTTPException(
                409, f"该用户还有未记账凭证（{pending}），请先完成记账或由制单人清理草稿、退回单，再停用或变更权限",
            )
    return user


@router.put("/users/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: UUID,
    body: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:users")),
) -> UserResponse:
    """Update user details (admin only)."""
    user = await _change_user_access(
        db, current_user.id, user_id, enabled=body.is_enabled, role_id=body.role_id,
    )

    if body.display_name is not None:
        user.display_name = body.display_name
    if body.password is not None:
        user.password_hash = hash_password(body.password)

    await db.flush()

    # Reload with role relationship
    result = await db.execute(
        select(User).options(selectinload(User.role)).where(User.id == user.id)
    )
    user = result.scalar_one()

    return _user_to_response(user)


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:users")),
) -> dict:
    """Soft-delete or fully delete a user (admin only).

    Cannot delete self.
    """
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能删除自己的账号",
        )

    await _change_user_access(db, current_user.id, user_id, enabled=False)
    await db.flush()

    return {"message": "用户已删除"}


# ── Role Management ───────────────────────────────────────────


@router.get("/roles", response_model=list[RoleSchema])
async def list_roles(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:roles")),
) -> list[RoleSchema]:
    """List all roles with permissions."""
    result = await db.execute(select(Role).order_by(Role.name))
    roles = result.scalars().all()

    return [
        RoleSchema(
            id=r.id,
            name=r.name,
            permissions=r.permissions or {},
        )
        for r in roles
    ]


@router.post("/roles", response_model=RoleSchema, status_code=201)
async def create_role(
    body: RoleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:roles")),
) -> RoleSchema:
    """Create a new role with permission map."""
    # Check name uniqueness
    existing = await db.execute(select(Role).where(Role.name == body.name))
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"角色名称 '{body.name}' 已存在",
        )

    role = Role(
        name=body.name,
        permissions=body.permissions,
    )
    db.add(role)
    await db.flush()

    return RoleSchema(
        id=role.id,
        name=role.name,
        permissions=role.permissions or {},
    )


# ── Audit Logs ────────────────────────────────────────────────


@router.get("/audit-logs", response_model=PaginatedResponse[AuditLogResponse])
async def list_audit_logs(
    filters: AuditLogFilter = Depends(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:audit-log")),
) -> PaginatedResponse[AuditLogResponse]:
    """View audit trail with filters: user_id, action, resource_type, date range."""
    query = select(AuditLog)
    count_q = select(func.count(AuditLog.id))

    if filters.user_id:
        query = query.where(AuditLog.user_id == filters.user_id)
        count_q = count_q.where(AuditLog.user_id == filters.user_id)
    if filters.action:
        query = query.where(AuditLog.action == filters.action)
        count_q = count_q.where(AuditLog.action == filters.action)
    if filters.resource_type:
        query = query.where(AuditLog.resource_type == filters.resource_type)
        count_q = count_q.where(AuditLog.resource_type == filters.resource_type)
    if filters.date_from:
        query = query.where(AuditLog.created_at >= filters.date_from)
        count_q = count_q.where(AuditLog.created_at >= filters.date_from)
    if filters.date_to:
        query = query.where(AuditLog.created_at <= filters.date_to)
        count_q = count_q.where(AuditLog.created_at <= filters.date_to)

    # Total count
    total_result = await db.execute(count_q)
    total: int = total_result.scalar_one()

    # Paginated results — newest first
    offset = (filters.page - 1) * filters.page_size
    query = (
        query
        .order_by(AuditLog.created_at.desc())
        .offset(offset)
        .limit(filters.page_size)
    )
    result = await db.execute(query)
    logs = result.scalars().all()

    # Resolve usernames in a single batch query
    user_ids = list({log.user_id for log in logs if log.user_id})
    username_map: dict = {}
    if user_ids:
        user_result = await db.execute(
            select(User.id, User.username).where(User.id.in_(user_ids))
        )
        username_map = {row.id: row.username for row in user_result.all()}

    items = [
        AuditLogResponse(
            id=log.id,
            user_id=log.user_id,
            username=username_map.get(log.user_id),
            action=log.action,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            old_values=log.old_values,
            new_values=log.new_values,
            ip_address=str(log.ip_address) if log.ip_address else None,
            created_at=log.created_at,
        )
        for log in logs
    ]

    return PaginatedResponse(
        items=items,
        total=total,
        page=filters.page,
        page_size=filters.page_size,
        pages=math.ceil(total / filters.page_size) if total > 0 else 1,
    )


# ── Backup Management ─────────────────────────────────────────


async def _backup_user(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:backup")),
) -> User:
    # Check the current grant as well as the permission issued at login.
    await db.refresh(user, attribute_names=["role"])
    if "admin:backup" not in get_user_permissions(user):
        raise HTTPException(403, "当前账号没有数据备份权限")
    return user


@router.post("/backup", response_model=BackupResponse, status_code=201)
async def create_backup(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(_backup_user),
) -> BackupResponse:
    item = await create_archive(db)
    db.add(AuditLog(user_id=current_user.id, action="BACKUP", resource_type="backup",
                    ip_address=db.info.get("audit_client_ip"), resource_id=UUID(item.id), new_values={"size_bytes": item.size_bytes}))
    await db.commit()
    return item


@router.get("/backups", response_model=list[BackupResponse])
def list_backups(
    _: User = Depends(_backup_user),
) -> list[BackupResponse]:
    return list_archives()


@router.get("/backups/{backup_id}/download")
async def download_backup(
    backup_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(_backup_user),
) -> FileResponse:
    path = archive_path(backup_id)
    db.add(AuditLog(user_id=current_user.id, action="DOWNLOAD", resource_type="backup", ip_address=db.info.get("audit_client_ip"), resource_id=backup_id))
    await db.commit()
    return FileResponse(path, filename=path.name, media_type="application/zip",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


# ── System Parameters ─────────────────────────────────────────


@router.get("/params", response_model=SystemParams)
async def get_params(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SystemParams:
    """Get system parameters (company name, base currency, etc.)."""
    result = await db.execute(select(SystemParam).order_by(SystemParam.key))
    rows = result.scalars().all()
    params = {row.key: row.value for row in rows}
    return SystemParams(params=params)


@router.put("/params", response_model=SystemParams)
async def update_params(
    body: SystemParams,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("admin:users")),
) -> SystemParams:
    """Update system parameters — upserts each key-value pair."""
    if not body.params:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="params 不能为空",
        )

    result = await db.execute(select(SystemParam))
    existing = {row.key: row for row in result.scalars().all()}

    for key, value in body.params.items():
        if key in existing:
            existing[key].value = value
        else:
            db.add(SystemParam(key=key, value=value))

    await db.flush()

    # Return all params after upsert
    result = await db.execute(select(SystemParam).order_by(SystemParam.key))
    rows = result.scalars().all()
    return SystemParams(params={row.key: row.value for row in rows})
