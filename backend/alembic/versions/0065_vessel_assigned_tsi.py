"""Add vessels.assigned_tsi_id and backfill TSI/TA vessel owners from hardcoded roster.

Revision ID: 0065
Revises: 0064
Create Date: 2026-12-01
"""
from alembic import op
from sqlalchemy import text

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

# Seed mapping matching the original hardcoded VESSEL_OWNERS + _INCHARGE_EMAILS.
# Email lookup is case-insensitive (users.email is CITEXT).
_INITIAL_VESSEL_OWNERS: list[tuple[str, str, str]] = [
    ("AMNSI MAXIMUS", "Murtuza@ozellar.com", "sunilkumar.s@ozellar.com"),
    ("AMNSI STALLION", "Murtuza@ozellar.com", "sunilkumar.s@ozellar.com"),
    ("GCL GANGA", "gauravsingh.r@ozellar.com", "Jayasri.v@ozellar.com"),
    ("GCL TAPI", "Murtuza@ozellar.com", "bharat.n@ozellar.com"),
    ("AM UMANG", "abhishek.s@ozellar.com", "gayathri.p@ozellar.com"),
    ("AMNS TUFMAX", "abhinav.s@ozellar.com", "viswanathan.n@ozellar.com"),
    ("AMNS POLAR", "abhinav.s@ozellar.com", "viswanathan.n@ozellar.com"),
    ("GCL SARASWATI", "abhinav.s@ozellar.com", "bharat.n@ozellar.com"),
    ("GCL FOS", "gauravsingh.r@ozellar.com", "bharat.n@ozellar.com"),
    ("GCL SABARMATI", "pavan@ozellar.com", "bharat.n@ozellar.com"),
    ("GCL YAMUNA", "gauravsingh.r@ozellar.com", "Jayasri.v@ozellar.com"),
    ("GCL NARMADA", "pavan@ozellar.com", "viswanathan.n@ozellar.com"),
    ("AM KIRTI", "pavan@ozellar.com", "gayathri.p@ozellar.com"),
    ("AM TARANG", "pavan@ozellar.com", "sunilkumar.s@ozellar.com"),
]


def upgrade() -> None:
    op.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS assigned_tsi_id UUID REFERENCES users(id)")

    conn = op.get_bind()
    for vessel_name, tsi_email, ta_email in _INITIAL_VESSEL_OWNERS:
        conn.execute(
            text(
                """
                UPDATE vessels
                SET assigned_tsi_id = COALESCE(
                        assigned_tsi_id,
                        (SELECT id FROM users WHERE LOWER(email) = LOWER(:tsi_email) LIMIT 1)
                    ),
                    assigned_ta_id = COALESCE(
                        assigned_ta_id,
                        (SELECT id FROM users WHERE LOWER(email) = LOWER(:ta_email) LIMIT 1)
                    )
                WHERE UPPER(TRIM(name)) = :vessel_name
                """
            ),
            {
                "vessel_name": vessel_name,
                "tsi_email": tsi_email,
                "ta_email": ta_email,
            },
        )


def downgrade() -> None:
    op.execute("ALTER TABLE vessels DROP COLUMN IF EXISTS assigned_tsi_id")
