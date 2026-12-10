import uuid
from datetime import date, datetime

from pydantic import EmailStr, Field

from app.schemas.base import CamelModel

_TEXT_MAX = 500


class VendorMasterLookupResult(CamelModel):
    vendor_code: str
    vendor_name: str | None
    vendor_type: str | None
    email: str | None
    currency: str | None
    city: str | None
    country: str | None
    state: str | None


class VendorTrackerEntryCreate(CamelModel):
    vendor_code: str = Field(min_length=1, max_length=_TEXT_MAX)


class VendorBankDetailOut(CamelModel):
    id: uuid.UUID
    beneficiary_name: str | None
    branch_name: str | None
    bank_name: str | None
    country: str | None
    bank_code: str | None
    currency: str | None
    account_number: str | None
    iban: str | None
    swift_code: str | None
    aba_no: str | None
    is_default: bool
    is_active: bool


class VendorAttachmentSummaryOut(CamelModel):
    id: uuid.UUID
    file_name: str
    content_type: str | None = None
    size_bytes: int = 0
    source: str  # "smartpal" or "bank"
    download_url: str


class VendorTrackerEntryOut(CamelModel):
    # Nullable: an "All Vendors" tab row for a vendor with no vendor_tracker_entries row yet has
    # no id — every row action lazily creates one via ensure-tracking on first use (see
    # api/routes/vendor_management.py). A "DD Vendors" tab row always has a real id.
    id: uuid.UUID | None = None
    seq_no: int | None = None
    vendor_code: str
    is_dd_vendor: bool = False

    bank_details_status: str
    bank_request_sent_at: datetime | None
    bank_request_sent_by_name: str | None = None
    bank_details_received_at: datetime | None
    bank_details_received_by_name: str | None = None
    bank_details_updated_at: datetime | None
    bank_details_updated_by_name: str | None = None

    bank_beneficiary_name: str | None
    bank_name: str | None
    bank_branch_name: str | None
    bank_account_number: str | None
    bank_iban: str | None
    bank_swift_code: str | None

    bank_verification_completed: bool
    bank_verification_completed_by_name: str | None = None
    bank_verification_completed_at: datetime | None

    # Null for an id-less "All Vendors" row with no tracker entry yet, same reasoning as id above.
    created_at: datetime | None = None
    updated_at: datetime | None = None

    # ── Live-joined from vendor_master_entries by vendor_code (see api/routes/vendor_management.py)
    # — never stored on this row. None when the detail scrape hasn't completed yet (see
    # detail_scrape_pending) or the vendor was removed from SmartPAL.
    vendor_name: str | None = None
    vendor_type: str | None = None
    vendor_email: str | None = None
    vendor_phone_1: str | None = None
    vendor_address: str | None = None
    vendor_city: str | None = None
    vendor_country: str | None = None
    vendor_state: str | None = None

    # True while the vendor's on-demand detail scrape (contacts/bank/attachments) hasn't completed
    # yet — drives the frontend's "Refreshing from SmartPAL…" state.
    detail_scrape_pending: bool = True
    # Email + Address + Phone 1 all present — the three mandatory "Vendor Details" fields.
    has_mandatory_details: bool = False
    # Count of live vendor_bank_details rows scraped from SmartPAL for this vendor (separate from
    # the manually-keyed bank_* override fields above).
    bank_details_count: int = 0
    # Whether the vendor's representative (default, else first) SmartPAL bank row has all 5
    # mandatory fields filled — drives the "Verification Complete" gate (see
    # api/routes/vendor_management.py's mark_verification_completed) and the Bank Details Status
    # column's own field checklist. Separate from has_mandatory_details (vendor-level
    # email/phone/address) and from the manually-keyed bank_* fields above. IBAN is no longer one
    # of the mandatory fields (2026-12-10) — see bank_details_in_pal_field_labels for how it still
    # surfaces, folded into the Account Number row's label when present.
    bank_details_in_pal_complete: bool = False
    bank_details_in_pal_missing_fields: list[str] = []
    # This vendor's exact ordered 5-label set for the Bank Details Status checklist — only the
    # Account Number label varies ("Account Number" vs "Account Number / IBAN", see
    # api/routes/vendor_management.py's _account_number_label), so the frontend can't use a single
    # fixed label list anymore.
    bank_details_in_pal_field_labels: list[str] = []
    attachments: list[VendorAttachmentSummaryOut] = []


class VendorBankRequestPreview(CamelModel):
    """Editable draft shown in the "Send Bank Details Request" preview modal before it's sent."""

    to_email: str
    cc_emails: list[str] = []
    subject: str
    body: str


class VendorBankRequestSend(CamelModel):
    to: list[EmailStr] = Field(min_length=1)
    cc: list[EmailStr] = []
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1)
    from_mailbox: str = Field(min_length=1, max_length=320)


class VendorVerificationReminderPreview(CamelModel):
    """Editable draft shown in the "Send Verification Reminder" preview modal before it's sent."""

    to_email: str
    cc_emails: list[str] = []
    subject: str
    body: str


class VendorVerificationReminderSend(CamelModel):
    to: list[EmailStr] = Field(min_length=1)
    cc: list[EmailStr] = []
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1)


class VendorTrackerEntryDetailOut(CamelModel):
    """Full detail view for a single tracked vendor — the live Vendor Contacts sub-grid and the
    live SmartPAL Bank Details rows, read-only, separate from the editable override fields."""

    contacts: list[dict] = []
    bank_details: list[VendorBankDetailOut] = []


class VendorVesselBreakdownOut(CamelModel):
    vessel_name: str
    po_count: int


class VendorActivityOut(CamelModel):
    """One row per SmartPAL vendor master entry, with PO-placement activity computed live from
    po_entries — the "Active / Inactive Vendors" tab (see api/routes/vendor_management.py's
    get_vendor_activity). "Active" means at least one po_entries row's own vendor (free-text
    display name — there's no reliable vendor_code on PO rows to join against) matches this
    vendor's name, case/whitespace-insensitively; "Inactive" means zero."""

    vendor_code: str
    vendor_name: str | None
    vendor_type: str | None
    email: str | None
    # Best available contact number — vendor_master_entries.phone_1, falling back to phone_2, then
    # to the first Vendor Contacts sub-grid entry with a mobile/tel on file (see
    # api/routes/vendor_management.py's _vendor_contact_number). Both phone_1/phone_2 and the
    # contacts sub-grid are detail-scrape-only columns, so this is None for any vendor that's
    # never been added to the tracker (no on-demand detail scrape has run for it yet).
    contact_number: str | None = None
    city: str | None
    country: str | None
    currency: str | None

    is_active: bool
    total_pos: int = 0
    latest_po_no: str | None = None
    latest_po_date: date | None = None
    vessel_breakdown: list[VendorVesselBreakdownOut] = []


class VendorDetailBulkScrapeRunOut(CamelModel):
    """Progress of a "Scrape All Vendor Details" run (All Vendors tab) — see
    services/vendor_master_scraper/detail_scraper.py's run_bulk_detail_scrape()."""

    id: uuid.UUID
    status: str
    mode: str = "gaps"  # "gaps" (never-scraped only) or "force" (every vendor, re-scraped)
    total: int
    completed: int
    succeeded: int
    failed: int
    current_vendor_code: str | None
    started_at: datetime
    started_by_name: str | None = None
    finished_at: datetime | None
