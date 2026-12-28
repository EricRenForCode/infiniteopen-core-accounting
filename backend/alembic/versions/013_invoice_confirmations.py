"""Invoice previews, idempotent confirmation and per-item execution receipts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "013"
down_revision = "012"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "invoice_confirmations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("batch_id", sa.UUID(), sa.ForeignKey("invoice_batches.id"), nullable=False),
        sa.Column("owner_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("snapshot_digest", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("idempotency_key", sa.String(100)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("batch_id", "idempotency_key", name="uq_invoice_confirmation_key"),
    )
    op.create_table(
        "invoice_receipts",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("confirmation_id", sa.UUID(), sa.ForeignKey("invoice_confirmations.id"), nullable=False),
        sa.Column("item_id", sa.UUID(), sa.ForeignKey("invoice_batch_items.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("error", sa.String(255)),
        sa.Column("voucher_id", sa.UUID()),
        sa.Column("voucher_no", sa.String(100)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("confirmation_id", "item_id", name="uq_invoice_receipt"),
    )
    op.create_index(
        "uq_invoice_active_receipt", "invoice_receipts", ["item_id"], unique=True,
        postgresql_where=sa.text("status IN ('pending','generated')"),
    )


def downgrade():
    op.drop_table("invoice_receipts")
    op.drop_table("invoice_confirmations")
