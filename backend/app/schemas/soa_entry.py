import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import Field

from app.core.enums import SoaMatchSource
from app.schemas.base import CamelModel


class SoaLineItemOut(CamelModel):
    id: uuid.UUID
    soa_document_id: uuid.UUID

    invoice_number: str
    invoice_date: date | None
    amount: Decimal | None
    remaining_amount: Decimal | None
    currency: str | None

    vessel_name_raw: str | None
    vessel_id: uuid.UUID | None
    vessel_name: str | None  # resolved from vessels table, null if unmatched

    match_source: SoaMatchSource
    match_status_label: str | None
    matched_entry_id: uuid.UUID | None
    matched_at: datetime | None

    # Who needs to act next on the matched SmartPAL invoice right now (or who disputed it) — see
    # api/routes/soa_entries.py's _attach_action_details. Null whenever the match isn't a SmartPAL
    # invoice (PIR/INVOICE_MAIL/NONE) or the vessel has no known TSI/TA in-charge.
    action_owner_role: str | None  # TSI | TA | DISPUTED | AMNS_INTERNAL | COMPLETED | None
    action_owner_name: str | None
    disputed_by: str | None
    disputed_at: datetime | None
    disputed_remarks: str | None

    # From the parent soa_documents row (see api/routes/soa_entries.py join) — vendor identity
    # is the SENDER's, never parsed out of the document body (see SoaDocument docstring).
    vendor_name_raw: str | None
    sender_email: str
    sender_domain: str
    # The vendor-identity key used for grouping in the UI (see SoaDocument.canonical_domain
    # docstring) — resolves domain aliases (e.g. Navarino's navarino.gr/navarino.com.cy) to one
    # vendor, unlike sender_domain which is just the raw value as it arrived.
    canonical_domain: str
    has_attachment: bool
    soa_subject: str | None
    soa_received_at: datetime

    created_at: datetime


class SoaMatchSourceCounts(CamelModel):
    smartpal: int
    pir: int
    invoice_mail: int
    local_invoice: int
    # "none" collides with the Python builtin — explicit alias, same pattern as
    # PirDepartmentCounts.all_ (see pir_entry.py).
    none_: int = Field(alias="none")


class SoaKpisOut(CamelModel):
    total_line_items: int
    total_vendors: int
    by_match_source: SoaMatchSourceCounts
    needs_triage_count: int  # match_source == NONE
    total_outstanding_by_currency: dict[str, Decimal]


class SoaRematchResult(CamelModel):
    matched_count: int


class SoaManualUploadResult(CamelModel):
    soa_document_id: uuid.UUID
    line_item_count: int
    unparsed: bool  # true if no recognizable table/header was found (see line_item_extractor.py)


class PaymentStatusRow(CamelModel):
    """One row of the daily SAP "Payment Status" export (already-paid invoices), checked against
    our own records — see api/routes/soa_entries.py's payment-status-check endpoint. Nothing here
    is persisted; this is a one-off report, not a tracked document."""

    doc_ref: str
    vendor_name: str | None
    amount: Decimal | None
    currency: str | None
    doc_date: date | None
    found: bool
    match_source: str  # SMARTPAL | PIR | INVOICE_MAIL | LOCAL_INVOICE | PI_TRACKER | NONE
    match_status_label: str | None


class PaymentStatusCheckResult(CamelModel):
    rows: list[PaymentStatusRow]
    total_rows: int
    found_count: int
    not_found_count: int


class SoaVendorMailPreview(CamelModel):
    """Preview for the "download/mail this vendor's current line items" flow off
    SoaVendorDetailModal — mirrors PreviewPendingSummaryEmailResponse's shape (subject,
    fromMailbox, default recipients, attachment + item count, htmlBody) so the frontend modal
    can follow the exact same preview-then-send pattern as Pending Items' summary email."""

    vendor_label: str
    subject: str
    body: str = ""
    from_mailbox: str
    default_to_emails: list[str]
    default_cc_emails: list[str]
    attachment_filename: str
    items_count: int
    html_body: str


class SoaVendorMailSendRequest(CamelModel):
    subject: str
    body: str | None = None
    to_emails: list[str]
    cc_emails: list[str] = []


class SoaVendorMailSendResult(CamelModel):
    sent: bool
    recipients: list[str]
    cc_recipients: list[str]
    subject: str
    from_mailbox: str
    attachment_filename: str
    items_count: int
