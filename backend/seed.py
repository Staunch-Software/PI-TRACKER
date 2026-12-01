import os

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.user import User
from app.models.vessel import Vessel
from app.models.vendor import Vendor

VESSELS = ["AMNSI MAXIMUS", "AMNSI STALLION", "AMNS POLAR", "AMNS TUFMAX"]

VENDORS = [
    "INDIAN REGISTER OF SHIPPING",
    "OMSHIP SUPPLIERS",
    "WARTSILA SERVICES SWITZERLAND",
    "TAIKO ASIA PACIFIC",
    "ERMA FIRST ESK ENGINEERING",
    "JEHOVAH LOGISTICS",
    "SHINPO NAVIGATION INDIA",
    "SAACKE SINGAPORE PTE LTD",
    "SUN OCEAN SERVICE CO., LTD",
    "MERCHANT SHIPPING",
    "CONSILIUM SAFETY INDIA",
    "HIGH LANDER MARINE",
    "CHIDAMBARAM SHIPCARE",
    "JOWA",
    "GAINWELL COMMOSALES",
    "NAVICOSERV MARINE REPAIRS",
    "TRIGEN MARINE ENGINEERING",
]

ADMIN_EMAIL = os.environ.get("SEED_ADMIN_EMAIL", "admin@ozellar.com")
ADMIN_NAME = os.environ.get("SEED_ADMIN_NAME", "Admin")


def seed() -> None:
    db = SessionLocal()
    try:
        admin_email = os.environ.get("SEED_ADMIN_EMAIL", ADMIN_EMAIL)
        admin_name = os.environ.get("SEED_ADMIN_NAME", ADMIN_NAME)
        admin = db.query(User).filter(User.email == admin_email).first()
        if admin:
            created_admin = False
        else:
            admin_password = os.environ.get("SEED_ADMIN_PASSWORD", "")
            if len(admin_password) < 8:
                raise RuntimeError(
                    "SEED_ADMIN_PASSWORD env var (at least 8 characters) is required to create the initial admin user."
                )
            admin = User(
                email=admin_email,
                password_hash=hash_password(admin_password),
                full_name=admin_name,
                role="ADMIN",
            )
            db.add(admin)
            created_admin = True
        db.flush()

        for name in VESSELS:
            if not db.query(Vessel).filter(Vessel.name == name).first():
                db.add(Vessel(name=name, created_by=admin.id))

        for name in VENDORS:
            if not db.query(Vendor).filter(Vendor.name == name).first():
                db.add(Vendor(name=name, created_by=admin.id))

        db.commit()
        if created_admin:
            print(f"Seed complete. Created initial admin user: {admin_email}")
        else:
            print(f"Seed complete. Existing admin user left unchanged: {admin_email}")
        print(f"Seeded {len(VESSELS)} vessels and {len(VENDORS)} vendors.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed()
