"""Add local_invoice_entries — SmartPAL's "Local Invoice Approval" (invoices registered without a
PO, mostly company-level overhead) as a new SOA reconciliation match source. See
app/models/local_invoice_entry.py docstring. Also adds the matching 'LOCAL_INVOICE' value to the
soa_match_source Postgres enum (see 0019_soa_reconciliation) — ADD VALUE can't run in the same
transaction as a statement that USES the new value, but nothing here does.

Revision ID: 0064
Revises: 0063
Create Date: 2026-12-01
"""
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE soa_match_source ADD VALUE IF NOT EXISTS 'LOCAL_INVOICE'")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS local_invoice_entries (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            smartpal_invoice_id INTEGER NOT NULL UNIQUE,
            invoice_no TEXT,
            invoice_no_normalized TEXT,
            vendor_invoice_no TEXT,
            vendor_name TEXT,
            vessel_name TEXT,
            vessel_id UUID REFERENCES vessels(id),
            amount NUMERIC,
            currency_code TEXT,
            invoice_date DATE,
            due_date DATE,
            status TEXT,
            category_code TEXT,
            raw_json JSONB NOT NULL,
            first_scraped_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_scraped_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_local_invoice_entries_smartpal_invoice_id
            ON local_invoice_entries (smartpal_invoice_id);
        CREATE INDEX IF NOT EXISTS ix_local_invoice_entries_invoice_no_normalized
            ON local_invoice_entries (invoice_no_normalized);
        """
    )


def downgrade() -> None:
    # Postgres has no DROP VALUE for an enum type — the 'LOCAL_INVOICE' value is left in place
    # (harmless unused value), same as every other irreversible enum addition in this codebase.
    op.execute("DROP TABLE IF EXISTS local_invoice_entries;")
