"""Vendor Orders module: payment vouchers + invoice approval/payment timestamps.

- smartpal_payments: one row per SmartPAL PMT (Payment Voucher Entry) transaction, scraped from
  Accounts > Transaction List (Approved tab). Narration carries the vendor invoice numbers paid.
- payment_invoice_links: voucher -> smartpal_invoice_entries match (many-to-many; one voucher can
  pay several invoices, one invoice can be paid across several vouchers).
- smartpal_invoice_entries: registered_at / finally_approved_at (from the per-invoice Pending List
  chain) and paid_at (latest non-reversed linked voucher's Trans. Date).

Revision ID: 0067
Revises: 0066
Create Date: 2026-12-22
"""
from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS smartpal_payments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            voucher_no TEXT NOT NULL UNIQUE,
            trans_date DATE,
            currency TEXT,
            amount NUMERIC,
            reverse_date DATE,
            narration TEXT,
            raw_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            first_scraped_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_scraped_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_smartpal_payments_trans_date ON smartpal_payments (trans_date);

        CREATE TABLE IF NOT EXISTS payment_invoice_links (
            payment_id UUID NOT NULL REFERENCES smartpal_payments(id) ON DELETE CASCADE,
            smartpal_invoice_id INTEGER NOT NULL,
            PRIMARY KEY (payment_id, smartpal_invoice_id)
        );
        CREATE INDEX IF NOT EXISTS ix_payment_invoice_links_invoice ON payment_invoice_links (smartpal_invoice_id);

        ALTER TABLE smartpal_invoice_entries ADD COLUMN IF NOT EXISTS registered_at TIMESTAMP;
        ALTER TABLE smartpal_invoice_entries ADD COLUMN IF NOT EXISTS finally_approved_at TIMESTAMP;
        ALTER TABLE smartpal_invoice_entries ADD COLUMN IF NOT EXISTS paid_at DATE;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE smartpal_invoice_entries DROP COLUMN IF EXISTS paid_at;
        ALTER TABLE smartpal_invoice_entries DROP COLUMN IF EXISTS finally_approved_at;
        ALTER TABLE smartpal_invoice_entries DROP COLUMN IF EXISTS registered_at;
        DROP TABLE IF EXISTS payment_invoice_links;
        DROP TABLE IF EXISTS smartpal_payments;
        """
    )
