"""Rules and indexed document identities. Keep historical attachments in place."""
import re
import unicodedata

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "012"
down_revision = "011"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "invoice_rules",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("seller_tax_id", sa.String(20), nullable=False),
        sa.Column("keyword", sa.String(100), nullable=False),
        sa.Column("template_id", sa.UUID(), sa.ForeignKey("voucher_templates.id"), nullable=False),
        sa.Column("template_digest", sa.String(64), nullable=False),
        sa.Column("amount_sources", JSONB(), nullable=False),
        sa.Column("creator_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_invoice_rules_seller_tax_id", "invoice_rules", ["seller_tax_id"])
    op.add_column("original_documents", sa.Column("invoice_key", sa.Text()))
    op.add_column("original_documents", sa.Column("content_key", sa.String(64)))
    bind = op.get_bind()
    # Keyset pagination avoids loading the entire archive or reading uploads during migration.
    last = None
    while True:
        clause = "WHERE id > :last" if last else ""
        rows = bind.execute(sa.text(
            f"SELECT id, invoice_no, storage_key FROM original_documents {clause} ORDER BY id LIMIT 500"
        ), {"last": last} if last else {}).all()
        if not rows:
            break
        updates = []
        for ident, number, key in rows:
            normalized = "".join(unicodedata.normalize("NFKC", number or "").split()).casefold()
            digest = re.fullmatch(r"[0-9a-f]{32}-([0-9a-f]{64})\.[a-z0-9]+", key)
            updates.append(dict(doc=ident, invoice=normalized or None, digest=digest[1] if digest else None))
        bind.execute(sa.text(
            "UPDATE original_documents SET invoice_key=:invoice, content_key=:digest WHERE id=:doc"
        ), updates)
        last = rows[-1].id
    for key in ("invoice_key", "content_key"):
        op.create_index(f"ix_original_documents_{key}", "original_documents", [key])


def downgrade():
    for key in ("invoice_key", "content_key"):
        op.drop_index(f"ix_original_documents_{key}", table_name="original_documents")
        op.drop_column("original_documents", key)
    op.drop_table("invoice_rules")
