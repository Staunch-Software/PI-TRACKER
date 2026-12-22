from datetime import date, datetime
from decimal import Decimal

from app.schemas.base import CamelModel


class VendorOrdersVendor(CamelModel):
    vendor_code: str
    vendor_name: str | None
    total_pos: int


class VendorOrderInvoice(CamelModel):
    smartpal_invoice_id: int
    invoice_no: str | None
    vendor_invoice_no: str | None
    amount: Decimal | None
    currency_code: str | None
    status: str | None
    registered_at: datetime | None
    finally_approved_at: datetime | None
    paid: bool
    paid_at: date | None
    approval_days: float | None  # registered -> finally approved
    payment_days: int | None  # finally approved -> paid (still-unpaid: days waiting so far, see waiting_days)
    waiting_days: int | None  # finally approved -> today, only while unpaid


class VendorOrderPo(CamelModel):
    po_no: str
    title: str | None
    vessel_name: str | None
    req_category: str | None
    base_amount: Decimal | None
    base_currency: str | None
    approved_status: str | None
    created_date: date | None
    approved_date: date | None
    po_approval_days: int | None  # created -> approved
    expected_delivery_date: date | None
    received: bool
    grn_nos: str | None
    invoice_status: str | None
    invoices: list[VendorOrderInvoice]


class VendorOrdersSummary(CamelModel):
    total_pos: int
    received_pos: int
    pending_receipt_pos: int
    total_invoices: int
    paid_invoices: int
    unpaid_invoices: int
    avg_po_approval_days: float | None
    avg_invoice_approval_days: float | None
    avg_days_to_pay: float | None
    oldest_unpaid_waiting_days: int | None


class VendorOrdersDetail(CamelModel):
    vendor_code: str
    vendor_name: str | None
    summary: VendorOrdersSummary
    pos: list[VendorOrderPo]
    unlinked_invoices: list[VendorOrderInvoice]  # vendor's invoices whose po_nos match none of the listed POs
