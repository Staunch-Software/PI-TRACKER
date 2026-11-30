"""Add last_actioned_by/last_actioned_at to smartpal_invoice_entries — who most recently acted on
an AMNS-fleet invoice's SmartPAL approval chain, scraped from the same per-invoice Pending List
popup as disputed_by/_at (0060). See the model docstring / pending_items.py for why this matters
only for AMNS-fleet "Approved" invoices.

Revision ID: 0063
Revises: 0062
Create Date: 2026-11-30
"""
from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE smartpal_invoice_entries ADD COLUMN IF NOT EXISTS last_actioned_by TEXT;
        ALTER TABLE smartpal_invoice_entries ADD COLUMN IF NOT EXISTS last_actioned_at TIMESTAMP;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE smartpal_invoice_entries DROP COLUMN IF EXISTS last_actioned_by;
        ALTER TABLE smartpal_invoice_entries DROP COLUMN IF EXISTS last_actioned_at;
        """
    )
