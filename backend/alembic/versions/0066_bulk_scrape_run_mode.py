"""Add vendor_detail_bulk_scrape_runs.mode ("gaps" vs "force") to distinguish never-scraped-only
runs from force re-scrape-everyone runs.

Revision ID: 0066
Revises: 0065
Create Date: 2026-12-10
"""
from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE vendor_detail_bulk_scrape_runs ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'gaps'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE vendor_detail_bulk_scrape_runs DROP COLUMN IF EXISTS mode")
