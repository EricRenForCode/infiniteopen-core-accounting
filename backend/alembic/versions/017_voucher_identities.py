"""Preserve print headers, signatures and reviewed account labels on vouchers."""

import sqlalchemy as sa
from alembic import op

revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vouchers", sa.Column("company_name_snapshot", sa.Text()))
    op.add_column("vouchers", sa.Column("currency_snapshot", sa.Text()))
    op.add_column("vouchers", sa.Column("creator_name_snapshot", sa.String(100)))
    op.add_column("vouchers", sa.Column("auditor_name_snapshot", sa.String(100)))
    op.add_column("voucher_entries", sa.Column("account_name_snapshot", sa.String(100)))
    op.add_column("voucher_entries", sa.Column("quantity_unit_snapshot", sa.String(20)))

    # Older versions retained only the IDs. Preserve the labels visible at upgrade.
    op.execute("""
        UPDATE vouchers v SET creator_name_snapshot = u.display_name,
            company_name_snapshot = NULLIF((SELECT value FROM system_params WHERE key = 'company_name'), ''),
            currency_snapshot = COALESCE(NULLIF((SELECT value FROM system_params WHERE key = 'base_currency'), ''), 'CNY')
        FROM users u WHERE u.id = v.creator_id AND
            (v.status IN ('submitted', 'audited', 'posted', 'reversed') OR v.posted_at IS NOT NULL)
    """)
    op.execute("""
        UPDATE vouchers v SET auditor_name_snapshot = u.display_name
        FROM users u WHERE u.id = v.auditor_id AND
            (v.status IN ('audited', 'posted', 'reversed') OR v.posted_at IS NOT NULL)
    """)
    op.execute("""
        UPDATE voucher_entries e SET account_name_snapshot = a.name, quantity_unit_snapshot = a.quantity_unit
        FROM accounts a, vouchers v WHERE a.id = e.account_id AND v.id = e.voucher_id AND
            (v.status IN ('audited', 'posted', 'reversed') OR v.posted_at IS NOT NULL)
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE vouchers, voucher_entries IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM vouchers WHERE creator_name_snapshot IS NOT NULL
                       OR auditor_name_snapshot IS NOT NULL OR company_name_snapshot IS NOT NULL
                       OR currency_snapshot IS NOT NULL)
               OR EXISTS (SELECT FROM voucher_entries WHERE account_name_snapshot IS NOT NULL
                          OR quantity_unit_snapshot IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade 017: voucher signatures or reviewed labels would be lost';
            END IF;
        END $$;
    """)
    op.drop_column("voucher_entries", "quantity_unit_snapshot")
    op.drop_column("voucher_entries", "account_name_snapshot")
    op.drop_column("vouchers", "auditor_name_snapshot")
    op.drop_column("vouchers", "creator_name_snapshot")
    op.drop_column("vouchers", "currency_snapshot")
    op.drop_column("vouchers", "company_name_snapshot")
