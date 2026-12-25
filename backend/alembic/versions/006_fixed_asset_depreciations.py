"""006 — record one depreciation per asset and accounting period.

Existing cards contain no reliable period history. Leave them unchanged.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "006"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fixed_asset_depreciations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("fixed_assets.id"), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("periods.id"), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("accumulated_depreciation", sa.Numeric(18, 2), nullable=False),
        sa.Column("net_value", sa.Numeric(18, 2), nullable=False),
        sa.Column("confirmed_legacy_accumulated", sa.Numeric(18, 2)),
        sa.Column("confirmed_legacy_months", sa.Integer()),
        sa.Column("recorded_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("asset_id", "period_id", name="uq_fixed_asset_depreciation_period"),
        sa.CheckConstraint("amount > 0", name="ck_fixed_asset_depreciation_positive"),
    )
    op.create_index("idx_fixed_asset_depreciations_period", "fixed_asset_depreciations", ["period_id"])


def downgrade() -> None:
    # Check under the same lock as DROP, including in offline SQL scripts.
    op.execute("LOCK TABLE fixed_asset_depreciations IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM fixed_asset_depreciations) THEN
                RAISE EXCEPTION 'Cannot downgrade: fixed asset depreciation records exist';
            END IF;
        END; $$
    """)
    op.drop_table("fixed_asset_depreciations")
