import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class SmartpalInvoiceEntry(Base):
    """One row per SmartPAL invoice across ALL statuses (Pending Approval, Finally Approved,
    Rejected, etc. — whatever tabs/filters the Purchase > Transactions > Invoice Approval page
    exposes), NOT just the "Finally Approved" AMNS-fleet subset that approved_invoice_entries
    tracks. Purpose-built as the 1st-priority match source for SOA reconciliation (see
    SoaLineItem docstring) — a user checking an SOA line needs to see the invoice's REAL current
    SmartPAL state ("still Pending", "Rejected", etc.), not just whether it happens to be in the
    narrower Finally-Approved table.

    Deliberately a separate table from approved_invoice_entries rather than broadening that one:
    approved_invoice_entries has its own distinct purpose (the app-owned payment_status
    Paid/Not-Paid workflow, scoped to the 4 AMNS vessels only) and mixing "every status, every
    vendor/vessel" into it would blur that. The scraper extension that widens scope beyond the 4
    AMNS vessels and the Finally Approved tab has landed and was confirmed fully scraping the
    fleet as of 2026-11-30 — this table is populated fleet-wide, not partial.

    Same live-snapshot upsert convention as pir_entries/approved_invoice_entries — status text is
    SmartPAL's own live value, so re-running the scrape after an invoice moves from Pending to
    Finally Approved updates status in place rather than creating a new row.
    """

    __tablename__ = "smartpal_invoice_entries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())

    smartpal_invoice_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False, index=True)

    invoice_no: Mapped[str | None] = mapped_column(Text, nullable=True)
    invoice_no_normalized: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    vendor_invoice_no: Mapped[str | None] = mapped_column(Text, nullable=True)
    vendor_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    vessel_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    vessel_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("vessels.id"), nullable=True)

    amount: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    currency_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # SmartPAL's own field ("poNos" in raw_json) — confirmed live 2026-10-28, was already present
    # on every row but never surfaced as its own column until the DD Tracker module needed to join
    # invoices back to po_entries.po_no by it.
    po_nos: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)

    # SmartPAL's own "categoryName" field (e.g. "OPEX - CREW EXPENSES") — confirmed live
    # 2026-11-23, was already present in raw_json but never surfaced as its own column. This is
    # the invoice's OWN category, independent of whatever PO it's linked to via po_nos — needed
    # since an invoice can reference a PO that's never scraped at all (crew-category POs are
    # skipped entirely, see po_scraper.py's _EXCLUDED_CATEGORIES) or have no po_nos at all, so
    # po_nos alone isn't a reliable way to tell a crew-category invoice apart from any other. See
    # api/routes/pending_items.py's _compute_pending_items.
    category_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    # SmartPAL's own status text (e.g. "Pending Approval", "Finally Approved", "Rejected") —
    # surfaced as-is in match_status_label, see SoaLineItem docstring.
    status: Mapped[str | None] = mapped_column(Text, nullable=True)

    # SmartPAL's own "paidStatus" field — was already present in raw_json but had no column until
    # DD Tracker's Payment Status needed it (confirmed live 2026-10-30: 'PAID' on ~33% of rows
    # sampled, null otherwise — a simple paid/not-yet-paid flag, no other values seen). See
    # api/routes/dd_tracker.py for how it's surfaced as DD Tracker's Payment Status column.
    paid_status: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Who disputed the invoice, when, and why — not present on the main Invoice List grid at all;
    # only available via a separate per-invoice "Pending List" popup (the clock icon next to each
    # row / on the invoice's own detail page), which exposes the full approval-workflow history.
    # Scraped only for status == "Disputed" rows (see smartpal_invoice_scraper.py) by picking the
    # history entry whose own status is "Disputed" out of that popup's response. Null for every
    # other invoice status.
    disputed_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    disputed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    disputed_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Who most recently acted on this invoice's SmartPAL approval chain, and when — scraped from
    # the same per-invoice "Pending List" popup as disputed_by/_at above, but for a different
    # purpose and a different status (confirmed with the user 2026-11-30): for the 4 AMNS-fleet
    # vessels, SmartPAL's own `status` staying "Approved" does NOT mean it's actually reached the
    # vessel's TSI yet — AMNS runs its own extra internal approval layers (Director-Technical,
    # AMNS Operation Manager, etc., all outside this app's TSI/TA model) on top of that one
    # generic status. An "Approved" AMNS invoice only really becomes the Vessel Manager's turn
    # once the vessel's TA/Purchaser in-charge was the one who most recently acted on it — see
    # api/routes/pending_items.py's _compute_pending_items. Null for every non-AMNS vessel and for
    # every AMNS invoice not currently in "Approved" status (see
    # smartpal_invoice_scraper.py's _scrape_amns_last_actions) — refreshed every scrape run, not
    # sticky like disputed_by.
    last_actioned_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_actioned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Vendor Orders ageing. registered_at / finally_approved_at come from the per-invoice Pending
    # List chain (entries with status "Registered" / "Finally Approved" -> actionDate); paid_at is
    # the Trans. Date of the latest non-reversed PMT voucher linked via payment_invoice_links.
    registered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finally_approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    paid_at: Mapped[date | None] = mapped_column(Date, nullable=True)

    raw_json: Mapped[dict] = mapped_column(JSONB, nullable=False)

    first_scraped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_scraped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
