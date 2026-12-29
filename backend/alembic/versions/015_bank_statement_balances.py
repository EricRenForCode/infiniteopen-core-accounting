"""Keep the original bank statement balance independent of the running balance."""

from alembic import op
import sqlalchemy as sa


revision = "015"
down_revision = "014"
branch_labels = depends_on = None


def upgrade():
    # Old running balances may already include backfills. They are not evidence
    # of what a bank actually supplied, so leave historical rows unverified.
    op.add_column("bank_journals", sa.Column("statement_balance", sa.Numeric(18, 2), nullable=True))
    op.create_check_constraint(
        "ck_bank_journal_statement_balance", "bank_journals",
        "statement_balance IS NULL OR balance = statement_balance",
    )


def downgrade():
    op.execute("LOCK TABLE bank_journals IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM bank_journals WHERE statement_balance IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade 015: original statement balances would be lost';
            END IF;
        END $$;
    """)
    op.drop_constraint("ck_bank_journal_statement_balance", "bank_journals", type_="check")
    op.drop_column("bank_journals", "statement_balance")
