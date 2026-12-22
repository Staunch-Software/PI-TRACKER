"""Add users.can_access_vendor_orders — per-user module access flag for the Vendor Orders module,
same convention as can_access_pd (0050_user_pd_access).

Vendor Orders initially shipped gated on can_access_vendor, so existing users inherit that value
here — nobody gains or loses access on upgrade; admins can then switch it independently.

Revision ID: 0068
Revises: 0067
Create Date: 2026-12-22
"""
from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS can_access_vendor_orders BOOLEAN NOT NULL DEFAULT TRUE")
    op.execute("UPDATE users SET can_access_vendor_orders = can_access_vendor")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS can_access_vendor_orders")
