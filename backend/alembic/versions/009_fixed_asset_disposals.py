"""Record dated asset disposals. Older cards have no reliable disposal date."""

from alembic import op
import sqlalchemy as sa


revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fixed_asset_disposals",
        sa.Column("asset_id", sa.UUID(), sa.ForeignKey("fixed_assets.id"), primary_key=True),
        sa.Column("period_id", sa.UUID(), sa.ForeignKey("periods.id"), nullable=False),
        sa.Column("disposal_date", sa.Date(), nullable=False),
        sa.Column("disposal_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("recorded_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("disposal_amount >= 0", name="ck_asset_disposal_nonnegative"),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE fixed_asset_disposals IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM fixed_asset_disposals) THEN
                RAISE EXCEPTION 'Cannot downgrade 009: asset disposal history exists';
            END IF;
        END; $$
    """)
    op.drop_table("fixed_asset_disposals")
