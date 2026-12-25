"""005 — allow independent cash and bank journal entries, retaining voucher FKs."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None

TABLES = ("cash_journals", "bank_journals")


def upgrade() -> None:
    for table in TABLES:
        op.alter_column(table, "voucher_id", existing_type=postgresql.UUID(), nullable=True)


def downgrade() -> None:
    # Never discard a statement or invent a voucher to satisfy the former schema.
    # The guard runs before either table is changed, including offline SQL output.
    op.execute(sa.text("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM cash_journals WHERE voucher_id IS NULL)
                OR EXISTS (SELECT 1 FROM bank_journals WHERE voucher_id IS NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade 005 while journal rows have no linked voucher';
            END IF;
        END $$;
    """))
    for table in TABLES:
        op.alter_column(table, "voucher_id", existing_type=postgresql.UUID(), nullable=False)
