"""Vendor Orders — per tracked vendor: every PO raised, whether goods were received (GRN number on
the PO), the linked invoices, whether each is paid, and ageing (PO created->approved, invoice
registered->finally approved, finally approved->paid). Read-only; gated by its own can_access_vendor_orders flag."""
import re
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import require_module_access
from app.db.session import get_db
from app.models.invoice_registration import InvoiceRegistration
from app.models.po_entry import PoEntry
from app.models.smartpal_invoice_entry import SmartpalInvoiceEntry
from app.models.vendor_master_entry import VendorMasterEntry
from app.models.vendor_tracker_entry import VendorTrackerEntry
from app.schemas.vendor_orders import (
    VendorOrderInvoice,
    VendorOrderPo,
    VendorOrdersDetail,
    VendorOrdersSummary,
    VendorOrdersVendor,
)

router = APIRouter(
    prefix="/vendor-orders",
    tags=["vendor-orders"],
    dependencies=[Depends(require_module_access("vendor_orders"))],
)


def _key(name: str | None) -> str:
    return (name or "").strip().casefold()


def _split_po_nos(po_nos: str | None) -> list[str]:
    return [p for p in re.split(r"[,;\s]+", po_nos or "") if p]


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def _invoice_out(inv: SmartpalInvoiceEntry, reg_fallback: datetime | None, today: date) -> VendorOrderInvoice:
    registered = inv.registered_at or reg_fallback
    fa = inv.finally_approved_at
    paid = inv.paid_at is not None or (inv.paid_status or "").upper() == "PAID"
    approval_days = round((fa - registered).total_seconds() / 86400, 1) if fa and registered else None
    payment_days = (inv.paid_at - fa.date()).days if inv.paid_at and fa else None
    waiting_days = (today - fa.date()).days if fa and not paid else None
    return VendorOrderInvoice(
        smartpal_invoice_id=inv.smartpal_invoice_id,
        invoice_no=inv.invoice_no,
        vendor_invoice_no=inv.vendor_invoice_no,
        amount=inv.amount,
        currency_code=inv.currency_code,
        status=inv.status,
        registered_at=registered,
        finally_approved_at=fa,
        paid=paid,
        paid_at=inv.paid_at,
        approval_days=approval_days,
        payment_days=payment_days,
        waiting_days=waiting_days,
    )


@router.get("/vendors", response_model=list[VendorOrdersVendor])
def list_vendors(search: str | None = Query(default=None), db: Session = Depends(get_db)):
    """Vendors in the Vendor Tracker with their PO counts."""
    rows = (
        db.query(VendorTrackerEntry.vendor_code, VendorMasterEntry.vendor_name)
        .outerjoin(VendorMasterEntry, VendorMasterEntry.vendor_code == VendorTrackerEntry.vendor_code)
        .all()
    )
    counts = {k: c for k, c in db.query(func.lower(func.trim(PoEntry.vendor)), func.count()).group_by(func.lower(func.trim(PoEntry.vendor))).all()}
    needle = (search or "").strip().casefold()
    out = []
    for code, name in rows:
        if needle and needle not in _key(name) and needle not in _key(code):
            continue
        out.append(VendorOrdersVendor(vendor_code=code, vendor_name=name, total_pos=counts.get(_key(name), 0)))
    out.sort(key=lambda v: (-v.total_pos, _key(v.vendor_name or v.vendor_code)))
    return out


@router.get("/{vendor_code}", response_model=VendorOrdersDetail)
def vendor_orders(vendor_code: str, db: Session = Depends(get_db)):
    tracked = db.query(VendorTrackerEntry).filter(VendorTrackerEntry.vendor_code == vendor_code).first()
    if not tracked:
        raise HTTPException(status_code=404, detail="Vendor is not in the Vendor Tracker")
    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == vendor_code).first()
    vendor_name = master.vendor_name if master else None
    name_key = _key(vendor_name)
    today = date.today()

    pos = (
        db.query(PoEntry).filter(func.lower(func.trim(PoEntry.vendor)) == name_key).order_by(PoEntry.created_date.desc().nullslast()).all()
        if name_key
        else []
    )
    invoices = (
        db.query(SmartpalInvoiceEntry).filter(func.lower(func.trim(SmartpalInvoiceEntry.vendor_name)) == name_key).all()
        if name_key
        else []
    )
    reg = {
        sid: at
        for sid, at in db.query(InvoiceRegistration.smartpal_invoice_id, InvoiceRegistration.registered_action_date)
        .filter(InvoiceRegistration.smartpal_invoice_id.in_([i.smartpal_invoice_id for i in invoices] or [0]))
        .all()
    }
    inv_out = {i.smartpal_invoice_id: _invoice_out(i, reg.get(i.smartpal_invoice_id), today) for i in invoices}

    by_po: dict[str, list[VendorOrderInvoice]] = {}
    linked_ids: set[int] = set()
    po_nos = {p.po_no for p in pos}
    for i in invoices:
        for po_no in _split_po_nos(i.po_nos):
            if po_no in po_nos:
                by_po.setdefault(po_no, []).append(inv_out[i.smartpal_invoice_id])
                linked_ids.add(i.smartpal_invoice_id)

    po_out = []
    for p in pos:
        po_out.append(
            VendorOrderPo(
                po_no=p.po_no,
                title=p.title,
                vessel_name=p.vessel_name,
                req_category=p.req_category,
                base_amount=p.base_amount,
                base_currency=p.base_currency,
                approved_status=p.approved_status,
                created_date=p.created_date,
                approved_date=p.approved_date,
                po_approval_days=(p.approved_date - p.created_date).days if p.approved_date and p.created_date else None,
                expected_delivery_date=p.expected_delivery_date,
                received=bool((p.grn_nos or "").strip()),
                grn_nos=p.grn_nos,
                invoice_status=p.invoice_status,
                invoices=by_po.get(p.po_no, []),
            )
        )

    unlinked = [inv_out[i.smartpal_invoice_id] for i in invoices if i.smartpal_invoice_id not in linked_ids]
    all_inv = list(inv_out.values())
    unpaid_waits = [i.waiting_days for i in all_inv if i.waiting_days is not None]
    summary = VendorOrdersSummary(
        total_pos=len(po_out),
        received_pos=sum(1 for p in po_out if p.received),
        pending_receipt_pos=sum(1 for p in po_out if not p.received),
        total_invoices=len(all_inv),
        paid_invoices=sum(1 for i in all_inv if i.paid),
        unpaid_invoices=sum(1 for i in all_inv if not i.paid),
        avg_po_approval_days=_avg([p.po_approval_days for p in po_out if p.po_approval_days is not None]),
        avg_invoice_approval_days=_avg([i.approval_days for i in all_inv if i.approval_days is not None]),
        avg_days_to_pay=_avg([i.payment_days for i in all_inv if i.payment_days is not None]),
        oldest_unpaid_waiting_days=max(unpaid_waits) if unpaid_waits else None,
    )
    return VendorOrdersDetail(
        vendor_code=vendor_code, vendor_name=vendor_name, summary=summary, pos=po_out, unlinked_invoices=unlinked
    )
