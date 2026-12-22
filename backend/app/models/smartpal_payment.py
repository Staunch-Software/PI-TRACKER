import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class SmartpalPayment(Base):
    """One row per SmartPAL PMT (Payment Voucher Entry) transaction — Accounts > Transaction List,
    "Approved" tab. `narration` is free text listing the vendor invoice numbers the voucher paid
    (e.g. "2026-2977, DHV MARINE GmbH" or "INV-2026-020 ..., INV-2026-021 ..., Vendor Name"); see
    services/payment_matching.py for how it is split and linked to invoices. A voucher with a
    reverse_date set was reversed and must not count as a payment."""

    __tablename__ = "smartpal_payments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    voucher_no: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    trans_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    currency: Mapped[str | None] = mapped_column(Text, nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    reverse_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    narration: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    first_scraped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_scraped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class PaymentInvoiceLink(Base):
    __tablename__ = "payment_invoice_links"

    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("smartpal_payments.id", ondelete="CASCADE"), primary_key=True
    )
    smartpal_invoice_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
