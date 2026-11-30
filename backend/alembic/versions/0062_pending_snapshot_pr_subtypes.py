"""Add critical_req_count and ageing_90_req_count columns to pending_weekly_snapshots.

Revision ID: 0062
Revises: 0061
Create Date: 2026-11-28
"""
from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE pending_weekly_snapshots
            ADD COLUMN IF NOT EXISTS critical_req_count INT NULL,
            ADD COLUMN IF NOT EXISTS ageing_90_req_count INT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE pending_weekly_snapshots
            DROP COLUMN IF EXISTS ageing_90_req_count,
            DROP COLUMN IF EXISTS critical_req_count;
        """
    )
