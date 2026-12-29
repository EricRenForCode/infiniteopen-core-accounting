"""Authentication & Authorization — JWT, password hashing, RBAC, refresh tokens.

Implements:
- JWT create_access_token / create_refresh_token / decode_token
- bcrypt password hashing (cost factor 12)
- get_current_user — FastAPI dependency from Bearer token
- require_role(role_name) — dependency factory
- require_permission(perm) — dependency factory
- 23-permission RBAC matrix (§2.10)
- Refresh token rotation (hash storage, revoke-on-use)
"""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, NamedTuple, Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import Settings
from app.core.audit import bind_audit_actor
from app.core.database import get_db
from app.core.errors import AppException
from app.models.user import RefreshToken, User

__all__ = [
    "create_access_token",
    "create_refresh_token",
    "decode_token",
    "verify_token",
    "hash_password",
    "verify_password",
    "get_current_user",
    "access_identity",
    "SessionIdentity",
    "session_identity",
    "session_user",
    "require_active_session",
    "get_user_permissions",
    "require_role",
    "require_permission",
    "store_refresh_token",
    "revoke_refresh_token",
    "rotate_refresh_token",
    "ROLE_PERMISSIONS",
]

# ── Password Hashing ──────────────────────────────────────────

pwd_context = CryptContext(schemes=["bcrypt"], bcrypt__rounds=12)


def hash_password(password: str) -> str:
    """Hash a plaintext password with bcrypt (cost factor 12)."""
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a bcrypt hash."""
    return pwd_context.verify(plain, hashed)


# ── JWT ───────────────────────────────────────────────────────

settings = Settings()
security_scheme = HTTPBearer()


def create_access_token(
    user_id: str,
    username: str,
    role: str,
    permissions: list[str],
    expires_delta: Optional[timedelta] = None,
    *,
    auth_version: int = 1,
) -> str:
    """Create a short-lived access JWT.

    Role and permissions are legacy display claims only. Never authorize from them.
    """
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    payload = {
        "sub": user_id,
        "auth_version": auth_version,
        "username": username,
        "role": role,
        "permissions": permissions,
        "type": "access",
        "exp": expire,
        "iat": now,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(
    user_id: str,
    username: str,
    expires_delta: Optional[timedelta] = None,
    *,
    auth_version: int = 1,
) -> str:
    """Create a long-lived refresh JWT.

    A refresh token belongs to one user and one authorization version.
    """
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))
    payload = {
        "sub": user_id,
        "auth_version": auth_version,
        "username": username,
        "type": "refresh",
        "exp": expire,
        "iat": now,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT. Raises JWTError on failure."""
    return jwt.decode(
        token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM]
    )


def verify_token(token: str) -> Optional[dict[str, Any]]:
    """Verify a JWT and return payload, or None if invalid/expired."""
    try:
        payload = decode_token(token)
        if payload.get("type") == "access":
            return payload
        return None
    except JWTError:
        return None


# ── get_current_user ──────────────────────────────────────────


class OAuth2PasswordBearerCookie(HTTPBearer):
    """Overridden to also accept token from cookies (optional)."""

    async def __call__(self, request: Request) -> Optional[HTTPAuthorizationCredentials]:
        # Try Bearer header first
        try:
            return await super().__call__(request)
        except HTTPException:
            # Fallback: check cookie
            token = request.cookies.get("access_token")
            if token:
                return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
            raise


auth_scheme = OAuth2PasswordBearerCookie()


class SessionIdentity(NamedTuple):
    user_id: uuid.UUID
    auth_version: int


def _revoked() -> AppException:
    return AppException(401, "SESSION_REVOKED", "您的账户权限已变更，请重新登录")


def session_identity(payload: dict[str, Any]) -> SessionIdentity:
    version = payload.get("auth_version")
    if type(version) is not int or version < 1:
        raise _revoked()
    try:
        return SessionIdentity(uuid.UUID(payload["sub"]), version)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(401, "Invalid token payload") from None


async def access_identity(
    credentials: HTTPAuthorizationCredentials = Depends(auth_scheme),
) -> SessionIdentity:
    """Identify a signed access token. Authorization still requires a current user row."""
    payload = verify_token(credentials.credentials)
    if not payload:
        raise HTTPException(401, "Invalid or expired access token")
    return session_identity(payload)


def require_active_session(user: User | None, identity: SessionIdentity) -> User:
    if (not user or not user.is_enabled or user.id != identity.user_id
            or user.auth_version != identity.auth_version):
        raise _revoked()
    return user


async def session_user(db: AsyncSession, identity: SessionIdentity, *, lock: bool) -> User:
    query = (
        select(User).where(User.id == identity.user_id).options(selectinload(User.role))
        .execution_options(populate_existing=True)
    )
    if lock:
        # Hold a shared lock through the business transaction. A concurrent
        # reassignment either commits first and invalidates this session, or
        # waits for this operation to finish. Concurrent operations may coexist.
        query = query.with_for_update(read=True)
    return require_active_session(await db.scalar(query), identity)


async def get_current_user(
    request: Request,
    identity: SessionIdentity = Depends(access_identity),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Resolve current role and account state once per request, shared by all guards."""
    user = await session_user(db, identity, lock=request.method not in {"GET", "HEAD", "OPTIONS"})
    bind_audit_actor(db, user.id, request)
    return user


# ── RBAC ──────────────────────────────────────────────────────

# Full 23-permission matrix from §2.10
ROLE_PERMISSIONS: dict[str, list[str]] = {
    "finance_staff": [
        "voucher:create",
        "voucher:edit:own",
        "voucher:delete:draft",
        "account:read",
        "ledger:read",
        "report:read",
        "report:export",
        "aux:manage",
        "cashier:use",
        "ai:use",
    ],
    "finance_manager": [
        "voucher:create",
        "voucher:edit:own",
        "voucher:edit:any",
        "voucher:delete:draft",
        "voucher:audit",
        "voucher:unaudit",
        "voucher:post",
        "voucher:reverse",
        "account:read",
        "ledger:read",
        "report:read",
        "report:export",
        "period:close",
        "aux:manage",
        "cashier:use",
        "assets:manage",
        "ai:use",
    ],
    "admin": [
        "voucher:create",
        "voucher:edit:own",
        "voucher:edit:any",
        "voucher:delete:draft",
        "voucher:audit",
        "voucher:unaudit",
        "voucher:post",
        "voucher:reverse",
        "account:read",
        "account:manage",
        "ledger:read",
        "report:read",
        "report:export",
        "period:close",
        "period:reopen",
        "aux:manage",
        "cashier:use",
        "assets:manage",
        "ai:use",
        "admin:users",
        "admin:roles",
        "admin:backup",
        "admin:audit-log",
    ],
}


def get_user_permissions(user: User) -> list[str]:
    """Resolve effective permissions for a user from their role."""
    # 016 materialized legacy defaults. Empty or malformed maps grant nothing,
    # including on built-in roles.
    if user.role is None or not isinstance(user.role.permissions, dict):
        return []
    return [perm for perm, granted in user.role.permissions.items() if granted is True]


def require_role(required_role: str) -> Callable:
    """Dependency factory: require a specific role.

    Usage:
        router.post("/vouchers/{id}/audit", dependencies=[Depends(require_role("finance_manager"))])
    """

    async def _check_role(user: User = Depends(get_current_user)) -> bool:
        user_role = user.role.name if user.role else ""
        if user_role != required_role and user_role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions: role '{required_role}' required",
            )
        return True

    return _check_role


def require_permission(permission: str) -> Callable:
    """Dependency factory: require a specific permission.

    Usage:
        router.post("/vouchers/{id}/audit",
                     dependencies=[Depends(require_permission("voucher:audit"))])
    """

    async def _check_permission(user: User = Depends(get_current_user)) -> bool:
        if permission not in get_user_permissions(user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions: '{permission}' required",
            )
        return True

    return _check_permission


# ── Refresh Token Management ──────────────────────────────────

def _hash_token(raw_token: str) -> str:
    """SHA-256 hash a raw token for storage."""
    return hashlib.sha256(raw_token.encode()).hexdigest()


async def store_refresh_token(
    db: AsyncSession,
    raw_token: str,
    user_id: uuid.UUID,
    expires_at: datetime,
) -> RefreshToken:
    """Store the SHA-256 hash of a refresh token in the database."""
    token_record = RefreshToken(
        user_id=user_id,
        token_hash=_hash_token(raw_token),
        expires_at=expires_at,
    )
    db.add(token_record)
    await db.flush()
    return token_record


async def revoke_refresh_token(
    db: AsyncSession,
    raw_token: str,
) -> bool:
    """Revoke a refresh token by its raw value.

    Returns True if token was found and revoked, False otherwise.
    """
    result = await db.scalar(
        update(RefreshToken)
        .where(RefreshToken.token_hash == _hash_token(raw_token), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc))
        .returning(RefreshToken.id)
    )
    return result is not None


async def rotate_refresh_token(
    db: AsyncSession,
    old_raw_token: str,
    user: User,
) -> tuple[str, str]:
    """Rotate refresh token: revoke old, issue new access + refresh.

    Returns (access_token, refresh_token) tuple.
    """
    # Consume once in the same transaction as issuance. A concurrent request
    # must win the conditional UPDATE before it may mint the replacement.
    now = datetime.now(timezone.utc)
    consumed = await db.scalar(
        update(RefreshToken).where(
            RefreshToken.user_id == user.id,
            RefreshToken.token_hash == _hash_token(old_raw_token),
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        ).values(revoked_at=now).returning(RefreshToken.id)
    )
    if consumed is None:
        raise HTTPException(401, "Refresh token revoked or expired")

    # Resolve user permissions
    perms = get_user_permissions(user)

    # Issue new tokens
    access_token = create_access_token(
        user_id=str(user.id),
        username=user.username,
        auth_version=user.auth_version,
        role=user.role.name if user.role else "",
        permissions=perms,
    )
    refresh_token = create_refresh_token(
        user_id=str(user.id),
        username=user.username,
        auth_version=user.auth_version,
    )

    # Store new refresh token hash
    expires_at = datetime.now(timezone.utc) + timedelta(
        days=settings.REFRESH_TOKEN_EXPIRE_DAYS
    )
    await store_refresh_token(db, refresh_token, user.id, expires_at)

    return access_token, refresh_token
