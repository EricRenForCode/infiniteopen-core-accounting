"""Add invoice batches, file manifests and a recoverable background job outbox."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


def identity_columns():
    return (
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade() -> None:
    op.create_table(
        "invoice_batches", *identity_columns(),
        sa.Column("owner_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("period_id", sa.UUID(), sa.ForeignKey("periods.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("context", JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    op.create_index("ix_invoice_batches_owner_created", "invoice_batches", ["owner_id", "created_at"])
    op.create_table(
        "invoice_batch_items", *identity_columns(),
        sa.Column("batch_id", sa.UUID(), sa.ForeignKey("invoice_batches.id"), nullable=False),
        sa.Column("client_file_id", sa.String(100), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("document_id", sa.UUID(), sa.ForeignKey("original_documents.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("fields", JSONB(), nullable=False),
        sa.Column("entries", JSONB(), nullable=False),
        sa.Column("issues", JSONB(), nullable=False),
        sa.Column("evidence", JSONB(), nullable=False),
        sa.Column("decision", JSONB(), nullable=False),
        sa.Column("voucher_id", sa.UUID()),
        sa.Column("voucher_no", sa.String(100)),
        sa.Column("error", sa.String(255)),
        sa.UniqueConstraint("batch_id", "client_file_id", name="uq_invoice_batch_file"),
    )
    op.create_index("ix_invoice_batch_items_document_id", "invoice_batch_items", ["document_id"])
    op.create_table(
        "batch_jobs", *identity_columns(),
        sa.Column("key", sa.String(255), nullable=False, unique=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("batch_id", sa.UUID(), sa.ForeignKey("invoice_batches.id"), nullable=False),
        sa.Column("item_id", sa.UUID(), sa.ForeignKey("invoice_batch_items.id")),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_id", sa.UUID()),
        sa.Column("error", sa.String(255)),
    )
    op.create_index("ix_batch_jobs_batch_id", "batch_jobs", ["batch_id"])
    op.create_index("ix_batch_jobs_due", "batch_jobs", ["status", "due_at"])


def downgrade() -> None:
    op.execute("LOCK TABLE invoice_batches IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM invoice_batches) THEN
                RAISE EXCEPTION 'Cannot downgrade 011: invoice batch history exists';
            END IF;
        END; $$
    """)
    for name in ("batch_jobs", "invoice_batch_items", "invoice_batches"):
        op.drop_table(name)
