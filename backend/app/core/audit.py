"""Audit logging middleware via SQLAlchemy event listener (§4).

Listens for INSERT/UPDATE/DELETE on all tracked models and writes
corresponding entries to the audit_logs table.

Tracks: Voucher, VoucherEntry, Account, AccountBalance, Period, User, Role,
        FixedAsset, Department, Individual, Counterparty, Project.
"""

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from ipaddress import ip_address
from typing import Any, Optional

from fastapi import Request
from sqlalchemy import event, inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models.audit import AuditLog

# Models to track for auditing
TRACKED_MODELS: set[str] = {
    "vouchers",
    "voucher_entries",
    "accounts",
    "account_balances",
    "opening_details",
    "periods",
    "users",
    "roles",
    "fixed_assets",
    "departments",
    "individuals",
    "counterparties",
    "projects",
    "cash_journals",
    "bank_journals",
    "bank_reconciliation_matches",
}

def bind_audit_actor(db: AsyncSession, user_id: uuid.UUID, request: Request) -> None:
    """Bind the authenticated actor to this request's database session.

    AsyncSession and the synchronous flush listener share the same info dict.
    Only retain scalar values, never the request, token or ORM user object.
    """
    forwarded = request.headers.get("X-Forwarded-For")
    address = forwarded.split(",")[0].strip() if forwarded else None
    if not address and request.client:
        address = request.client.host
    try:
        ip = str(ip_address(address)) if address else None
    except ValueError:
        # A malformed proxy header must not abort an otherwise valid write to INET.
        ip = None
    db.info["audit_user_id"] = user_id
    db.info["audit_client_ip"] = ip


def _json_safe(val: Any) -> Any:
    """Convert a single value to a JSON-safe representation for JSONB.

    NOTE: datetime is a subclass of date, so check datetime first.
    """
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, Decimal):
        return float(val)
    return val


def safe_audit_values(values: dict | None) -> dict | None:
    """Omit credential hashes from new records and historical API responses."""
    if not values or "password_hash" not in values:
        return values
    return {key: value for key, value in values.items() if key != "password_hash"}


def _serialize_instance(instance: Any) -> dict[str, Any]:
    """Serialize a SQLAlchemy model instance to a dict for audit logging.

    Only includes non-relationship, non-internal attributes.
    """
    result: dict[str, Any] = {}
    for col in instance.__table__.columns:
        try:
            result[col.name] = _json_safe(getattr(instance, col.name))
        except Exception:
            result[col.name] = None
    return result


def _capture_old_values(instance: Any) -> Optional[dict[str, Any]]:
    """Capture pre-UPDATE values of changed columns (§2.12 old/new diff).

    Uses SQLAlchemy attribute history, which is still intact in after_flush
    (it is reset in after_flush_postexec). Only changed columns are recorded,
    so old_values doubles as the change set.
    """
    try:
        state = sa_inspect(instance)
    except Exception:
        return None

    old: dict[str, Any] = {}
    for col in instance.__table__.columns:
        try:
            hist = state.attrs[col.name].history
            if hist.has_changes() and hist.deleted:
                old[col.name] = _json_safe(hist.deleted[0])
        except Exception:
            continue
    return old or None


def _write_audit_log(
    session: Session,
    action: str,
    instance: Any,
) -> None:
    """Write a single audit log entry for a model change."""
    table_name = instance.__tablename__
    if table_name not in TRACKED_MODELS:
        return

    new_values = _serialize_instance(instance)
    resource_id = new_values.get("id")
    old_values = _capture_old_values(instance) if action == "UPDATE" else None
    if table_name == "opening_details":
        # A replacement deletes old lots. Keep their original values and
        # preserve all decimal digits, including quantities, in both snapshots.
        for field in ("amount", "quantity"):
            value = getattr(instance, field)
            if value is not None:
                new_values[field] = str(value)
        if action == "DELETE":
            old_values = new_values

    audit_entry = AuditLog(
        user_id=session.info.get("audit_user_id"),
        action=action,
        resource_type=table_name,
        resource_id=resource_id,
        new_values=safe_audit_values(new_values) if action in ("INSERT", "UPDATE") else None,
        old_values=safe_audit_values(old_values),
        ip_address=session.info.get("audit_client_ip"),
    )
    session.add(audit_entry)


_listeners_installed = False


def install_audit_listeners() -> None:
    """Register SQLAlchemy event listeners for audit logging.

    Called at application startup (and by tests) to wire up after_flush
    events that capture INSERT, UPDATE, and DELETE operations.
    Idempotent — repeat calls do not attach duplicate listeners.
    """
    global _listeners_installed
    if _listeners_installed:
        return
    _listeners_installed = True

    def _after_flush(session: Session, flush_context: Any) -> None:
        """Callback after SQLAlchemy flush — intercepts all changes."""
        for instance in session.new:
            _write_audit_log(session, "INSERT", instance)

        for instance in session.dirty:
            _write_audit_log(session, "UPDATE", instance)

        for instance in session.deleted:
            _write_audit_log(session, "DELETE", instance)

    # Attach to the Session class
    event.listen(Session, "after_flush", _after_flush)
