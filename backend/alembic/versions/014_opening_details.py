"""Persist cutover allocations and quantities separately from monthly balances."""

from alembic import op
import sqlalchemy as sa


revision = "014"
down_revision = "013"
branch_labels = depends_on = None


def upgrade():
    # No inferred customer, age or quantity for old amount-only openings.
    op.create_table(
        "opening_details",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("period_id", sa.UUID(), sa.ForeignKey("periods.id"), nullable=False),
        sa.Column("account_id", sa.UUID(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("original_date", sa.Date()),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False, comment="借正贷负"),
        sa.Column("quantity", sa.Numeric(18, 4)),
        sa.Column("department_id", sa.UUID(), sa.ForeignKey("departments.id")),
        sa.Column("individual_id", sa.UUID(), sa.ForeignKey("individuals.id")),
        sa.Column("counterparty_id", sa.UUID(), sa.ForeignKey("counterparties.id")),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id")),
        sa.UniqueConstraint("period_id", "account_id", "line_no", name="uq_opening_detail_line"),
        sa.CheckConstraint("amount <> 0 AND (quantity IS NULL OR quantity > 0)", name="ck_opening_detail_amount"),
        sa.CheckConstraint(
            "original_date IS NOT NULL OR (department_id IS NULL AND individual_id IS NULL "
            "AND counterparty_id IS NULL AND project_id IS NULL)", name="ck_opening_detail_date",
        ),
    )
    for field in ("account", "department", "individual", "counterparty", "project"):
        op.create_index(f"ix_opening_detail_{field}", "opening_details", [f"{field}_id"])


def downgrade():
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM opening_details) THEN
                RAISE EXCEPTION 'Cannot downgrade 014: opening details would be lost';
            END IF;
        END $$;
    """)
    op.drop_table("opening_details")
