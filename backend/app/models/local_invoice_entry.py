import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class LocalInvoiceEntry(Base):
    """One row per SmartPAL "Local Invoice Approval" invoice (Accounts > Local Invoice Approval,
    AccountsPALApp/Accounts/LocalInvoiceApproval) — invoices registered WITHOUT a purchase order,
    confirmed live 2026-12-01 to be almost entirely company-level/overhead invoices (travel
    agents, RightShip, Staunch Technologies' own SaaS invoice) rather than vessel-specific ones,
    hence vessel_name is null on nearly every row. Across every status (Unverified, Unapproved,
    Approved, Cancelled) and every category this page exposes (NPO "Invoice Without Order", TPR
    "...(Problematic)", LCL "Local Invoice" — only NPO had any rows live, but all three are
    scraped since that's cheap and the others could gain rows later).

    Purpose-built as an additional SOA reconciliation match source (see soa_scraper/matching.py)
    — these invoices don't appear in smartpal_invoice_entries (that page is scoped to PO-linked
    invoices), PIR, or invoice-mail, so a vendor's own SOA referencing one of these (e.g. RightShip
    or a travel agent) would otherwise show as "No Match" even though SmartPAL does know about it.

    Same live-snapshot upsert convention as the other SmartPAL-sourced tables — status text is
    SmartPAL's own live value, re-scraped in place rather than appended.
    """

    __tablename__ = "local_invoice_entries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())

    smartpal_invoice_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False, index=True)

    invoice_no: Mapped[str | None] = mapped_column(Text, nullable=True)  # SmartPAL's own reg no, e.g. "INV/00016/26"
    invoice_no_normalized: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    # The vendor's own invoice number ("Sup. Invoice No." on screen) — the actual SOA match key,
    # same role as SmartpalInvoiceEntry.vendor_invoice_no.
    vendor_invoice_no: Mapped[str | None] = mapped_column(Text, nullable=True)
    vendor_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    vessel_name: Mapped[str | None] = mapped_column(Text, nullable=True)  # null on almost every row — see docstring
    vessel_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("vessels.id"), nullable=True)

    amount: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    currency_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # SmartPAL's own "currentStatus" field (Unverified | Unapproved | Approved | Cancelled),
    # surfaced as-is in match_status_label — see "category" below for NPO/TPR/LCL.
    status: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Which of the 3 categories this page exposes (NPO/TPR/LCL) the row was scraped under — see
    # model docstring.
    category_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    raw_json: Mapped[dict] = mapped_column(JSONB, nullable=False)

    first_scraped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_scraped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
