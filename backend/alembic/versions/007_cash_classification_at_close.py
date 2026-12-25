"""Freeze cash-flow account classification when a period closes.

Prior releases retained no classification history. Capture the flags in effect
at upgrade for closed periods only. This cannot recover pre-upgrade changes.
"""

from alembic import op
import sqlalchemy as sa


revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("LOCK TABLE accounts IN SHARE MODE")
    op.add_column("account_balances", sa.Column("is_cash_at_close", sa.Boolean(), nullable=True))
    op.execute("""
        UPDATE account_balances AS b
        SET is_cash_at_close = (a.is_cash IS TRUE)
        FROM accounts AS a, periods AS p
        WHERE b.account_id = a.id AND b.period_id = p.id AND p.status = 'closed'
    """)


def downgrade() -> None:
    # The preceding release would immediately report the live classification.
    # Do not silently lose a distinct historical classification.
    op.execute("LOCK TABLE accounts IN SHARE MODE")
    op.execute("LOCK TABLE account_balances IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM account_balances AS b
                JOIN accounts AS a ON b.account_id = a.id
                WHERE b.is_cash_at_close IS NOT NULL
                  AND b.is_cash_at_close <> (a.is_cash IS TRUE)
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade 007: historical cash classifications differ';
            END IF;
        END; $$
    """)
    op.drop_column("account_balances", "is_cash_at_close")
