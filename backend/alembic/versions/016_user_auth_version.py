"""Invalidate old sessions on upgrades and later access changes."""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "016"
down_revision = "015"
branch_labels = depends_on = None


# Snapshot of the effective role-name fallback in 015. The seed script uses
# a different matrix; it must not add privileges to existing deployments.
_LEGACY_GRANTS = {
    "finance_staff": (
        "voucher:create", "voucher:edit:own", "voucher:delete:draft", "account:read",
        "ledger:read", "report:read", "report:export", "aux:manage",
        "cashier:use", "ai:use",
    ),
    "finance_manager": (
        "voucher:create", "voucher:edit:own", "voucher:edit:any", "voucher:delete:draft",
        "voucher:audit", "voucher:unaudit", "voucher:post", "voucher:reverse",
        "account:read", "ledger:read", "report:read", "report:export",
        "period:close", "aux:manage", "cashier:use", "assets:manage",
        "ai:use",
    ),
    "admin": (
        "voucher:create", "voucher:edit:own", "voucher:edit:any", "voucher:delete:draft",
        "voucher:audit", "voucher:unaudit", "voucher:post", "voucher:reverse",
        "account:read", "account:manage", "ledger:read", "report:read",
        "report:export", "period:close", "period:reopen", "aux:manage",
        "cashier:use", "assets:manage", "ai:use", "admin:users",
        "admin:roles", "admin:backup", "admin:audit-log",
    ),
}


def _materialize_builtin_roles(granted: bool) -> None:
    roles = sa.table("roles", sa.column("name"), sa.column("permissions", JSONB))
    for name, permissions in _LEGACY_GRANTS.items():
        flags = json.dumps({permission: granted for permission in permissions})
        op.execute(
            roles.update().where(
                roles.c.name == op.inline_literal(name),
                sa.text("(permissions IS NULL OR permissions IN ('null'::jsonb, '{}'::jsonb))"),
            ).values(permissions=sa.cast(op.inline_literal(flags), JSONB))
        )


def upgrade() -> None:
    _materialize_builtin_roles(True)
    op.add_column("users", sa.Column("auth_version", sa.Integer(), nullable=False, server_default="1"))
    # Unversioned sessions require a fresh login, including after rollback.
    op.execute("UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE revoked_at IS NULL")


def downgrade() -> None:
    # 015 treats {} as full built-in grants. Preserve an intentional denial.
    _materialize_builtin_roles(False)
    op.execute("UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE revoked_at IS NULL")
    op.drop_column("users", "auth_version")
