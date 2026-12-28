"""Persist statement matches and their release history."""

from alembic import op
import sqlalchemy as sa


revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None

TABLE = "bank_reconciliation_matches"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("bank_entry_id", sa.UUID(), sa.ForeignKey("bank_journals.id"), nullable=False),
        sa.Column("voucher_entry_id", sa.UUID(), sa.ForeignKey("voucher_entries.id"), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("matched_by", sa.UUID(), sa.ForeignKey("users.id")),
        sa.Column("matched_by_name", sa.String(100), nullable=False),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_by", sa.UUID(), sa.ForeignKey("users.id")),
        sa.Column("released_by_name", sa.String(100)),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.Column("release_reason", sa.String(10)),
        sa.CheckConstraint("source IN ('auto', 'manual', 'import')", name="ck_bank_match_source"),
        sa.CheckConstraint("release_reason IN ('manual', 'refresh')", name="ck_bank_match_release"),
    )
    op.create_index("ix_bank_reconciliation_matches_bank_entry_id", TABLE, ["bank_entry_id"])
    for name, field in (("statement", "bank_entry_id"), ("posting", "voucher_entry_id")):
        op.create_index(
            f"uq_bank_match_active_{name}", TABLE, [field], unique=True,
            postgresql_where=sa.text("released_at IS NULL"),
            sqlite_where=sa.text("released_at IS NULL"),
        )


def downgrade() -> None:
    op.execute("LOCK TABLE bank_reconciliation_matches IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM bank_reconciliation_matches) THEN
                RAISE EXCEPTION 'Cannot downgrade 010: bank matching history exists';
            END IF;
        END; $$
    """)
    op.drop_table(TABLE)
