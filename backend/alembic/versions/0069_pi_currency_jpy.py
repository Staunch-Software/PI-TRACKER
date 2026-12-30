"""Add JPY to the currency_code enum (Japanese yen PI payments, e.g. DAIKAI).

Revision ID: 0069
Revises: 0068
"""

from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE currency_code ADD VALUE IF NOT EXISTS 'JPY'")


def downgrade() -> None:
    # Postgres cannot drop a single enum value without recreating the type.
    pass
