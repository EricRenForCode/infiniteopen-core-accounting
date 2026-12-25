"""Keep reviewer feedback across edits and resubmissions.

Existing vouchers keep their status, including unsent drafts. The new submitted
and rejected states fit the existing status column.
"""
from alembic import op
import sqlalchemy as sa


revision = "008"
down_revision = "007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "voucher_rejections",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("voucher_id", sa.UUID(), sa.ForeignKey("vouchers.id"), nullable=False),
        sa.Column("reviewer_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reviewer_name", sa.String(100), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_voucher_rejections_voucher_id", "voucher_rejections", ["voucher_id"])


def downgrade() -> None:
    # Older versions would overlook submitted/rejected vouchers at close and
    # cannot preserve review history. Never discard either during rollback.
    op.execute("LOCK TABLE vouchers, voucher_rejections IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM voucher_rejections)
               OR EXISTS (SELECT 1 FROM vouchers WHERE status IN ('submitted','rejected'))
            THEN
                RAISE EXCEPTION 'Cannot downgrade 008: voucher workflow data exists';
            END IF;
        END; $$
    """)
    op.drop_table("voucher_rejections")
