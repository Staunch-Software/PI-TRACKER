from datetime import date, datetime
from decimal import Decimal

from app.schemas.base import CamelModel


class PendingItemOut(CamelModel):
    stage: str  # "Requisition" | "Purchase Order" | "Invoice"
    reference_no: str | None
    title: str | None = None
    vessel_name: str | None
    vendor: str | None
    status: str | None
    owner_role: str  # "TSI" | "TA" | "Disputed"
    owner_name: str | None
    ageing_days: int | None
    reference_date: date | None
    priority: str | None = None
    critical: bool | None = None
    department: str | None = None
    req_category: str | None = None
    # Only populated for Invoice-stage rows whose status is "Disputed" — see
    # smartpal_invoice_scraper.py's _scrape_dispute_details. Null for every other item.
    disputed_by: str | None = None
    disputed_at: datetime | None = None
    disputed_remarks: str | None = None
    # Only populated for Invoice-stage rows whose status is "Disputed" (confirmed with the user
    # 2026-11-27 the Disputed table should show the VENDOR's own invoice number, not SmartPAL's
    # internal one, since that's what the Purchase team actually references when chasing a vendor).
    # reference_no stays SmartPAL's internal invoice_no for every Invoice-stage row regardless —
    # it's still the key the dispute-mail endpoints look the invoice up by.
    vendor_invoice_no: str | None = None
    # Only populated for Purchase-Order-stage rows with owner_role == "Open PO" (confirmed with
    # the user 2026-11-30). Joined live from smartpal_invoice_entries by its po_nos field against
    # this PO's po_no (same join dd_tracker.py already uses) — a PO can have more than one invoice
    # against it (partial invoicing), so invoice_amount is the SUM of every linked invoice's
    # amount and invoice_count says how many there were. amount_difference (po_amount minus
    # invoice_amount) is only populated when every linked invoice shares one currency and it
    # matches po_currency — left null rather than risk subtracting across currencies.
    po_amount: Decimal | None = None
    po_currency: str | None = None
    invoice_present: bool | None = None
    invoice_count: int | None = None
    invoice_amount: Decimal | None = None
    invoice_currency: str | None = None
    amount_difference: Decimal | None = None


class PendingItemsFilterOptions(CamelModel):
    vessel_name: list[str]
    stage: list[str]
    owner_name: list[str]
    status: list[str]


class PendingItemsCountEntry(CamelModel):
    """One (stage, owner_role) combination's row count — drives the tab/sub-tab badges on the
    frontend, e.g. "Requisition" tab > "TSI Pending" sub-tab shows this count."""

    stage: str
    owner_role: str
    count: int


class PendingVesselCount(CamelModel):
    vessel_name: str
    count: int


class PendingOwnerBreakdown(CamelModel):
    owner_name: str
    owner_role: str  # "TSI" | "TA"
    total_count: int
    vessels: list[PendingVesselCount]


class PendingStageBreakdown(CamelModel):
    stage: str
    total: int
    tsi_total: int
    ta_total: int
    owners: list[PendingOwnerBreakdown]


class PendingDashboardVesselRow(CamelModel):
    vessel_name: str
    requisition_count: int
    po_count: int
    invoice_count: int
    total_count: int
    weekly_trend: list[int | None] = []
    weekly_trend_statuses: list[str] = []
    trend_diff: int = 0
    trend_status: str = "neutral"


class PendingDashboardOwnerGroup(CamelModel):
    owner_name: str
    owner_role: str  # "TSI" | "TA"
    requisition_total: int
    po_total: int
    invoice_total: int
    total_count: int
    vessels: list[PendingDashboardVesselRow]
    weekly_trend: list[int | None] = []
    weekly_trend_statuses: list[str] = []
    trend_diff: int = 0
    trend_status: str = "neutral"


class PendingDashboardTotals(CamelModel):
    requisition_total: int
    po_total: int
    invoice_total: int
    grand_total: int
    weekly_trend: list[int | None] = []
    weekly_trend_statuses: list[str] = []
    trend_diff: int = 0
    trend_status: str = "neutral"


class PendingDashboardSummaryResponse(CamelModel):
    tsi_groups: list[PendingDashboardOwnerGroup]
    ta_groups: list[PendingDashboardOwnerGroup]
    tsi_totals: PendingDashboardTotals
    ta_totals: PendingDashboardTotals
    fleet_totals: PendingDashboardTotals
    week_labels: list[str] = []


class PendingStageSummaryVesselRow(CamelModel):
    vessel_name: str
    above_90_count: int
    between_30_90_count: int
    below_30_count: int
    total_count: int
    weekly_trend: list[int | None] = []
    weekly_trend_statuses: list[str] = []
    trend_diff: int = 0
    trend_status: str = "neutral"


class PendingStageSummaryOwnerGroup(CamelModel):
    owner_name: str
    owner_role: str  # "TSI" | "TA"
    above_90_total: int
    between_30_90_total: int
    below_30_total: int
    total_count: int
    vessels: list[PendingStageSummaryVesselRow]
    weekly_trend: list[int | None] = []
    weekly_trend_statuses: list[str] = []
    trend_diff: int = 0
    trend_status: str = "neutral"


class PendingStageSummaryTotals(CamelModel):
    above_90_total: int
    between_30_90_total: int
    below_30_total: int
    grand_total: int
    weekly_trend: list[int | None] = []
    weekly_trend_statuses: list[str] = []
    trend_diff: int = 0
    trend_status: str = "neutral"


class PendingStageSummaryResponse(CamelModel):
    stage: str
    sub_filter: str = "all"  # "all" | "critical" | "ageing_90"
    tsi_groups: list[PendingStageSummaryOwnerGroup]
    ta_groups: list[PendingStageSummaryOwnerGroup]
    tsi_totals: PendingStageSummaryTotals
    ta_totals: PendingStageSummaryTotals
    fleet_totals: PendingStageSummaryTotals
    week_labels: list[str] = []


class SendPendingSummaryEmailRequest(CamelModel):
    role: str = "ALL"  # "ALL", "TSI", "TA"
    stage: str | None = None
    critical: bool | None = None
    ageing_90: bool | None = None
    test_email: str | None = None
    subject: str | None = None
    body: str | None = None
    to_emails: list[str] | None = None
    cc_emails: list[str] | None = None


class SendPendingSummaryEmailResponse(CamelModel):
    sent: bool
    role: str
    stage: str | None
    recipients: list[str]
    cc_recipients: list[str] = []
    subject: str
    from_mailbox: str
    attachment_filename: str
    attachment_filenames: list[str] = []
    items_count: int


class PreviewPendingSummaryEmailResponse(CamelModel):
    role: str
    stage: str | None
    subject: str
    body: str = ""
    from_mailbox: str
    default_to_emails: list[str]
    default_cc_emails: list[str] = []
    attachment_filename: str
    attachment_filenames: list[str] = []
    items_count: int
    html_body: str


class InvoiceDisputeMailPreviewRequest(CamelModel):
    invoice_no: str


class InvoiceDisputeMailPreviewResponse(CamelModel):
    invoice_no: str
    vessel_name: str | None
    vendor_name: str | None
    subject: str
    body: str
    default_to_emails: list[str]
    vendor_email_found: bool
    from_mailbox: str


class SendInvoiceDisputeMailRequest(CamelModel):
    invoice_no: str
    subject: str
    body: str
    to_emails: list[str]
    cc_emails: list[str] | None = None


class SendInvoiceDisputeMailResponse(CamelModel):
    sent: bool
    recipients: list[str]
    cc_recipients: list[str] = []
    subject: str
    from_mailbox: str


class VesselPrReviewEmailRequest(CamelModel):
    vessel_name: str
    pr_type: str = "ageing_90"  # "all" | "critical" | "ageing_90"
    role: str = "ALL"  # "ALL" | "TSI" | "TA"
    subject: str | None = None
    body: str | None = None
    to_emails: list[str] | None = None
    cc_emails: list[str] | None = None
    test_email: str | None = None


class PreviewVesselPrReviewEmailResponse(CamelModel):
    vessel_name: str
    pr_type: str
    subject: str
    body: str = ""
    from_mailbox: str
    default_to_emails: list[str]
    default_cc_emails: list[str] = []
    items_count: int
    items: list[PendingItemOut]
    html_body: str
    attachment_filename: str


class VendorPaymentCurrencyTotal(CamelModel):
    currency: str
    paid_amount: Decimal
    unpaid_amount: Decimal
    total_amount: Decimal


class VendorPaymentVendorRow(CamelModel):
    vendor_name: str
    invoice_count: int
    paid_invoice_count: int
    unpaid_invoice_count: int
    currency_totals: list[VendorPaymentCurrencyTotal]
    # The currency with the largest total_amount for this vendor, and paid_amount / total_amount
    # (as a 0-100 percent) within just that currency — drives the Dashboard view's single paid/
    # unpaid bar per vendor card. Deliberately NOT a cross-currency figure (no INR/USD conversion
    # anywhere in this app); the Detailed view's per-currency columns are the source of truth.
    primary_currency: str | None = None
    paid_percent: float | None = None
    # Which of the 8 standard vendor-detail fields (Email/Mobile/Address + 5 SmartPAL Bank Details
    # tab fields — IBAN is no longer mandatory, see vendor_details_all_fields) are missing for this
    # vendor — same field definition Vendor Management's own "Vendor Details"/"Bank Details Status"
    # columns use. Empty list = all present. A vendor name here that can't be matched to
    # vendor_master_entries is treated as fully missing, same stance vendor_management.py takes for
    # an untracked vendor.
    vendor_details_missing_fields: list[str] = []
    # This vendor's exact ordered 8-label set — only the Account Number label varies ("Account
    # Number" vs "Account Number / IBAN", see pending_items.py's _vendor_account_number_label), so
    # the frontend can't use one fixed label list for every vendor anymore.
    vendor_details_all_fields: list[str] = []
    # All of this vendor's currencies converted to USD at the cached live rate (see
    # services/fx_rates.py). Null when no rate source is reachable; if only some currencies lack a
    # rate the figures cover the convertible ones and usd_missing_currencies names the rest.
    paid_usd: Decimal | None = None
    unpaid_usd: Decimal | None = None
    total_usd: Decimal | None = None
    usd_missing_currencies: list[str] = []


class VendorPaymentFleetTotals(CamelModel):
    vendor_count: int
    invoice_count: int
    paid_invoice_count: int = 0
    unpaid_invoice_count: int = 0
    currency_totals: list[VendorPaymentCurrencyTotal]
    paid_usd: Decimal | None = None
    unpaid_usd: Decimal | None = None
    total_usd: Decimal | None = None
    usd_missing_currencies: list[str] = []


class VendorPaymentSummaryResponse(CamelModel):
    fleet: str  # "amns" | "other"
    vendors: list[VendorPaymentVendorRow]
    totals: VendorPaymentFleetTotals
    fx_rates_as_of: str | None = None  # provider's rate date; null when rates are unavailable


class SendVesselPrReviewEmailResponse(CamelModel):
    sent: bool
    vessel_name: str
    pr_type: str
    recipients: list[str]
    cc_recipients: list[str] = []
    subject: str
    from_mailbox: str
    attachment_filename: str
    items_count: int



