from html import escape as _html_escape
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
import openpyxl
from openpyxl import Workbook
from openpyxl.drawing.image import Image as OpenpyxlImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink
from PIL import Image as PILImage, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_module_access, require_roles
from app.core.enums import UserRole
from app.db.session import get_db
from app.models.approved_invoice_entry import ApprovedInvoiceEntry
from app.models.excluded_category_po import ExcludedCategoryPo
from app.models.po_entry import PoEntry
from app.models.pr_entry import PrEntry
from app.models.smartpal_invoice_entry import SmartpalInvoiceEntry
from app.models.pending_weekly_snapshot import PendingWeeklySnapshot
from app.models.user import User
from app.models.vendor_bank_detail import VendorBankDetail
from app.models.vendor_master_entry import VendorMasterEntry
from app.services import vessel_owners
from app.services.fx_rates import FxSnapshot, get_fx_snapshot
from app.services.vendor_payment_export import VendorPaymentInvoiceItem, build_vendor_payment_workbook
from app.services.pi_reminder_mailer import send_mail, validate_recipient_emails
from app.services.po_scraper.scraper import _EXCLUDED_CATEGORIES, _normalize_category
from app.schemas.common import PaginatedResult
from app.schemas.pending_items import (
    InvoiceDisputeMailPreviewRequest,
    InvoiceDisputeMailPreviewResponse,
    PendingDashboardOwnerGroup,
    PendingDashboardSummaryResponse,
    PendingDashboardTotals,
    PendingDashboardVesselRow,
    PendingItemOut,
    PendingItemsCountEntry,
    PendingItemsFilterOptions,
    PendingOwnerBreakdown,
    PendingStageBreakdown,
    PendingStageSummaryOwnerGroup,
    PendingStageSummaryResponse,
    PendingStageSummaryTotals,
    PendingStageSummaryVesselRow,
    PendingVesselCount,
    PreviewPendingSummaryEmailResponse,
    SendInvoiceDisputeMailRequest,
    SendInvoiceDisputeMailResponse,
    SendPendingSummaryEmailRequest,
    SendPendingSummaryEmailResponse,
    VesselPrReviewEmailRequest,
    PreviewVesselPrReviewEmailResponse,
    SendVesselPrReviewEmailResponse,
    VendorPaymentCurrencyTotal,
    VendorPaymentFleetTotals,
    VendorPaymentSummaryResponse,
    VendorPaymentVendorRow,
)

_STAGES = ("Requisition", "Purchase Order", "Invoice")
_OWNER_ROLES = ("TSI", "TA")
# Display-only names for the internal 'TSI'/'TA' role keys (kept as-is everywhere else - query
# params, User.rank, and every internal comparison in this module still use 'TSI'/'TA'). This is
# what a human actually reads in a generated Excel report or email body.
ROLE_DISPLAY_NAMES = vessel_owners.ROLE_DISPLAY_NAMES
# "Disputed" (Invoice stage) and "Open PO" (Purchase Order stage) are each their own separate
# bucket, not folded into either team's normal pending queue — confirmed with the user 2026-11-26
# (Disputed) and 2026-11-27 (Open PO). Kept out of _OWNER_ROLES (used for the TSI/TA-only counts
# tab loop and the vessel-trend dashboard summary) and handled as their own addition wherever
# needed.
_DISPUTED_ROLE = "Disputed"
_OPEN_PO_ROLE = "Open PO"
_ALL_OWNER_ROLES_WITH_DISPUTED = _OWNER_ROLES + (_DISPUTED_ROLE, _OPEN_PO_ROLE)

router = APIRouter(
    prefix="/pending-items",
    tags=["pending-items"],
    dependencies=[Depends(require_module_access("pending_items"))],
)

_writers = require_roles(UserRole.ADMIN, UserRole.EDITOR)


def _validate_recipients(recipients: list[str], cc_recipients: list[str]) -> None:
    err = validate_recipient_emails(recipients + cc_recipients)
    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

# Vessel -> (TSI, TA) assignment and the AMNS-fleet set — loaded dynamically from the
# `vessels` + `users` tables via app/services/vessel_owners.py. A vessel with no TSI/TA
# assigned contributes no rows to this report.
_AMNS_VESSEL_NAMES_UPPER = vessel_owners.AMNS_VESSEL_NAMES_UPPER

# Vessel master email mapping for technical review inquiries
_VESSEL_MASTER_EMAILS: dict[str, str] = {
    "GCL NARMADA": "master.gclnarmada@ozellar.com",
    "GCL SABARMATI": "master.gclsabarmati@ozellar.com",
    "GCL TAPI": "master.gcltapi@ozellar.com",
    "GCL GANGA": "master.gclganga@ozellar.com",
    "GCL YAMUNA": "master.gclyamuna@ozellar.com",
    "GCL SARASWATI": "master.gclsaraswati@ozellar.com",
    "GCL FOS": "master.gclfos@ozellar.com",
    "AMNSI MAXIMUS": "master.amnsimaximus@ozellar.com",
    "AMNSI STALLION": "master.amnsistallion@ozellar.com",
    "AMNS POLAR": "master.amnspolar@ozellar.com",
    "AMNS TUFMAX": "master.amnstufmax@ozellar.com",
    "AM KIRTI": "master.amkirti@ozellar.com",
    "AM TARANG": "master.amtarang@ozellar.com",
    "AM UMANG": "master.amumang@ozellar.com",
}


def _get_vessel_master_email(vessel_name: str) -> str:
    v_clean = vessel_name.strip().upper()
    if v_clean in _VESSEL_MASTER_EMAILS:
        return _VESSEL_MASTER_EMAILS[v_clean]
    slug = v_clean.lower().replace(" ", "").replace("-", "")
    return f"master.{slug}@ozellar.com"

# "Finally Approved" is a terminal state — fully done, not pending for anyone — confirmed with
# the user 2026-11-15 it must NOT be lumped in with plain "Approved" (which still has an open
# TSI/TA action against it). So it's deliberately excluded from both sets below: rows in that
# status are dropped entirely from this report across all three stages.
_PENDING_STATUSES = {"Pending"}
_APPROVED_STATUSES = {"Approved"}


def _owner(
    owners_map: dict[str, vessel_owners.VesselOwnerInfo],
    vessel_name: str | None,
    pending_side_role: str,
) -> tuple[str, str | None]:
    """pending_side_role is the role ('TSI' or 'TA') that owns the item while it's on the
    "pending" side of a stage; the other role owns it once that stage is approved. Returns
    (owner_role, owner_name) — owner_name is None for a vessel without an assigned owner."""
    return vessel_owners.owner_from_map(owners_map, vessel_name, pending_side_role)


def _ageing(reference_date: date | None) -> int | None:
    if not reference_date:
        return None
    return (date.today() - reference_date).days


def _compute_pending_items(
    db: Session,
    owners_map: dict[str, vessel_owners.VesselOwnerInfo] | None = None,
) -> list[PendingItemOut]:
    if owners_map is None:
        owners_map = vessel_owners.load_vessel_owners(db)
    items: list[PendingItemOut] = []

    # Requisition: Pending -> TSI's job (ageing since created); Approved -> TA's job (ageing
    # since it was approved, i.e. since it became TA's job). Finally Approved is excluded
    # entirely — see _APPROVED_STATUSES.
    prs = (
        db.query(PrEntry)
        .filter(PrEntry.approval_flag.in_(_PENDING_STATUSES | _APPROVED_STATUSES))
        .all()
    )
    for pr in prs:
        # Defense-in-depth against the same crew categories po_scraper.py already excludes at
        # scrape time (CREWING / CREW WAGES / CREW EXPENSES and their NB/PD/DD/OPEX variants) —
        # confirmed with the user 2026-11-23 these were still showing up in the TSI/TA Pending
        # dashboard, almost certainly historical rows scraped before that exclusion rule existed
        # and never cleaned up. Re-checking here means this dashboard is correct regardless of
        # whether pr_entries/po_entries still carries any such stale rows.
        if _normalize_category(pr.req_category) in _EXCLUDED_CATEGORIES:
            continue
        is_pending = pr.approval_flag in _PENDING_STATUSES
        owner_role, owner_name = _owner(owners_map, pr.vessel_name, "TSI" if is_pending else "TA")
        if owner_name is None:
            continue
        reference_date = pr.created_date if is_pending else (pr.approved_date or pr.created_date)
        items.append(
            PendingItemOut(
                stage="Requisition",
                reference_no=pr.requisition_no,
                title=pr.title,
                vessel_name=pr.vessel_name.strip().upper() if pr.vessel_name else None,
                vendor=None,
                status=pr.approval_flag,
                owner_role=owner_role,
                owner_name=owner_name,
                ageing_days=pr.pending_since if is_pending and pr.pending_since is not None else _ageing(reference_date),
                reference_date=reference_date,
                priority=pr.priority,
                critical=pr.critical,
                department=pr.department,
                req_category=pr.req_category,
            )
        )

    # Purchase Order: Pending -> TA's job; Approved -> TSI's job. Finally Approved excluded.
    #
    # Open PO is its own separate bucket (confirmed with the user 2026-11-27, same stance as
    # Disputed invoices below) — SmartPAL's own "Open POs" tab status is independent of
    # approved_status (po_scraper._run_open_po refreshes po_entries.is_open_po every scrape run;
    # these are mostly "Finally Approved" POs not yet invoiced/closed, which the TSI/TA
    # Pending/Approved query below would otherwise exclude entirely — see _APPROVED_STATUSES).
    # Collected first so its po_nos can be excluded from the normal TSI/TA loop, avoiding a PO
    # that's somehow both "Open" and still mid-approval showing up twice.
    open_po_nos: set[str] = set()
    open_pos = db.query(PoEntry).filter(PoEntry.is_open_po.is_(True)).all()

    # Invoice-present / PO vs invoice amount columns (confirmed with the user 2026-11-30, Open PO
    # bucket only) — joined by smartpal_invoice_entries.po_nos against this PO's po_no, same join
    # dd_tracker.py already uses. Batched up front (one query for every open PO) rather than
    # per-row, and grouped into a list per po_no rather than dd_tracker's "keep most recent" — a PO
    # can have more than one invoice against it (partial invoicing), and here we actually need to
    # sum all of them rather than show just one.
    open_po_invoices: dict[str, list[SmartpalInvoiceEntry]] = defaultdict(list)
    if open_pos:
        invoice_rows = (
            db.query(SmartpalInvoiceEntry)
            .filter(SmartpalInvoiceEntry.po_nos.in_([po.po_no for po in open_pos]))
            .all()
        )
        for inv in invoice_rows:
            if inv.po_nos:
                open_po_invoices[inv.po_nos].append(inv)

    for po in open_pos:
        if _normalize_category(po.req_category) in _EXCLUDED_CATEGORIES:
            continue
        _, owner_name = _owner(owners_map, po.vessel_name, "TA")
        if owner_name is None:
            continue
        open_po_nos.add(po.po_no)
        reference_date = po.approved_date or po.created_date

        linked_invoices = open_po_invoices.get(po.po_no, [])
        invoice_amount = None
        invoice_currency = None
        amount_difference = None
        if linked_invoices:
            amounts = [inv.amount for inv in linked_invoices if inv.amount is not None]
            invoice_amount = sum(amounts) if amounts else None
            currencies = {inv.currency_code for inv in linked_invoices if inv.currency_code}
            invoice_currency = next(iter(currencies)) if len(currencies) == 1 else None
            if (
                invoice_amount is not None
                and invoice_currency is not None
                and po.base_currency is not None
                and invoice_currency == po.base_currency
                and po.base_amount is not None
            ):
                amount_difference = po.base_amount - invoice_amount

        items.append(
            PendingItemOut(
                stage="Purchase Order",
                reference_no=po.po_no,
                title=po.title,
                vessel_name=po.vessel_name.strip().upper() if po.vessel_name else None,
                vendor=po.vendor,
                status=po.approved_status,
                owner_role=_OPEN_PO_ROLE,
                owner_name=owner_name,
                ageing_days=_ageing(reference_date),
                reference_date=reference_date,
                priority=po.priority,
                critical=po.critical,
                department=None,
                req_category=po.req_category,
                po_amount=po.base_amount,
                po_currency=po.base_currency,
                invoice_present=bool(linked_invoices),
                invoice_count=len(linked_invoices),
                invoice_amount=invoice_amount,
                invoice_currency=invoice_currency,
                amount_difference=amount_difference,
            )
        )

    pos = (
        db.query(PoEntry)
        .filter(PoEntry.approved_status.in_(_PENDING_STATUSES | _APPROVED_STATUSES))
        .all()
    )
    for po in pos:
        if po.po_no in open_po_nos:
            continue
        if _normalize_category(po.req_category) in _EXCLUDED_CATEGORIES:
            continue
        is_pending = po.approved_status in _PENDING_STATUSES
        owner_role, owner_name = _owner(owners_map, po.vessel_name, "TA" if is_pending else "TSI")
        if owner_name is None:
            continue
        reference_date = po.created_date if is_pending else (po.approved_date or po.created_date)
        items.append(
            PendingItemOut(
                stage="Purchase Order",
                reference_no=po.po_no,
                title=po.title,
                vessel_name=po.vessel_name.strip().upper() if po.vessel_name else None,
                vendor=po.vendor,
                status=po.approved_status,
                owner_role=owner_role,
                owner_name=owner_name,
                ageing_days=po.pending_days if is_pending and po.pending_days is not None else _ageing(reference_date),
                reference_date=reference_date,
                priority=po.priority,
                critical=po.critical,
                department=None,
                req_category=po.req_category,
            )
        )

    # Invoice: Pending (Approval) -> TA's job; Approved -> TSI's job. Finally Approved excluded.
    # No "approved date" column exists on this table, so both sides age from invoice_date.
    #
    # Invoices have no req_category of their own (confirmed with the user 2026-11-23 — crew-
    # category POs are never stored in po_entries at all, so there was no way to tell an invoice
    # linked to one apart from any other invoice). excluded_category_pos is a lightweight lookup
    # po_scraper.py populates whenever it skips a crew-category PO at scrape time (see
    # _record_excluded_category_po) — any invoice whose po_nos references one of those is dropped
    # here the same way crew-category PRs/POs already are above.
    excluded_po_nos = {r[0] for r in db.query(ExcludedCategoryPo.po_no).all()}

    invoices = (
        db.query(SmartpalInvoiceEntry)
        .filter(
            (SmartpalInvoiceEntry.status.ilike("Pending%"))
            | (SmartpalInvoiceEntry.status.in_(_APPROVED_STATUSES))
            | (SmartpalInvoiceEntry.status == _DISPUTED_ROLE)
        )
        .all()
    )
    for inv in invoices:
        # Primary signal: the invoice's OWN category (SmartPAL's "categoryName", confirmed live
        # 2026-11-23 to be present on every invoice regardless of whether it has a po_nos link at
        # all). The po_nos/excluded_category_pos lookup below is a secondary backup for any
        # invoice scraped before category_name existed as a column (null until its next scrape).
        if _normalize_category(inv.category_name) in _EXCLUDED_CATEGORIES:
            continue
        if inv.po_nos and any(p.strip() in excluded_po_nos for p in inv.po_nos.split(",")):
            continue

        is_disputed = inv.status == _DISPUTED_ROLE
        if is_disputed:
            # Disputed invoices are their own bucket (confirmed with the user 2026-11-26) rather
            # than TSI's or TA's pending queue — still attributed to the vessel's TA in-charge for
            # filtering/context (vendor disputes are typically chased up by TA), but owner_role is
            # kept distinct so it never gets counted into the TSI/TA Pending totals.
            _, owner_name = _owner(owners_map, inv.vessel_name, "TA")
            owner_role = _DISPUTED_ROLE
        else:
            is_pending = bool(inv.status) and inv.status.lower().startswith("pending")
            if is_pending:
                owner_role, owner_name = _owner(owners_map, inv.vessel_name, "TA")
            else:
                # Approved -> normally TSI's job (same as every other vessel below), EXCEPT the 4
                # AMNS-fleet vessels (confirmed with the user 2026-11-30): AMNS runs its own extra
                # internal approval layers (Director-Technical, AMNS Operation Manager, etc., all
                # outside this app's TSI/TA model) on top of SmartPAL's own generic "Approved"
                # status, so an "Approved" AMNS invoice isn't necessarily actually with the
                # vessel's TSI yet. It only really becomes the Vessel Manager's turn once the
                # vessel's TA/Purchaser in-charge was the one who most recently acted on it (see
                # smartpal_invoice_entries.last_actioned_by / smartpal_invoice_scraper.py's
                # _scrape_amns_last_actions). If it's not, this invoice is genuinely sitting with
                # someone this app doesn't track — skip it entirely rather than show it as
                # TSI-pending when it isn't. Purchaser (TA) pending above is untouched.
                vessel_upper = (inv.vessel_name or "").strip().upper()
                if vessel_upper in _AMNS_VESSEL_NAMES_UPPER:
                    info = owners_map.get(vessel_upper)
                    if not info or not vessel_owners.matches_actor(info.ta_name, info.ta_email, inv.last_actioned_by):
                        continue
                    owner_role, owner_name = "TSI", info.tsi_name
                else:
                    owner_role, owner_name = _owner(owners_map, inv.vessel_name, "TSI")
        if owner_name is None:
            continue
        items.append(
            PendingItemOut(
                stage="Invoice",
                reference_no=inv.invoice_no or inv.vendor_invoice_no,
                title=None,
                vessel_name=inv.vessel_name.strip().upper() if inv.vessel_name else None,
                vendor=inv.vendor_name,
                status=inv.status,
                owner_role=owner_role,
                owner_name=owner_name,
                ageing_days=_ageing(inv.invoice_date),
                reference_date=inv.invoice_date,
                disputed_by=inv.disputed_by if is_disputed else None,
                disputed_at=inv.disputed_at if is_disputed else None,
                disputed_remarks=inv.disputed_remarks if is_disputed else None,
                vendor_invoice_no=inv.vendor_invoice_no if is_disputed else None,
            )
        )

    return items


def _filtered(
    items: list[PendingItemOut],
    search: str | None,
    vessel_name: list[str] | None,
    stage: list[str] | None,
    owner_role: list[str] | None,
    owner_name: list[str] | None,
    ageing_bracket: str | None = None,
    critical: bool | None = None,
) -> list[PendingItemOut]:
    s_clean = search.strip().lower() if isinstance(search, str) and search.strip() else None
    v_clean = [v.strip().upper() for v in vessel_name if v and v.strip()] if isinstance(vessel_name, list) and vessel_name else None
    st_clean = [s.strip().lower() for s in stage if s and s.strip()] if isinstance(stage, list) and stage else None
    or_clean = owner_role if isinstance(owner_role, list) and owner_role else None
    on_clean = [o.strip() for o in owner_name if o and o.strip()] if isinstance(owner_name, list) and owner_name else None

    or_filter: list[str] | None = None
    if or_clean:
        valid_roles = [r.strip().upper() for r in or_clean if r and r.strip().upper() != "ALL"]
        if valid_roles:
            or_filter = valid_roles

    def matches(item: PendingItemOut) -> bool:
        if critical is not None and item.critical != critical:
            return False
        if v_clean and (item.vessel_name or "").strip().upper() not in v_clean:
            return False
        if st_clean and (item.stage or "").strip().lower() not in st_clean:
            return False
        if or_filter and (item.owner_role or "").strip().upper() not in or_filter:
            return False
        if on_clean and (item.owner_name or "").strip() not in on_clean:
            return False
        if ageing_bracket:
            age = item.ageing_days if item.ageing_days is not None else 0
            if ageing_bracket in ("90+ Days", "Above 90 Days", "> 90 Days", "90+", "90+ Days (Critical)"):
                if age <= 90:
                    return False
            elif ageing_bracket in ("30 to 90 Days", "30 - 90 Days", "30 to 90", "30-90 Days"):
                if not (30 < age <= 90):
                    return False
            elif ageing_bracket in ("Below 30 Days", "< 30 Days", "below 30", "0 - 30 Days", "<= 30 Days"):
                if age > 30:
                    return False
            elif ageing_bracket == "< 7 Days":
                if age >= 7:
                    return False
            elif ageing_bracket == "7 - 14 Days":
                if not (7 <= age <= 14):
                    return False
            elif ageing_bracket == "15 - 30 Days":
                if not (15 <= age <= 30):
                    return False
            elif ageing_bracket == "> 30 Days":
                if age <= 30:
                    return False
        if s_clean:
            haystack = " ".join(
                filter(None, [item.reference_no, item.title, item.vessel_name, item.vendor, item.status, item.owner_name])
            ).lower()
            if s_clean not in haystack:
                return False
        return True

    return [item for item in items if matches(item)]


_SORT_KEYS = {
    "stage": lambda i: i.stage or "",
    "referenceNo": lambda i: i.reference_no or "",
    "title": lambda i: (i.title or "").lower(),
    "vesselName": lambda i: i.vessel_name or "",
    "vendor": lambda i: i.vendor or "",
    "status": lambda i: i.status or "",
    "ownerRole": lambda i: i.owner_role or "",
    "ownerName": lambda i: i.owner_name or "",
    "ageingDays": lambda i: i.ageing_days if i.ageing_days is not None else -1,
    "referenceDate": lambda i: i.reference_date or date.min,
}


def _sorted(items: list[PendingItemOut], sort_by: str | None, sort_dir: str) -> list[PendingItemOut]:
    key = _SORT_KEYS.get(sort_by) if sort_by else None
    if key is None:
        return sorted(items, key=_SORT_KEYS["ageingDays"], reverse=True)
    return sorted(items, key=key, reverse=(sort_dir == "desc"))


@router.get("", response_model=PaginatedResult[PendingItemOut])
def list_pending_items(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    vessel_name: list[str] | None = Query(default=None),
    stage: list[str] | None = Query(default=None),
    owner_role: list[str] | None = Query(default=None),
    owner_name: list[str] | None = Query(default=None),
    ageing_bracket: str | None = Query(default=None),
    critical: bool | None = Query(default=None),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=5000),
) -> PaginatedResult[PendingItemOut]:
    items = _sorted(
        _filtered(_compute_pending_items(db), search, vessel_name, stage, owner_role, owner_name, ageing_bracket, critical),
        sort_by,
        sort_dir,
    )
    total = len(items)
    start = (page - 1) * page_size
    return PaginatedResult[PendingItemOut](items=items[start : start + page_size], total=total, page=page, page_size=page_size)


@router.get("/counts", response_model=list[PendingItemsCountEntry])
def get_pending_items_counts(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    vessel_name: list[str] | None = Query(default=None),
    owner_name: list[str] | None = Query(default=None),
    ageing_bracket: str | None = Query(default=None),
    critical: bool | None = Query(default=None),
) -> list[PendingItemsCountEntry]:
    """Row count per (stage, owner_role) combination, under the current search/vessel/owner-name
    filters but WITHOUT stage/owner_role themselves (those are what the frontend's tabs and
    sub-tabs pick) — drives the count badge on each tab/sub-tab regardless of which one is
    currently selected."""
    items = _filtered(_compute_pending_items(db), search, vessel_name, None, None, owner_name, ageing_bracket, critical)
    counts: dict[tuple[str, str], int] = {}
    for item in items:
        key = (item.stage, item.owner_role)
        counts[key] = counts.get(key, 0) + 1
    return [
        PendingItemsCountEntry(stage=stage, owner_role=role, count=counts.get((stage, role), 0))
        for stage in _STAGES
        for role in _ALL_OWNER_ROLES_WITH_DISPUTED
    ]


@router.get("/breakdown", response_model=PendingStageBreakdown)
def get_pending_items_breakdown(
    db: Session = Depends(get_db),
    stage: str = Query(default="Requisition"),
    critical: bool | None = Query(default=None),
) -> PendingStageBreakdown:
    """Provides dashboard-style breakdown of pending items for an entire stage:
    total counts for TSI vs TA, and each individual TSI/TA owner with their vessel-wise count."""
    items = [i for i in _compute_pending_items(db) if i.stage == stage]
    if critical is not None:
        items = [i for i in items if i.critical == critical]
    tsi_total = sum(1 for i in items if i.owner_role == "TSI")
    ta_total = sum(1 for i in items if i.owner_role == "TA")

    owner_groups: dict[tuple[str, str], list[PendingItemOut]] = defaultdict(list)
    for item in items:
        if item.owner_name and item.owner_role:
            owner_groups[(item.owner_name, item.owner_role)].append(item)

    owner_breakdowns: list[PendingOwnerBreakdown] = []
    for (owner_name, owner_role), o_items in owner_groups.items():
        v_counts = Counter(i.vessel_name for i in o_items if i.vessel_name)
        vessels = [
            PendingVesselCount(vessel_name=v_name, count=count)
            for v_name, count in sorted(v_counts.items(), key=lambda x: (-x[1], x[0]))
        ]
        owner_breakdowns.append(
            PendingOwnerBreakdown(
                owner_name=owner_name,
                owner_role=owner_role,
                total_count=len(o_items),
                vessels=vessels,
            )
        )

    # TSI owners first by count desc, then TA owners by count desc
    owner_breakdowns.sort(key=lambda o: (0 if o.owner_role == "TSI" else 1, -o.total_count, o.owner_name))

    return PendingStageBreakdown(
        stage=stage,
        total=len(items),
        tsi_total=tsi_total,
        ta_total=ta_total,
        owners=owner_breakdowns,
    )


def _get_last_completed_saturday(d: date) -> date:
    """Returns the date of the most recent completed Saturday.
    Weeks run from Sunday to Saturday. The current unfinished week is excluded
    until it completes at Saturday midnight."""
    days_back = (d.weekday() + 2) % 7
    if days_back == 0:
        days_back = 7
    return d - timedelta(days=days_back)


def _eval_week_transition(current: int, previous: int) -> str:
    """Evaluates transition between two weekly pending backlog counts.
    - Reduced backlog: reduced_green
    - Unchanged backlog: neutral
    - Moderate increase (1 to 10 items): increased_amber (even if total > 25)
    - Critical increase (> 10 items increase, or total > 25 with > 10 surge): increased_red
    """
    diff = current - previous
    if diff < 0:
        return "reduced_green"
    if diff == 0:
        return "neutral"

    # Backlog increased (diff > 0):
    if diff <= 10:
        return "increased_amber"

    # diff > 10:
    # If total backlog > 25 (or surge >= 15): critical red
    if current > 25 or diff >= 15:
        return "increased_red"
    return "increased_amber"


def _evaluate_trend_points(trend_pts: list[int | None]) -> tuple[list[str], int, str]:
    statuses = ["neutral"] * 5
    for i in range(1, 5):
        if trend_pts[i] is not None and trend_pts[i - 1] is not None:
            statuses[i] = _eval_week_transition(trend_pts[i], trend_pts[i - 1])
        else:
            statuses[i] = "neutral"

    rec_indices = [idx for idx, val in enumerate(trend_pts) if val is not None]
    if len(rec_indices) >= 2:
        prev_idx = rec_indices[-2]
        curr_idx = rec_indices[-1]
        diff = trend_pts[curr_idx] - trend_pts[prev_idx]
        status = _eval_week_transition(trend_pts[curr_idx], trend_pts[prev_idx])
    else:
        diff = 0
        status = "neutral"
    return statuses, diff, status


_SNAPSHOT_METRIC_ATTRS = {
    "total": "total_count",
    "req": "requisition_count",
    "po": "po_count",
    "inv": "invoice_count",
    "crit_req": "critical_req_count",
    "age90_req": "ageing_90_req_count",
}


def _collect_live_vessel_counts(
    live_items: list[PendingItemOut],
    owners_map: dict[str, vessel_owners.VesselOwnerInfo],
) -> dict[tuple[str, str], dict[str, int]]:
    curr_counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"req": 0, "po": 0, "inv": 0, "total": 0, "crit_req": 0, "age90_req": 0}
    )
    for item in live_items:
        if item.vessel_name and item.owner_role:
            v = item.vessel_name.strip().upper()
            r = item.owner_role.strip().upper()
            if v in owners_map and r in _OWNER_ROLES:
                stg = (item.stage or "").strip()
                if stg == "Requisition":
                    curr_counts[(v, r)]["req"] += 1
                    if item.critical is True:
                        curr_counts[(v, r)]["crit_req"] += 1
                    if (item.ageing_days or 0) > 90:
                        curr_counts[(v, r)]["age90_req"] += 1
                elif stg == "Purchase Order":
                    curr_counts[(v, r)]["po"] += 1
                elif stg == "Invoice":
                    curr_counts[(v, r)]["inv"] += 1
                curr_counts[(v, r)]["total"] += 1
    return curr_counts


def _aggregate_trend_series(trends: list[list[int | None]]) -> tuple[list[int | None], list[str], int, str]:
    agg: list[int | None] = []
    for w_idx in range(5):
        w_vals = [t[w_idx] for t in trends if len(t) > w_idx]
        if not w_vals or any(val is None for val in w_vals):
            agg.append(None)
        else:
            agg.append(sum(val for val in w_vals if val is not None))
    statuses, diff, t_status = _evaluate_trend_points(agg)
    return agg, statuses, diff, t_status


def _compute_5_week_trends(
    db: Session,
    live_items: list[PendingItemOut] | None = None,
    metric: str = "total",
    owners_map: dict[str, vessel_owners.VesselOwnerInfo] | None = None,
) -> tuple[dict[tuple[str, str], list[int | None]], list[str]]:
    """Calculates weekly pending trends based on persistent snapshots.
    Week 1 is initialized as the current live pending count baseline.
    On each subsequent completed Saturday, a new week snapshot is recorded and compared with previous.
    """
    if metric not in _SNAPSHOT_METRIC_ATTRS:
        raise ValueError(f"Unsupported snapshot trend metric: {metric}")
    metric_attr = _SNAPSHOT_METRIC_ATTRS[metric]

    if owners_map is None:
        owners_map = vessel_owners.load_vessel_owners(db)

    if live_items is None:
        live_items = _compute_pending_items(db, owners_map=owners_map)

    curr_counts = _collect_live_vessel_counts(live_items, owners_map)

    recorded = (
        db.query(PendingWeeklySnapshot.week_index, PendingWeeklySnapshot.snapshot_date)
        .distinct()
        .order_by(PendingWeeklySnapshot.week_index)
        .all()
    )

    today = date.today()
    if not recorded:
        for vessel, info in owners_map.items():
            for role in ("TSI", "TA"):
                owner_name = info.tsi_name if role == "TSI" else info.ta_name
                if not owner_name:
                    continue
                c = curr_counts[(vessel, role)]
                db.add(
                    PendingWeeklySnapshot(
                        week_index=1,
                        snapshot_date=today,
                        vessel_name=vessel,
                        owner_role=role,
                        owner_name=owner_name,
                        requisition_count=c["req"],
                        po_count=c["po"],
                        invoice_count=c["inv"],
                        total_count=c["total"],
                        critical_req_count=c["crit_req"],
                        ageing_90_req_count=c["age90_req"],
                    )
                )
        db.commit()
        recorded = [(1, today)]
    else:
        latest_week, latest_date = recorded[-1]
        days_ahead = (5 - latest_date.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        next_sat = latest_date + timedelta(days=days_ahead)
        if today >= next_sat:
            new_week = latest_week + 1
            for vessel, info in owners_map.items():
                for role in ("TSI", "TA"):
                    owner_name = info.tsi_name if role == "TSI" else info.ta_name
                    if not owner_name:
                        continue
                    c = curr_counts[(vessel, role)]
                    db.add(
                        PendingWeeklySnapshot(
                            week_index=new_week,
                            snapshot_date=next_sat,
                            vessel_name=vessel,
                            owner_role=role,
                            owner_name=owner_name,
                            requisition_count=c["req"],
                            po_count=c["po"],
                            invoice_count=c["inv"],
                            total_count=c["total"],
                            critical_req_count=c["crit_req"],
                            ageing_90_req_count=c["age90_req"],
                        )
                    )
            db.commit()
            recorded.append((new_week, next_sat))

    max_week = max(w for w, _ in recorded)
    if max_week <= 5:
        window_weeks = [1, 2, 3, 4, 5]
        week_labels = ["Week 1", "Week 2", "Week 3", "Week 4", "Week 5"]
    else:
        window_weeks = list(range(max_week - 4, max_week + 1))
        week_labels = [f"Week {w}" for w in window_weeks]

    snaps = (
        db.query(PendingWeeklySnapshot)
        .filter(PendingWeeklySnapshot.week_index.in_(window_weeks))
        .all()
    )

    # Backfill subtype baseline on the latest snapshot week once after column rollout
    latest_updated = False
    for s in snaps:
        if s.week_index == max_week and (s.critical_req_count is None or s.ageing_90_req_count is None):
            c = curr_counts[(s.vessel_name, s.owner_role)]
            if s.critical_req_count is None:
                s.critical_req_count = c["crit_req"]
            if s.ageing_90_req_count is None:
                s.ageing_90_req_count = c["age90_req"]
            latest_updated = True
    if latest_updated:
        db.commit()

    snap_map: dict[tuple[str, str], dict[int, int | None]] = defaultdict(dict)
    for s in snaps:
        snap_map[(s.vessel_name, s.owner_role)][s.week_index] = getattr(s, metric_attr, None)

    trend_map: dict[tuple[str, str], list[int | None]] = {}
    for vessel in owners_map:
        for role in ("TSI", "TA"):
            pts: list[int | None] = []
            for w in window_weeks:
                if w in snap_map[(vessel, role)]:
                    if w == max_week:
                        pts.append(curr_counts[(vessel, role)][metric])
                    else:
                        pts.append(snap_map[(vessel, role)][w])
                else:
                    pts.append(None)
            trend_map[(vessel, role)] = pts

    return trend_map, week_labels


def _build_dashboard_role_groups(
    role: str,
    items: list[PendingItemOut],
    trend_map: dict[tuple[str, str], list[int | None]] | None = None,
    owners_map: dict[str, vessel_owners.VesselOwnerInfo] | None = None,
) -> tuple[list[PendingDashboardOwnerGroup], PendingDashboardTotals]:
    assigned_vessels: dict[str, set[str]] = defaultdict(set)
    if owners_map:
        for vessel, info in owners_map.items():
            v_canon = vessel.strip().upper()
            owner_name = info.tsi_name if role == "TSI" else info.ta_name
            if owner_name:
                assigned_vessels[owner_name].add(v_canon)

    counts: dict[tuple[str, str, str], int] = Counter()
    for item in items:
        if item.owner_role == role and item.owner_name and item.vessel_name:
            v_canon = item.vessel_name.strip().upper()
            counts[(item.owner_name, v_canon, item.stage)] += 1
            assigned_vessels[item.owner_name].add(v_canon)

    owner_groups: list[PendingDashboardOwnerGroup] = []
    tot_req = 0
    tot_po = 0
    tot_inv = 0

    for owner_name, vessels in sorted(assigned_vessels.items()):
        vessel_rows: list[PendingDashboardVesselRow] = []
        o_req = 0
        o_po = 0
        o_inv = 0
        for v in sorted(vessels):
            req_c = counts[(owner_name, v, "Requisition")]
            po_c = counts[(owner_name, v, "Purchase Order")]
            inv_c = counts[(owner_name, v, "Invoice")]
            row_tot = req_c + po_c + inv_c
            v_trend = list(trend_map.get((v, role), [row_tot, None, None, None, None])) if trend_map else [row_tot, None, None, None, None]
            v_statuses, v_diff, v_status = _evaluate_trend_points(v_trend)

            vessel_rows.append(
                PendingDashboardVesselRow(
                    vessel_name=v,
                    requisition_count=req_c,
                    po_count=po_c,
                    invoice_count=inv_c,
                    total_count=row_tot,
                    weekly_trend=v_trend,
                    weekly_trend_statuses=v_statuses,
                    trend_diff=v_diff,
                    trend_status=v_status,
                )
            )
            o_req += req_c
            o_po += po_c
            o_inv += inv_c

        vessel_rows.sort(key=lambda vr: (-vr.total_count, vr.vessel_name))

        o_trend, o_statuses, o_diff, o_status = _aggregate_trend_series(
            [vr.weekly_trend for vr in vessel_rows if vr.weekly_trend]
        )

        owner_groups.append(
            PendingDashboardOwnerGroup(
                owner_name=owner_name,
                owner_role=role,
                requisition_total=o_req,
                po_total=o_po,
                invoice_total=o_inv,
                total_count=o_req + o_po + o_inv,
                vessels=vessel_rows,
                weekly_trend=o_trend,
                weekly_trend_statuses=o_statuses,
                trend_diff=o_diff,
                trend_status=o_status,
            )
        )
        tot_req += o_req
        tot_po += o_po
        tot_inv += o_inv

    owner_groups.sort(key=lambda og: (-og.total_count, og.owner_name))

    role_trend, role_statuses, role_diff, role_status = _aggregate_trend_series(
        [og.weekly_trend for og in owner_groups if og.weekly_trend]
    )

    role_totals = PendingDashboardTotals(
        requisition_total=tot_req,
        po_total=tot_po,
        invoice_total=tot_inv,
        grand_total=tot_req + tot_po + tot_inv,
        weekly_trend=role_trend,
        weekly_trend_statuses=role_statuses,
        trend_diff=role_diff,
        trend_status=role_status,
    )
    return owner_groups, role_totals


def _build_stage_summary_role_groups(
    role: str,
    stage_items: list[PendingItemOut],
    trend_map: dict[tuple[str, str], list[int | None]],
    owners_map: dict[str, vessel_owners.VesselOwnerInfo] | None = None,
) -> tuple[list[PendingStageSummaryOwnerGroup], PendingStageSummaryTotals]:
    assigned_vessels: dict[str, set[str]] = defaultdict(set)
    if owners_map:
        for vessel, info in owners_map.items():
            v_canon = vessel.strip().upper()
            owner_name = info.tsi_name if role == "TSI" else info.ta_name
            if owner_name:
                assigned_vessels[owner_name].add(v_canon)

    counts: dict[tuple[str, str, str], int] = Counter()
    for item in stage_items:
        if item.owner_role == role and item.owner_name and item.vessel_name:
            v_canon = item.vessel_name.strip().upper()
            age = item.ageing_days if item.ageing_days is not None else 0
            if age > 90:
                bucket = "90_plus"
            elif age > 30:
                bucket = "30_90"
            else:
                bucket = "0_30"
            counts[(item.owner_name, v_canon, bucket)] += 1
            assigned_vessels[item.owner_name].add(v_canon)

    owner_groups: list[PendingStageSummaryOwnerGroup] = []
    tot_90 = 0
    tot_30_90 = 0
    tot_0_30 = 0

    for owner_name, vessels in sorted(assigned_vessels.items()):
        vessel_rows: list[PendingStageSummaryVesselRow] = []
        o_90 = 0
        o_30_90 = 0
        o_0_30 = 0
        for v in sorted(vessels):
            c_90 = counts[(owner_name, v, "90_plus")]
            c_30_90 = counts[(owner_name, v, "30_90")]
            c_0_30 = counts[(owner_name, v, "0_30")]
            row_tot = c_90 + c_30_90 + c_0_30
            v_trend = list(trend_map.get((v, role), [row_tot, None, None, None, None]))
            v_statuses, v_diff, v_status = _evaluate_trend_points(v_trend)

            vessel_rows.append(
                PendingStageSummaryVesselRow(
                    vessel_name=v,
                    above_90_count=c_90,
                    between_30_90_count=c_30_90,
                    below_30_count=c_0_30,
                    total_count=row_tot,
                    weekly_trend=v_trend,
                    weekly_trend_statuses=v_statuses,
                    trend_diff=v_diff,
                    trend_status=v_status,
                )
            )
            o_90 += c_90
            o_30_90 += c_30_90
            o_0_30 += c_0_30

        vessel_rows.sort(key=lambda vr: (-vr.total_count, -vr.above_90_count, vr.vessel_name))

        o_trend, o_statuses, o_diff, o_status = _aggregate_trend_series(
            [vr.weekly_trend for vr in vessel_rows if vr.weekly_trend]
        )

        owner_groups.append(
            PendingStageSummaryOwnerGroup(
                owner_name=owner_name,
                owner_role=role,
                above_90_total=o_90,
                between_30_90_total=o_30_90,
                below_30_total=o_0_30,
                total_count=o_90 + o_30_90 + o_0_30,
                vessels=vessel_rows,
                weekly_trend=o_trend,
                weekly_trend_statuses=o_statuses,
                trend_diff=o_diff,
                trend_status=o_status,
            )
        )
        tot_90 += o_90
        tot_30_90 += o_30_90
        tot_0_30 += o_0_30

    owner_groups.sort(key=lambda og: (-og.total_count, -og.above_90_total, og.owner_name))

    role_trend, role_statuses, role_diff, role_status = _aggregate_trend_series(
        [og.weekly_trend for og in owner_groups if og.weekly_trend]
    )

    role_totals = PendingStageSummaryTotals(
        above_90_total=tot_90,
        between_30_90_total=tot_30_90,
        below_30_total=tot_0_30,
        grand_total=tot_90 + tot_30_90 + tot_0_30,
        weekly_trend=role_trend,
        weekly_trend_statuses=role_statuses,
        trend_diff=role_diff,
        trend_status=role_status,
    )
    return owner_groups, role_totals


@router.get("/stage-summary", response_model=PendingStageSummaryResponse)
def get_pending_items_stage_summary(
    db: Session = Depends(get_db),
    stage: str = Query(default="Requisition"),
    critical: bool | None = Query(default=None),
    ageing_90: bool | None = Query(default=None),
) -> PendingStageSummaryResponse:
    """Dashboard-style stage overview for TSI/TA Detailed Items tabs:
    Provides TSI & TA tables broken down by ageing bracket (90+, 30-90, <30, Total)
    plus the stage-specific 5-week snapshot trend."""
    stage_clean = stage.strip()
    if stage_clean not in _STAGES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid stage '{stage}'. Must be one of: {', '.join(_STAGES)}.",
        )

    owners_map = vessel_owners.load_vessel_owners(db)
    all_items = _compute_pending_items(db, owners_map=owners_map)
    stage_items = [i for i in all_items if i.stage == stage_clean]

    sub_filter = "all"
    if stage_clean == "Requisition":
        if critical is True:
            sub_filter = "critical"
            metric = "crit_req"
            stage_items = [i for i in stage_items if i.critical is True]
        elif ageing_90 is True:
            sub_filter = "ageing_90"
            metric = "age90_req"
            stage_items = [i for i in stage_items if (i.ageing_days or 0) > 90]
        else:
            metric = "req"
    elif stage_clean == "Purchase Order":
        metric = "po"
    else:
        metric = "inv"

    trend_map, week_labels = _compute_5_week_trends(db, all_items, metric=metric, owners_map=owners_map)
    tsi_groups, tsi_totals = _build_stage_summary_role_groups("TSI", stage_items, trend_map, owners_map=owners_map)
    ta_groups, ta_totals = _build_stage_summary_role_groups("TA", stage_items, trend_map, owners_map=owners_map)

    fleet_trend, fleet_statuses, fleet_diff, fleet_status = _aggregate_trend_series(
        [tsi_totals.weekly_trend, ta_totals.weekly_trend]
    )
    fleet_totals = PendingStageSummaryTotals(
        above_90_total=tsi_totals.above_90_total + ta_totals.above_90_total,
        between_30_90_total=tsi_totals.between_30_90_total + ta_totals.between_30_90_total,
        below_30_total=tsi_totals.below_30_total + ta_totals.below_30_total,
        grand_total=tsi_totals.grand_total + ta_totals.grand_total,
        weekly_trend=fleet_trend,
        weekly_trend_statuses=fleet_statuses,
        trend_diff=fleet_diff,
        trend_status=fleet_status,
    )

    return PendingStageSummaryResponse(
        stage=stage_clean,
        sub_filter=sub_filter,
        tsi_groups=tsi_groups,
        ta_groups=ta_groups,
        tsi_totals=tsi_totals,
        ta_totals=ta_totals,
        fleet_totals=fleet_totals,
        week_labels=week_labels,
    )


@router.get("/dashboard-summary", response_model=PendingDashboardSummaryResponse)
def get_pending_items_dashboard_summary(db: Session = Depends(get_db)) -> PendingDashboardSummaryResponse:
    """Dashboard-level overview for TSI/TA Pending:
    Provides structured tables for each TSI and TA showing vessel-wise counts across Requisitions, POs, and Invoices."""
    owners_map = vessel_owners.load_vessel_owners(db)
    items = _compute_pending_items(db, owners_map=owners_map)
    trend_map, week_labels = _compute_5_week_trends(db, items, owners_map=owners_map)
    tsi_groups, tsi_totals = _build_dashboard_role_groups("TSI", items, trend_map, owners_map=owners_map)
    ta_groups, ta_totals = _build_dashboard_role_groups("TA", items, trend_map, owners_map=owners_map)

    fleet_trend, fleet_statuses, fleet_diff, fleet_status = _aggregate_trend_series(
        [tsi_totals.weekly_trend, ta_totals.weekly_trend]
    )

    fleet_totals = PendingDashboardTotals(
        requisition_total=tsi_totals.requisition_total + ta_totals.requisition_total,
        po_total=tsi_totals.po_total + ta_totals.po_total,
        invoice_total=tsi_totals.invoice_total + ta_totals.invoice_total,
        grand_total=tsi_totals.grand_total + ta_totals.grand_total,
        weekly_trend=fleet_trend,
        weekly_trend_statuses=fleet_statuses,
        trend_diff=fleet_diff,
        trend_status=fleet_status,
    )

    return PendingDashboardSummaryResponse(
        tsi_groups=tsi_groups,
        ta_groups=ta_groups,
        tsi_totals=tsi_totals,
        ta_totals=ta_totals,
        fleet_totals=fleet_totals,
        week_labels=week_labels,
    )


def _style_range(
    ws,
    min_col: int,
    min_row: int,
    max_col: int,
    max_row: int,
    fill=None,
    font=None,
    alignment=None,
    border=None,
):
    for r in range(min_row, max_row + 1):
        for c in range(min_col, max_col + 1):
            cell = ws.cell(row=r, column=c)
            if fill is not None:
                cell.fill = fill
            if font is not None:
                cell.font = font
            if alignment is not None:
                cell.alignment = alignment
            if border is not None:
                cell.border = border


def _render_trend_cell_image(
    points: list[int],
    statuses: list[str],
    diff: int,
    status: str,
    scale: int = 2,
) -> BytesIO:
    """Renders a 2x-DPI crisp 5-circle connected timeline graphic matching the dashboard UI."""
    w = 260 * scale
    h = 30 * scale
    img = PILImage.new("RGBA", (w, h), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)

    color_map = {
        "increased_red": ("#dc2626", "#b91c1c"),
        "increased_amber": ("#d97706", "#b45309"),
        "reduced_green": ("#16a34a", "#15803d"),
        "neutral": ("#64748b", "#475569"),
    }
    pill_map = {
        "increased_red": ("#fee2e2", "#991b1b"),
        "increased_amber": ("#fef3c7", "#92400e"),
        "reduced_green": ("#dcfce7", "#166534"),
        "neutral": ("#f1f5f9", "#475569"),
    }

    xs = [int(x * scale) for x in (18, 52, 86, 120, 160)]
    y_center = int(15 * scale)

    # Connecting track line
    draw.line([(xs[0], y_center), (xs[4], y_center)], fill="#cbd5e1", width=int(2.5 * scale))

    try:
        font_sm = ImageFont.truetype("arialbd.ttf", int(9 * scale))
        font_xs = ImageFont.truetype("arialbd.ttf", int(7.5 * scale))
        font_lg = ImageFont.truetype("arialbd.ttf", int(10 * scale))
        font_lg_xs = ImageFont.truetype("arialbd.ttf", int(8.5 * scale))
        font_pill = ImageFont.truetype("arialbd.ttf", int(9 * scale))
    except Exception:
        font_sm = font_xs = font_lg = font_lg_xs = font_pill = ImageFont.load_default()

    # Circles 0..3 (Weeks 1..4)
    r_hist = int(10 * scale)
    for i in range(4):
        cx = xs[i]
        p_val = points[i] if i < len(points) else None
        if p_val is None:
            draw.ellipse([(cx - r_hist, y_center - r_hist), (cx + r_hist, y_center + r_hist)], fill="#f1f5f9", outline="#cbd5e1", width=int(1.5 * scale))
            bbox = draw.textbbox((0, 0), "-", font=font_sm)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            draw.text((cx - tw / 2, y_center - th / 2 - int(1 * scale)), "-", fill="#94a3b8", font=font_sm)
        else:
            st = statuses[i] if i < len(statuses) else "neutral"
            bg_col, border_col = color_map.get(st, color_map["neutral"])
            val_str = str(p_val)
            draw.ellipse([(cx - r_hist, y_center - r_hist), (cx + r_hist, y_center + r_hist)], fill=bg_col, outline=border_col, width=int(1.5 * scale))
            f = font_xs if len(val_str) >= 3 else font_sm
            bbox = draw.textbbox((0, 0), val_str, font=f)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            draw.text((cx - tw / 2, y_center - th / 2 - int(1 * scale)), val_str, fill="#ffffff", font=f)

    # Circle 4 (Week 5)
    cx5 = xs[4]
    p5 = points[4] if len(points) > 4 else None
    if p5 is None:
        draw.ellipse([(cx5 - r_hist, y_center - r_hist), (cx5 + r_hist, y_center + r_hist)], fill="#f1f5f9", outline="#cbd5e1", width=int(1.5 * scale))
        bbox5 = draw.textbbox((0, 0), "-", font=font_sm)
        tw5 = bbox5[2] - bbox5[0]
        th5 = bbox5[3] - bbox5[1]
        draw.text((cx5 - tw5 / 2, y_center - th5 / 2 - int(1 * scale)), "-", fill="#94a3b8", font=font_sm)
    else:
        r5 = int(12.5 * scale)
        st5 = statuses[4] if len(statuses) > 4 else status
        bg5, border5 = color_map.get(st5, color_map["neutral"])
        val5_str = str(p5)
        draw.ellipse([(cx5 - r5 - int(2.5 * scale), y_center - r5 - int(2.5 * scale)), (cx5 + r5 + int(2.5 * scale), y_center + r5 + int(2.5 * scale))], fill=None, outline="#0f172a", width=int(2 * scale))
        draw.ellipse([(cx5 - r5, y_center - r5), (cx5 + r5, y_center + r5)], fill=bg5, outline=border5, width=int(1.5 * scale))
        f5 = font_lg_xs if len(val5_str) >= 3 else font_lg
        bbox5 = draw.textbbox((0, 0), val5_str, font=f5)
        tw5 = bbox5[2] - bbox5[0]
        th5 = bbox5[3] - bbox5[1]
        draw.text((cx5 - tw5 / 2, y_center - th5 / 2 - int(1 * scale)), val5_str, fill="#ffffff", font=f5)

    # Difference pill badge
    has_comparison = len([p for p in points if p is not None]) >= 2
    if has_comparison:
        pill_bg, pill_fg = pill_map.get(status, pill_map["neutral"])
        pill_txt = f"+{diff}" if diff > 0 else f"{diff}"
    else:
        pill_bg, pill_fg = pill_map["neutral"]
        pill_txt = "Week 1"

    px_start = int(188 * scale)
    px_end = int(248 * scale)
    py_top = int(5 * scale)
    py_bot = int(25 * scale)
    draw.rounded_rectangle([(px_start, py_top), (px_end, py_bot)], radius=int(10 * scale), fill=pill_bg, outline=pill_fg, width=1)
    bbox_p = draw.textbbox((0, 0), pill_txt, font=font_pill)
    tpw = bbox_p[2] - bbox_p[0]
    tph = bbox_p[3] - bbox_p[1]
    draw.text((px_start + (px_end - px_start - tpw) / 2, y_center - tph / 2 - int(1 * scale)), pill_txt, fill=pill_fg, font=font_pill)

    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def _trend_color_codes(status: str) -> tuple[str, str]:
    """Returns (fill_bg_hex, font_fg_hex) for a given trend transition status."""
    if status == "increased_red":
        return "FEE2E2", "991B1B"
    if status == "increased_amber":
        return "FEF3C7", "92400E"
    if status == "reduced_green":
        return "DCFCE7", "166534"
    return "F1F5F9", "475569"


def _build_dashboard_summary_workbook(db: Session, role: str = "ALL") -> Workbook:
    target_role = (role or "ALL").strip().upper()
    owners_map = vessel_owners.load_vessel_owners(db)
    items = _compute_pending_items(db, owners_map=owners_map)
    trend_map, week_labels = _compute_5_week_trends(db, items, owners_map=owners_map)
    tsi_groups, tsi_totals = _build_dashboard_role_groups("TSI", items, trend_map, owners_map=owners_map)
    ta_groups, ta_totals = _build_dashboard_role_groups("TA", items, trend_map, owners_map=owners_map)

    workbook = Workbook()
    sheets_to_build: list[tuple[str, str, list[PendingDashboardOwnerGroup], PendingDashboardTotals, str]] = []
    if target_role == "TSI":
        sheets_to_build.append((f"{ROLE_DISPLAY_NAMES['TSI']} Pending Summary", "TSI", tsi_groups, tsi_totals, "1E3A8A"))
    elif target_role == "TA":
        sheets_to_build.append((f"{ROLE_DISPLAY_NAMES['TA']} Pending Summary", "TA", ta_groups, ta_totals, "581C87"))
    else:
        sheets_to_build.append((f"{ROLE_DISPLAY_NAMES['TSI']} Pending Summary", "TSI", tsi_groups, tsi_totals, "1E3A8A"))
        sheets_to_build.append((f"{ROLE_DISPLAY_NAMES['TA']} Pending Summary", "TA", ta_groups, ta_totals, "581C87"))

    first_sheet = True
    date_str = datetime.now().strftime("%d %b %Y")

    border_light = Side(style="thin", color="E2E8F0")
    border_card_side = Side(style="thin", color="CBD5E1")
    border_cell = Border(left=border_light, right=border_light, top=border_light, bottom=border_light)
    border_card = Border(left=border_card_side, right=border_card_side, top=border_card_side, bottom=border_card_side)
    align_center = Alignment(horizontal="center", vertical="center")
    align_left = Alignment(horizontal="left", vertical="center")

    TOTAL_COLS = 7
    img_buffers: list[BytesIO] = []

    for sheet_title, role_label, groups, totals, hdr_bg in sheets_to_build:
        if first_sheet:
            ws = workbook.active
            ws.title = sheet_title
            first_sheet = False
        else:
            ws = workbook.create_sheet(title=sheet_title)

        ws.views.sheetView[0].showGridLines = True

        # 1. Main Title Banner
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=TOTAL_COLS)
        ws.row_dimensions[1].height = 36
        banner_title = (
            f"{ROLE_DISPLAY_NAMES['TSI'].upper()} PENDING & 5-WEEK TREND OVERVIEW"
            if role_label == "TSI"
            else f"{ROLE_DISPLAY_NAMES['TA'].upper()} PENDING & 5-WEEK TREND OVERVIEW"
        )
        ws.cell(row=1, column=1, value=banner_title)
        _style_range(
            ws, 1, 1, TOTAL_COLS, 1,
            fill=PatternFill("solid", fgColor=hdr_bg),
            font=Font(name="Calibri", size=14, bold=True, color="FFFFFFFF"),
            alignment=align_center,
        )

        # 2. Subtitle Banner
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=TOTAL_COLS)
        ws.row_dimensions[2].height = 20
        subtitle_text = f"Generated on {date_str}   |   5-Week Historical Trend ({week_labels[0]} to {week_labels[4]})"
        ws.cell(row=2, column=1, value=subtitle_text)
        _style_range(
            ws, 1, 2, TOTAL_COLS, 2,
            fill=PatternFill("solid", fgColor="F8FAFC"),
            font=Font(name="Calibri", size=9, italic=True, color="FF475569"),
            alignment=align_center,
        )

        ws.row_dimensions[3].height = 8

        # 3. KPI Summary Metric Cards (Row 4-5)
        ws.row_dimensions[4].height = 16
        ws.row_dimensions[5].height = 24

        trend_status_text = (
            f"+{totals.trend_diff} (Critical Increase)" if totals.trend_status == "increased_red" else
            f"+{totals.trend_diff} (Increased)" if totals.trend_status == "increased_amber" else
            f"{totals.trend_diff} (Reduced)" if totals.trend_status == "reduced_green" else
            "0 (Unchanged)"
        )

        role_label_display = ROLE_DISPLAY_NAMES.get(role_label, role_label)
        kpis = [
            (f"TOTAL {role_label_display.upper()} PENDING", totals.grand_total, 1, 2, hdr_bg),
            ("REQUISITIONS", totals.requisition_total, 3, 3, "2563EB"),
            ("PURCHASE ORDERS", totals.po_total, 4, 4, "D97706"),
            ("INVOICES", totals.invoice_total, 5, 5, "059669"),
            ("5-WEEK TREND STATUS", trend_status_text, 6, 7, "0F172A"),
        ]

        for label, val, c_start, c_end, fg_color in kpis:
            if c_end > c_start:
                ws.merge_cells(start_row=4, start_column=c_start, end_row=4, end_column=c_end)
            ws.cell(row=4, column=c_start, value=label)
            _style_range(
                ws, c_start, 4, c_end, 4,
                fill=PatternFill("solid", fgColor="FFFFFF"),
                font=Font(name="Calibri", size=8.5, bold=True, color="FF64748B"),
                alignment=align_center,
                border=border_card,
            )

            if c_end > c_start:
                ws.merge_cells(start_row=5, start_column=c_start, end_row=5, end_column=c_end)
            ws.cell(row=5, column=c_start, value=val)
            _style_range(
                ws, c_start, 5, c_end, 5,
                fill=PatternFill("solid", fgColor="FFFFFF"),
                font=Font(name="Calibri", size=12, bold=True, color=f"FF{fg_color}"),
                alignment=align_center,
                border=border_card,
            )

        ws.row_dimensions[6].height = 10

        # 4. Category Grouping Header (Row 7)
        ws.row_dimensions[7].height = 20
        cat_groups = [
            ("OWNERSHIP & VESSEL", 1, 2, "1E293B"),
            ("PENDING STAGES BREAKDOWN", 3, 5, "334155"),
            ("TOTAL", 6, 6, "0F172A"),
            (f"5-WEEK TREND ({week_labels[0].upper()} TO {week_labels[4].upper()})", 7, 7, hdr_bg),
        ]
        for c_label, c_start, c_end, c_bg in cat_groups:
            if c_end > c_start:
                ws.merge_cells(start_row=7, start_column=c_start, end_row=7, end_column=c_end)
            ws.cell(row=7, column=c_start, value=c_label)
            _style_range(
                ws, c_start, 7, c_end, 7,
                fill=PatternFill("solid", fgColor=c_bg),
                font=Font(name="Calibri", size=9, bold=True, color="FFFFFFFF"),
                alignment=align_center,
            )

        # 5. Column Headers (Row 8)
        ws.row_dimensions[8].height = 24
        col_headers = [
            f"Owner ({role_label_display})",
            "Vessel Name",
            "Requisitions",
            "Purchase Orders",
            "Invoices",
            "Total Pending",
            f"5-Week Trend ({week_labels[0]} → {week_labels[4]})",
        ]
        for idx, h_text in enumerate(col_headers, start=1):
            cell = ws.cell(row=8, column=idx, value=h_text)
            cell.fill = PatternFill("solid", fgColor="475569")
            cell.font = Font(name="Calibri", size=9.5, bold=True, color="FFFFFFFF")
            cell.alignment = align_center

        # 6. Data Rows
        current_row = 9
        for g in groups:
            owner_start_row = current_row
            for v in g.vessels:
                ws.row_dimensions[current_row].height = 28

                d = v.trend_diff
                w_pts = v.weekly_trend if len(v.weekly_trend) == 5 else [0, None, None, None, None]
                w_sts = v.weekly_trend_statuses if len(v.weekly_trend_statuses) == 5 else ["neutral"] * 5

                # Render & add visual trend graphic
                t_img_buf = _render_trend_cell_image(w_pts, w_sts, d, v.trend_status)
                img_buffers.append(t_img_buf)
                xl_img = OpenpyxlImage(t_img_buf)
                xl_img.width = 250
                xl_img.height = 30
                ws.add_image(xl_img, f"G{current_row}")

                w_str = [str(x) if x is not None else "–" for x in w_pts]
                row_vals = [
                    g.owner_name,
                    v.vessel_name,
                    v.requisition_count,
                    v.po_count,
                    v.invoice_count,
                    v.total_count,
                    f"{w_str[0]} → {w_str[1]} → {w_str[2]} → {w_str[3]} → {w_str[4]}",
                ]

                for c_idx, val in enumerate(row_vals, start=1):
                    c = ws.cell(row=current_row, column=c_idx, value=val)
                    c.border = border_cell
                    if c_idx == 1:
                        c.alignment = align_left
                        c.font = Font(name="Calibri", size=9.5, bold=True, color="FF0F172A")
                    elif c_idx == 2:
                        c.alignment = align_left
                        c.font = Font(name="Calibri", size=9.5, color="FF1E293B")
                    elif c_idx in (3, 4, 5):
                        c.alignment = align_center
                        c.font = Font(name="Calibri", size=9.5, color="FF1E293B")
                    elif c_idx == 6:
                        c.alignment = align_center
                        c.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{hdr_bg}")
                    elif c_idx == 7:
                        c.alignment = align_center
                        c.font = Font(name="Calibri", size=9, color="FF94A3B8")

                current_row += 1

            # Merge Owner column if multiple vessels
            if len(g.vessels) > 1:
                ws.merge_cells(start_row=owner_start_row, start_column=1, end_row=current_row - 1, end_column=1)
                _style_range(ws, 1, owner_start_row, 1, current_row - 1, alignment=Alignment(horizontal="left", vertical="center"))

            # Subtotal Row
            ws.row_dimensions[current_row].height = 30
            d_o = g.trend_diff
            w_pts_o = g.weekly_trend if len(g.weekly_trend) == 5 else [0, None, None, None, None]
            w_sts_o = g.weekly_trend_statuses if len(g.weekly_trend_statuses) == 5 else ["neutral"] * 5

            # Render & add visual trend graphic for subtotal
            t_img_buf_o = _render_trend_cell_image(w_pts_o, w_sts_o, d_o, g.trend_status)
            img_buffers.append(t_img_buf_o)
            xl_img_o = OpenpyxlImage(t_img_buf_o)
            xl_img_o.width = 250
            xl_img_o.height = 30
            ws.add_image(xl_img_o, f"G{current_row}")

            w_str_o = [str(x) if x is not None else "–" for x in w_pts_o]
            sub_vals = [
                f"\u2211 {g.owner_name} Subtotal",
                f"{len(g.vessels)} Vessels Assigned",
                g.requisition_total,
                g.po_total,
                g.invoice_total,
                g.total_count,
                f"{w_str_o[0]} → {w_str_o[1]} → {w_str_o[2]} → {w_str_o[3]} → {w_str_o[4]}",
            ]
            fill_sub = PatternFill("solid", fgColor="F1F5F9")
            font_sub = Font(name="Calibri", size=9.5, bold=True, color="FF0F172A")
            for c_idx, val in enumerate(sub_vals, start=1):
                c = ws.cell(row=current_row, column=c_idx, value=val)
                c.fill = fill_sub
                c.font = font_sub
                c.border = border_cell
                c.alignment = align_left if c_idx in (1, 2) else align_center
                if c_idx == 7:
                    c.font = Font(name="Calibri", size=9, color="FF94A3B8")
            current_row += 1

        # Fleet Grand Total Row
        ws.row_dimensions[current_row].height = 32
        d_f = totals.trend_diff
        w_pts_f = totals.weekly_trend if len(totals.weekly_trend) == 5 else [0, None, None, None, None]
        w_sts_f = totals.weekly_trend_statuses if len(totals.weekly_trend_statuses) == 5 else ["neutral"] * 5

        # Render & add visual trend graphic for fleet grand total
        t_img_buf_f = _render_trend_cell_image(w_pts_f, w_sts_f, d_f, totals.trend_status)
        img_buffers.append(t_img_buf_f)
        xl_img_f = OpenpyxlImage(t_img_buf_f)
        xl_img_f.width = 250
        xl_img_f.height = 30
        ws.add_image(xl_img_f, f"G{current_row}")

        w_str_f = [str(x) if x is not None else "–" for x in w_pts_f]
        grand_vals = [
            f"FLEET {role_label_display.upper()} TOTAL",
            "All Vessels Assigned",
            totals.requisition_total,
            totals.po_total,
            totals.invoice_total,
            totals.grand_total,
            f"{w_str_f[0]} → {w_str_f[1]} → {w_str_f[2]} → {w_str_f[3]} → {w_str_f[4]}",
        ]
        fill_grand = PatternFill("solid", fgColor="E2E8F0")
        font_grand = Font(name="Calibri", size=10, bold=True, color=f"FF{hdr_bg}")
        border_grand = Border(
            left=border_light, right=border_light,
            top=Side(style="medium", color="0F172A"),
            bottom=Side(style="double", color="0F172A"),
        )
        for c_idx, val in enumerate(grand_vals, start=1):
            c = ws.cell(row=current_row, column=c_idx, value=val)
            c.fill = fill_grand
            c.font = font_grand
            c.border = border_grand
            c.alignment = align_left if c_idx in (1, 2) else align_center
            if c_idx == 7:
                c.font = Font(name="Calibri", size=9.5, color="FF94A3B8")

        # Column widths
        col_widths = [18, 22, 14, 16, 14, 15, 38]
        for col_idx, width in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(col_idx)].width = width

    return workbook


def _make_trend_html_circles(
    weekly_trend: list[int | None],
    weekly_trend_statuses: list[str] | None,
    trend_diff: int,
    trend_status: str,
    week_labels: list[str],
) -> str:
    pts = weekly_trend if len(weekly_trend) == 5 else [0, None, None, None, None]
    sts = weekly_trend_statuses if (weekly_trend_statuses and len(weekly_trend_statuses) == 5) else ["neutral"] * 5
    d = trend_diff
    s = trend_status
    has_comparison = len([p for p in pts if p is not None]) >= 2
    if not has_comparison:
        pill_bg = "#F1F5F9"
        pill_fg = "#475569"
        arr = "Week 1"
    elif s == "increased_red":
        pill_bg = "#FEE2E2"
        pill_fg = "#991B1B"
        arr = f"+{d} &#9650;"
    elif s == "increased_amber":
        pill_bg = "#FEF3C7"
        pill_fg = "#92400E"
        arr = f"+{d} &#9650;"
    elif s == "reduced_green":
        pill_bg = "#DCFCE7"
        pill_fg = "#166534"
        arr = f"{d} &#9660;"
    else:
        pill_bg = "#F1F5F9"
        pill_fg = "#475569"
        arr = "0 &#8212;"

    def _circle_color(status: str) -> str:
        if status == "increased_red":
            return "#DC2626"
        if status == "increased_amber":
            return "#D97706"
        if status == "reduced_green":
            return "#16A34A"
        return "#64748B"

    circles = []
    circles.append('<div style="display:inline-flex;align-items:center;justify-content:center;gap:3px;font-family:sans-serif;white-space:nowrap;">')
    for i in range(4):
        lbl = _html_escape(str(week_labels[i] if i < len(week_labels) else f"Week {i+1}"), quote=True)
        if pts[i] is None:
            circles.append(f'<span style="display:inline-block;width:20px;height:20px;line-height:20px;border-radius:50%;background:#F1F5F9;border:1px dashed #CBD5E1;color:#94A3B8;font-size:10px;font-weight:700;text-align:center;vertical-align:middle;" title="{lbl}: Awaiting Saturday snapshot">&mdash;</span>')
        else:
            c_bg = _circle_color(sts[i])
            circles.append(f'<span style="display:inline-block;width:20px;height:20px;line-height:20px;border-radius:50%;background:{c_bg};color:#FFFFFF;font-size:10px;font-weight:700;text-align:center;vertical-align:middle;" title="{lbl}: {pts[i]} pending">{pts[i]}</span>')
        circles.append('<span style="display:inline-block;width:8px;height:2px;background:#CBD5E1;vertical-align:middle;"></span>')

    curr_lbl = _html_escape(str(week_labels[4] if len(week_labels) > 4 else "Week 5"), quote=True)
    if pts[4] is None:
        circles.append(f'<span style="display:inline-block;width:22px;height:22px;line-height:22px;border-radius:50%;background:#F1F5F9;border:1px dashed #CBD5E1;color:#94A3B8;font-size:11px;font-weight:700;text-align:center;vertical-align:middle;" title="{curr_lbl}: Awaiting Saturday snapshot">&mdash;</span>')
    else:
        last_bg = _circle_color(sts[4])
        circles.append(f'<span style="display:inline-block;width:22px;height:22px;line-height:22px;border-radius:50%;background:{last_bg};color:#FFFFFF;font-size:11px;font-weight:800;text-align:center;vertical-align:middle;box-shadow:0 0 0 2px #FFFFFF, 0 0 0 3px #0F172A;" title="{curr_lbl}: {pts[4]} pending">{pts[4]}</span>')
    circles.append(f'<span style="display:inline-block;margin-left:6px;padding:2px 6px;border-radius:9999px;background:{pill_bg};color:{pill_fg};font-size:10px;font-weight:800;vertical-align:middle;white-space:nowrap;">{arr}</span>')
    circles.append('</div>')
    return "".join(circles)


MANDATORY_TO_EMAILS = ["kunalchandra@ozellar.com", "Karunya.pius@ozellar.com"]
DEFAULT_CC_EMAILS = ["purchase@ozellar.com"]


def _format_trend_kpi(totals) -> tuple[str, str, str]:
    pts = [p for p in (getattr(totals, "weekly_trend", None) or []) if p is not None]
    if len(pts) < 2:
        return ("Week 1", "Baseline Snapshot", "#64748B")
    d_act = getattr(totals, "trend_diff", 0)
    s_act = getattr(totals, "trend_status", "neutral")
    if s_act == "increased_red":
        return (f"+{d_act} &#9650;", "Critical Backlog Increase", "#DC2626")
    if s_act == "increased_amber":
        return (f"+{d_act} &#9650;", "Moderate Backlog Increase", "#D97706")
    if s_act == "reduced_green":
        return (f"{d_act} &#9660;", "Backlog Reduced (Good)", "#16A34A")
    return ("0 &#8212;", "Backlog Unchanged", "#64748B")


def _resolve_summary_recipients(
    db: Session,
    target_role: str,
    to_emails: list[str] | None = None,
    cc_emails: list[str] | None = None,
    test_email: str | None = None,
) -> tuple[list[str], list[str]]:
    if test_email and test_email.strip():
        return ([test_email.strip()], [])
    if to_emails is not None and len(to_emails) > 0:
        recipients = sorted({e.strip() for e in to_emails if e and e.strip()})
        cc_source = cc_emails if cc_emails is not None else []
        cc_recipients = sorted({e.strip() for e in cc_source if e and e.strip()})
        return (recipients, cc_recipients)

    if target_role == "TSI":
        target_users = db.query(User).filter(User.rank == "TSI", User.is_active.is_(True)).all()
    elif target_role == "TA":
        target_users = db.query(User).filter(User.rank == "TA", User.is_active.is_(True)).all()
    else:
        target_users = db.query(User).filter(User.rank.in_(["TSI", "TA"]), User.is_active.is_(True)).all()

    to_set = {u.email.strip() for u in target_users if u.email and u.email.strip()}
    for m in MANDATORY_TO_EMAILS:
        to_set.add(m.strip())
    recipients = sorted(to_set)
    cc_source = cc_emails if cc_emails is not None else DEFAULT_CC_EMAILS
    cc_recipients = sorted({e.strip() for e in cc_source if e and e.strip()})
    return (recipients, cc_recipients)


def _format_custom_email_body_html(custom_body: str | None, summary_top: bool = False) -> str:
    """Turns user-entered plain-text body notes into escaped HTML paragraphs."""
    if not custom_body or not custom_body.strip():
        return ""
    raw_paragraphs = re.split(r"\r?\n\s*\r?\n", custom_body.strip())
    paragraphs: list[str] = []
    for raw_para in raw_paragraphs:
        lines = [_html_escape(line, quote=True) for line in raw_para.splitlines() if line.strip()]
        if lines:
            paragraphs.append("<br>".join(lines))
    if not paragraphs:
        return ""

    if summary_top:
        inner = "".join(
            f'<p style="margin:0 0 {0 if idx == len(paragraphs) - 1 else 10}px 0;">{p}</p>'
            for idx, p in enumerate(paragraphs)
        )
        return (
            '<div style="max-width:960px;margin:0 auto 16px auto;padding:0 4px;'
            f'font-size:14px;line-height:1.65;color:#0F172A;">{inner}</div>'
        )

    return "\n".join(
        f'    <p style="margin:0 0 {16 if idx == len(paragraphs) - 1 else 12}px 0;">{p}</p>'
        for idx, p in enumerate(paragraphs)
    )


def _build_dashboard_html_summary(
    tsi_groups: list[PendingDashboardOwnerGroup],
    ta_groups: list[PendingDashboardOwnerGroup],
    tsi_totals: PendingDashboardTotals,
    ta_totals: PendingDashboardTotals,
    fleet_totals: PendingDashboardTotals,
    week_labels: list[str],
    role_label: str = "ALL",
    filename: str = "Vessel_Manager_Purchaser_Pending_Dashboard_Summary.xlsx",
    attachment_filenames: list[str] | None = None,
    custom_body: str | None = None,
) -> str:
    date_str = datetime.now().strftime("%d %b %Y")
    clean_role = (role_label or "ALL").strip().upper()
    wk_start = week_labels[0] if week_labels else "W1"
    wk_end = week_labels[-1] if week_labels else "W5"

    if clean_role == "TSI":
        active_totals = tsi_totals
        banner_title = f"{ROLE_DISPLAY_NAMES['TSI']} Pending & 5-Week Trend Overview"
        banner_bg = "linear-gradient(135deg, #1E3A8A 0%, #0F172A 100%)"
        accent_color = "#1E3A8A"
        sections = [(f"{ROLE_DISPLAY_NAMES['TSI']} Pending Overview", "TSI", tsi_groups, tsi_totals, "#1E3A8A")]
    elif clean_role == "TA":
        active_totals = ta_totals
        banner_title = f"{ROLE_DISPLAY_NAMES['TA']} Pending & 5-Week Trend Overview"
        banner_bg = "linear-gradient(135deg, #581C87 0%, #0F172A 100%)"
        accent_color = "#581C87"
        sections = [(f"{ROLE_DISPLAY_NAMES['TA']} Pending Overview", "TA", ta_groups, ta_totals, "#581C87")]
    else:
        active_totals = fleet_totals
        banner_title = "Fleet Pending Dashboard & 5-Week Trend Overview"
        banner_bg = "linear-gradient(135deg, #0F2942 0%, #0F172A 100%)"
        accent_color = "#0F4C81"
        sections = [
            (f"{ROLE_DISPLAY_NAMES['TSI']} Pending Overview", "TSI", tsi_groups, tsi_totals, "#1E3A8A"),
            (f"{ROLE_DISPLAY_NAMES['TA']} Pending Overview", "TA", ta_groups, ta_totals, "#581C87"),
        ]

    kpi_trend_val, kpi_trend_sub, kpi_trend_color = _format_trend_kpi(active_totals)

    sections_html = []
    for sec_title, sec_role, groups, totals, hdr_color in sections:
        sec_role_disp = ROLE_DISPLAY_NAMES.get(sec_role, sec_role)
        nz_groups = [
            (g, [v for v in g.vessels if v.total_count > 0])
            for g in groups
            if g.total_count > 0
        ]
        nz_groups = [(g, vs) for g, vs in nz_groups if vs]
        if clean_role == "ALL" and not nz_groups:
            continue

        rows_html = []
        for g, nz_vessels in nz_groups:
            for v_idx, v in enumerate(nz_vessels):
                trend_markup = _make_trend_html_circles(v.weekly_trend, v.weekly_trend_statuses, v.trend_diff, v.trend_status, week_labels)
                owner_cell = ""
                if v_idx == 0:
                    owner_cell = f'<td rowspan="{len(nz_vessels)}" style="padding:10px 12px;border:1px solid #E2E8F0;font-weight:700;color:#0F172A;vertical-align:middle;background:#FFFFFF;">{_html_escape(str(g.owner_name), quote=True)}<div style="font-size:11px;color:#64748B;font-weight:normal;">{len(nz_vessels)} Pending {"Vessel" if len(nz_vessels) == 1 else "Vessels"}</div></td>'

                pr_val = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#EFF6FF;color:#1E40AF;font-weight:700;font-size:12px;">{v.requisition_count}</span>' if v.requisition_count > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
                po_val = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#FEF3C7;color:#92400E;font-weight:700;font-size:12px;">{v.po_count}</span>' if v.po_count > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
                inv_val = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#ECFDF5;color:#065F46;font-weight:700;font-size:12px;">{v.invoice_count}</span>' if v.invoice_count > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
                tot_val = f'<strong style="color:{hdr_color};font-size:13px;">{v.total_count}</strong>'

                rows_html.append(f"""
                <tr style="background:#FFFFFF;">
                    {owner_cell}
                    <td style="padding:8px 12px;border:1px solid #E2E8F0;font-weight:600;color:#1E293B;vertical-align:middle;">{_html_escape(str(v.vessel_name), quote=True)}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{pr_val}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{po_val}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{inv_val}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{tot_val}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{trend_markup}</td>
                </tr>
                """)

            # Owner Subtotal Row
            sub_trend_markup = _make_trend_html_circles(g.weekly_trend, g.weekly_trend_statuses, g.trend_diff, g.trend_status, week_labels)
            pr_sub = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#EFF6FF;color:#1E40AF;font-weight:800;font-size:12px;">{g.requisition_total}</span>' if g.requisition_total > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
            po_sub = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#FEF3C7;color:#92400E;font-weight:800;font-size:12px;">{g.po_total}</span>' if g.po_total > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
            inv_sub = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#ECFDF5;color:#065F46;font-weight:800;font-size:12px;">{g.invoice_total}</span>' if g.invoice_total > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
            rows_html.append(f"""
            <tr style="background:#F1F5F9;border-top:1px solid #CBD5E1;font-weight:700;">
                <td colspan="2" style="padding:9px 12px;border:1px solid #CBD5E1;color:#0F172A;vertical-align:middle;">
                    <span style="display:inline-block;padding:1px 6px;border-radius:4px;background:#E2E8F0;color:#334155;font-size:10px;margin-right:6px;letter-spacing:0.5px;">&#8721; SUBTOTAL</span>
                    <strong>{_html_escape(str(g.owner_name), quote=True)}</strong>
                    <span style="font-size:11px;color:#64748B;font-weight:normal;margin-left:6px;">({len(nz_vessels)} {"vessel" if len(nz_vessels) == 1 else "vessels"})</span>
                </td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{pr_sub}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{po_sub}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{inv_sub}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;color:{hdr_color};font-size:13px;font-weight:800;">{g.total_count}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{sub_trend_markup}</td>
            </tr>
            """)

        if not rows_html:
            rows_html.append(f'<tr><td colspan="7" style="padding:18px;text-align:center;color:#64748B;border:1px solid #E2E8F0;">No pending items found for {_html_escape(sec_role_disp, quote=True)}.</td></tr>')

        # Fleet Grand Total Row for this section
        fleet_trend_markup = _make_trend_html_circles(totals.weekly_trend, totals.weekly_trend_statuses, totals.trend_diff, totals.trend_status, week_labels)
        pr_tot = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#EFF6FF;color:#1E40AF;font-weight:800;font-size:12px;">{totals.requisition_total}</span>' if totals.requisition_total > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
        po_tot = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#FEF3C7;color:#92400E;font-weight:800;font-size:12px;">{totals.po_total}</span>' if totals.po_total > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'
        inv_tot = f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#ECFDF5;color:#065F46;font-weight:800;font-size:12px;">{totals.invoice_total}</span>' if totals.invoice_total > 0 else '<span style="color:#CBD5E1;">&mdash;</span>'

        sections_html.append(f"""
        <div style="margin-top:24px;border-radius:8px;overflow:hidden;border:1px solid #CBD5E1;box-shadow:0 1px 3px rgba(15,23,42,0.06);">
            <div style="background:{hdr_color};padding:12px 16px;color:#FFFFFF;font-weight:700;font-size:14px;letter-spacing:0.3px;">
                {sec_title}
            </div>
            <div style="overflow-x:auto;-webkit-overflow-scrolling:touch;">
            <table style="width:100%;min-width:680px;border-collapse:collapse;font-size:12px;background:#FFFFFF;" cellpadding="0" cellspacing="0">
                <thead>
                    <tr style="background:#334155;color:#FFFFFF;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;">
                        <th style="padding:8px 12px;text-align:left;border:1px solid #475569;">Owner ({_html_escape(sec_role_disp, quote=True)})</th>
                        <th style="padding:8px 12px;text-align:left;border:1px solid #475569;">Vessel Name</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:80px;">Requisitions</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:80px;">POs</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:80px;">Invoices</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:80px;">Total</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:220px;">5-Wk Trend ({_html_escape(str(wk_start), quote=True)} &rarr; {_html_escape(str(wk_end), quote=True)})</th>
                    </tr>
                </thead>
                <tbody>
                    {''.join(rows_html)}
                </tbody>
                <tfoot>
                    <tr style="background:#E2E8F0;border-top:2px solid #0F172A;font-weight:800;">
                        <td colspan="2" style="padding:10px 12px;border:1px solid #CBD5E1;color:{hdr_color};font-size:12px;">
                            FLEET {_html_escape(sec_role_disp.upper(), quote=True)} TOTAL (ALL VESSELS)
                        </td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{pr_tot}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{po_tot}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{inv_tot}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;color:{hdr_color};font-size:14px;font-weight:900;">{totals.grand_total}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{fleet_trend_markup}</td>
                    </tr>
                </tfoot>
            </table>
            </div>
        </div>
        """)

    custom_body_block = _format_custom_email_body_html(custom_body, summary_top=True) or "<!-- CUSTOM_BODY_SLOT -->"

    body_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{banner_title}</title>
</head>
<body style="margin:0;padding:24px 12px;background:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1E293B;">
{custom_body_block}
<div style="max-width:960px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:12px;overflow:hidden;box-shadow:0 4px 12px rgba(15,23,42,0.06);">

    <!-- Header Banner -->
    <div style="background:{banner_bg};padding:24px 28px;color:#FFFFFF;">
        <div style="font-size:11px;text-transform:uppercase;letter-spacing:1px;opacity:0.8;margin-bottom:4px;font-weight:700;">OZELLAR MARINE MANAGEMENT &bull; PI TRACKER</div>
        <h1 style="margin:0;font-size:20px;font-weight:800;letter-spacing:-0.2px;">{banner_title}</h1>
        <div style="margin-top:6px;font-size:12px;opacity:0.85;">Generated on {date_str} &bull; 5-Week Weekly Backlog Trend ({_html_escape(str(wk_start), quote=True)} to {_html_escape(str(wk_end), quote=True)})</div>
    </div>

    <div style="padding:24px 28px;">
        <!-- KPI Summary Cards -->
        <div style="overflow-x:auto;-webkit-overflow-scrolling:touch;">
        <table style="width:100%;min-width:520px;border-collapse:separate;border-spacing:8px;margin-bottom:8px;" cellpadding="0" cellspacing="0">
            <tr>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">Total Pending</div>
                    <div style="font-size:22px;font-weight:800;color:{accent_color};margin-top:4px;">{active_totals.grand_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">Requisitions</div>
                    <div style="font-size:22px;font-weight:800;color:#2563EB;margin-top:4px;">{active_totals.requisition_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">Purchase Orders</div>
                    <div style="font-size:22px;font-weight:800;color:#D97706;margin-top:4px;">{active_totals.po_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">Invoices</div>
                    <div style="font-size:22px;font-weight:800;color:#059669;margin-top:4px;">{active_totals.invoice_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">5-Wk Net Change</div>
                    <div style="font-size:20px;font-weight:800;color:{kpi_trend_color};margin-top:4px;">{kpi_trend_val}</div>
                    <div style="font-size:9.5px;color:#64748B;margin-top:2px;">{kpi_trend_sub}</div>
                </td>
            </tr>
        </table>
        </div>

        <!-- Role Sections Tables -->
        {''.join(sections_html)}

        {f'''<!-- Attachment Box -->
        <div style="margin-top:24px;padding:16px 20px;background:#F8FAFC;border:1px dashed #CBD5E1;border-radius:8px;">
            <div style="font-weight:700;color:#0F172A;font-size:13px;margin-bottom:8px;">
                Attached Spreadsheets (3 Separate Workbooks by Stage):
            </div>
            <table style="width:100%;border-collapse:collapse;font-size:12px;color:#334155;">
                <tr>
                    <td style="padding:5px 0;width:24px;color:#2563EB;font-weight:700;">1.</td>
                    <td style="padding:5px 0;font-weight:600;color:#0F172A;">{_html_escape(str(attachment_filenames[0]), quote=True)}</td>
                    <td style="padding:5px 0;color:#64748B;font-size:11px;">Requisitions Ageing Matrix & Complete Line Items</td>
                </tr>
                <tr>
                    <td style="padding:5px 0;width:24px;color:#D97706;font-weight:700;">2.</td>
                    <td style="padding:5px 0;font-weight:600;color:#0F172A;">{_html_escape(str(attachment_filenames[1]), quote=True)}</td>
                    <td style="padding:5px 0;color:#64748B;font-size:11px;">Purchase Orders Ageing Matrix & Complete Line Items</td>
                </tr>
                <tr>
                    <td style="padding:5px 0;width:24px;color:#059669;font-weight:700;">3.</td>
                    <td style="padding:5px 0;font-weight:600;color:#0F172A;">{_html_escape(str(attachment_filenames[2]), quote=True)}</td>
                    <td style="padding:5px 0;color:#64748B;font-size:11px;">Invoices Ageing Matrix & Complete Line Items</td>
                </tr>
            </table>
            <div style="font-size:11px;color:#64748B;margin-top:8px;">
                Each workbook contains 5 interactive sheets: Ageing Summary matrix, Below 30 Days, 30-90 Days, Above 90 Days, and All Details.
            </div>
        </div>''' if attachment_filenames and len(attachment_filenames) >= 3 else f'''<!-- Attachment Box -->
        <div style="margin-top:24px;padding:14px 18px;background:#F8FAFC;border:1px dashed #CBD5E1;border-radius:8px;display:flex;align-items:center;">
            <div>
                <strong style="color:#0F172A;font-size:13px;">Attached Spreadsheet: {_html_escape(str(filename), quote=True)}</strong>
                <div style="font-size:11px;color:#64748B;margin-top:2px;">
                    Full interactive workbook with 5 sheets including Ageing Summary matrix, ageing bracket breakdowns (Below 30, 30-90, Above 90 Days), and complete item details.
                </div>
            </div>
        </div>'''}

        <!-- Footer -->
        <div style="margin-top:24px;border-top:1px solid #E2E8F0;padding-top:14px;font-size:11px;color:#64748B;line-height:1.5;">
            This executive summary was dispatched automatically by Ozellar PI Monitoring Engine.<br>
            For live updates, interactive filtering, or immediate action, please access the <strong>PI Tracker Dashboard</strong>.
        </div>
    </div>
</div>
</body>
</html>"""
    return body_html


@router.get("/dashboard-summary/export")
def export_pending_items_dashboard_summary(
    role: str = Query(default="ALL"),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    target_role = (role or "ALL").strip().upper()
    if target_role not in ("ALL", "TSI", "TA"):
        target_role = "ALL"

    workbook = _build_dashboard_summary_workbook(db, target_role)

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    if target_role == "TSI":
        filename = f"{ROLE_DISPLAY_NAMES['TSI'].replace(' ', '_')}_Pending_Dashboard_Summary.xlsx"
    elif target_role == "TA":
        filename = f"{ROLE_DISPLAY_NAMES['TA'].replace(' ', '_')}_Pending_Dashboard_Summary.xlsx"
    else:
        filename = "Fleet_Pending_Dashboard_Summary.xlsx"

    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/dashboard-summary/preview-email", response_model=PreviewPendingSummaryEmailResponse)
def preview_pending_items_dashboard_summary_email(
    payload: SendPendingSummaryEmailRequest,
    db: Session = Depends(get_db),
) -> PreviewPendingSummaryEmailResponse:
    target_role = (payload.role or "ALL").strip().upper()
    if target_role not in ("ALL", "TSI", "TA"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid role. Must be 'ALL', 'TSI', or 'TA'.",
        )

    owners_map = vessel_owners.load_vessel_owners(db)
    items = _compute_pending_items(db, owners_map=owners_map)
    trend_map, week_labels = _compute_5_week_trends(db, items, owners_map=owners_map)
    tsi_groups, tsi_totals = _build_dashboard_role_groups("TSI", items, trend_map, owners_map=owners_map)
    ta_groups, ta_totals = _build_dashboard_role_groups("TA", items, trend_map, owners_map=owners_map)

    fleet_trend = []
    for w_idx in range(5):
        t_val = tsi_totals.weekly_trend[w_idx] if tsi_totals.weekly_trend else None
        ta_val = ta_totals.weekly_trend[w_idx] if ta_totals.weekly_trend else None
        if t_val is None or ta_val is None:
            fleet_trend.append(None)
        else:
            fleet_trend.append(t_val + ta_val)
    fleet_statuses, fleet_diff, fleet_status = _evaluate_trend_points(fleet_trend)

    fleet_totals = PendingDashboardTotals(
        requisition_total=tsi_totals.requisition_total + ta_totals.requisition_total,
        po_total=tsi_totals.po_total + ta_totals.po_total,
        invoice_total=tsi_totals.invoice_total + ta_totals.invoice_total,
        grand_total=tsi_totals.grand_total + ta_totals.grand_total,
        weekly_trend=fleet_trend,
        weekly_trend_statuses=fleet_statuses,
        trend_diff=fleet_diff,
        trend_status=fleet_status,
    )

    role_filter = [target_role] if target_role in ("TSI", "TA") else None
    items_for_role = items if not role_filter else [i for i in items if i.owner_role == target_role]
    role_suffix = ROLE_DISPLAY_NAMES[target_role].replace(" ", "_") if target_role in ("TSI", "TA") else "All"

    req_filename = f"Requisition_{role_suffix}_Pending_Ageing.xlsx"
    po_filename = f"Purchase_Order_{role_suffix}_Pending_Ageing.xlsx"
    inv_filename = f"Invoice_{role_suffix}_Pending_Ageing.xlsx"
    attachment_filenames = [req_filename, po_filename, inv_filename]
    attachment_filename = f"{req_filename}, {po_filename}, {inv_filename}"
    item_count = len(items_for_role)

    html_body = _build_dashboard_html_summary(
        tsi_groups=tsi_groups,
        ta_groups=ta_groups,
        tsi_totals=tsi_totals,
        ta_totals=ta_totals,
        fleet_totals=fleet_totals,
        week_labels=week_labels,
        role_label=target_role,
        filename=attachment_filename,
        attachment_filenames=attachment_filenames,
        custom_body=payload.body,
    )

    default_to_emails, default_cc_emails = _resolve_summary_recipients(db, target_role)

    date_str = datetime.now().strftime("%d %b %Y")
    if target_role == "TSI":
        default_subject = f"{ROLE_DISPLAY_NAMES['TSI']} Pending Dashboard & Weekly Trend Summary ({date_str})"
    elif target_role == "TA":
        default_subject = f"{ROLE_DISPLAY_NAMES['TA']} Pending Dashboard & Weekly Trend Summary ({date_str})"
    else:
        default_subject = f"Fleet Pending Dashboard & Weekly Trend Summary ({date_str})"

    from_mailbox = "data@ozellar.com"

    return PreviewPendingSummaryEmailResponse(
        role=target_role,
        stage=None,
        subject=default_subject,
        body=payload.body or "",
        from_mailbox=from_mailbox,
        default_to_emails=default_to_emails,
        default_cc_emails=default_cc_emails,
        attachment_filename=attachment_filename,
        attachment_filenames=attachment_filenames,
        items_count=item_count,
        html_body=html_body,
    )


@router.post("/dashboard-summary/send-email", response_model=SendPendingSummaryEmailResponse)
def send_pending_items_dashboard_summary_email(
    payload: SendPendingSummaryEmailRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> SendPendingSummaryEmailResponse:
    target_role = (payload.role or "ALL").strip().upper()
    if target_role not in ("ALL", "TSI", "TA"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid role. Must be 'ALL', 'TSI', or 'TA'.",
        )

    owners_map = vessel_owners.load_vessel_owners(db)
    items = _compute_pending_items(db, owners_map=owners_map)
    trend_map, week_labels = _compute_5_week_trends(db, items, owners_map=owners_map)
    tsi_groups, tsi_totals = _build_dashboard_role_groups("TSI", items, trend_map, owners_map=owners_map)
    ta_groups, ta_totals = _build_dashboard_role_groups("TA", items, trend_map, owners_map=owners_map)

    fleet_trend = []
    for w_idx in range(5):
        t_val = tsi_totals.weekly_trend[w_idx] if tsi_totals.weekly_trend else None
        ta_val = ta_totals.weekly_trend[w_idx] if ta_totals.weekly_trend else None
        if t_val is None or ta_val is None:
            fleet_trend.append(None)
        else:
            fleet_trend.append(t_val + ta_val)
    fleet_statuses, fleet_diff, fleet_status = _evaluate_trend_points(fleet_trend)

    fleet_totals = PendingDashboardTotals(
        requisition_total=tsi_totals.requisition_total + ta_totals.requisition_total,
        po_total=tsi_totals.po_total + ta_totals.po_total,
        invoice_total=tsi_totals.invoice_total + ta_totals.invoice_total,
        grand_total=tsi_totals.grand_total + ta_totals.grand_total,
        weekly_trend=fleet_trend,
        weekly_trend_statuses=fleet_statuses,
        trend_diff=fleet_diff,
        trend_status=fleet_status,
    )

    role_filter = [target_role] if target_role in ("TSI", "TA") else None
    items_for_role = items if not role_filter else [i for i in items if i.owner_role == target_role]
    role_suffix = ROLE_DISPLAY_NAMES[target_role].replace(" ", "_") if target_role in ("TSI", "TA") else "All"

    req_filename = f"Requisition_{role_suffix}_Pending_Ageing.xlsx"
    po_filename = f"Purchase_Order_{role_suffix}_Pending_Ageing.xlsx"
    inv_filename = f"Invoice_{role_suffix}_Pending_Ageing.xlsx"
    attachment_filenames = [req_filename, po_filename, inv_filename]
    attachment_filename = f"{req_filename}, {po_filename}, {inv_filename}"
    item_count = len(items_for_role)

    req_items = [i for i in items_for_role if (i.stage or "").strip().lower() == "requisition"]
    po_items = [i for i in items_for_role if (i.stage or "").strip().lower() == "purchase order"]
    inv_items = [i for i in items_for_role if (i.stage or "").strip().lower() == "invoice"]

    attachments_payload: list[dict] = []
    for stg_label, fname, stg_items in [
        ("Requisition", req_filename, req_items),
        ("Purchase Order", po_filename, po_items),
        ("Invoice", inv_filename, inv_items),
    ]:
        wb = _build_pending_items_ageing_workbook(
            items=stg_items,
            stage_filter=[stg_label],
            role_filter=role_filter,
            owners_map=owners_map,
        )
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        attachments_payload.append(
            {
                "name": fname,
                "contentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "contentBytes": buf.getvalue(),
            }
        )

    html_body = _build_dashboard_html_summary(
        tsi_groups=tsi_groups,
        ta_groups=ta_groups,
        tsi_totals=tsi_totals,
        ta_totals=ta_totals,
        fleet_totals=fleet_totals,
        week_labels=week_labels,
        role_label=target_role,
        filename=attachment_filename,
        attachment_filenames=attachment_filenames,
        custom_body=payload.body,
    )

    recipients, cc_recipients = _resolve_summary_recipients(
        db,
        target_role,
        to_emails=payload.to_emails,
        cc_emails=payload.cc_emails,
        test_email=payload.test_email,
    )

    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No active recipient emails provided or found for '{ROLE_DISPLAY_NAMES.get(target_role, target_role)}'.",
        )

    _validate_recipients(recipients, cc_recipients)

    date_str = datetime.now().strftime("%d %b %Y")
    if payload.subject and payload.subject.strip():
        subject = payload.subject.strip()
    elif target_role == "TSI":
        subject = f"{ROLE_DISPLAY_NAMES['TSI']} Pending Dashboard & Weekly Trend Summary ({date_str})"
    elif target_role == "TA":
        subject = f"{ROLE_DISPLAY_NAMES['TA']} Pending Dashboard & Weekly Trend Summary ({date_str})"
    else:
        subject = f"Fleet Pending Dashboard & Weekly Trend Summary ({date_str})"

    from_mailbox = "data@ozellar.com"

    try:
        send_mail(
            to_emails=recipients,
            subject=subject,
            html_body=html_body,
            from_mailbox=from_mailbox,
            cc_emails=cc_recipients,
            attachments=attachments_payload,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to send dashboard summary email: {e}",
        ) from e

    return SendPendingSummaryEmailResponse(
        sent=True,
        role=target_role,
        stage=None,
        recipients=recipients,
        cc_recipients=cc_recipients,
        subject=subject,
        from_mailbox=from_mailbox,
        attachment_filename=attachment_filename,
        attachment_filenames=attachment_filenames,
        items_count=item_count,
    )


@router.post("/dashboard-summary/record-snapshot")
def record_dashboard_weekly_snapshot(
    db: Session = Depends(get_db),
    force_week: int | None = Query(default=None),
) -> dict:
    """Manually records a snapshot for the current live backlog, advancing the snapshot week.
    Useful for testing or scheduled cron job triggers."""
    owners_map = vessel_owners.load_vessel_owners(db)
    items = _compute_pending_items(db, owners_map=owners_map)
    curr_counts = _collect_live_vessel_counts(items, owners_map)

    recorded = (
        db.query(PendingWeeklySnapshot.week_index, PendingWeeklySnapshot.snapshot_date)
        .distinct()
        .order_by(PendingWeeklySnapshot.week_index)
        .all()
    )
    max_week = max([w for w, _ in recorded], default=0)
    next_week = force_week if force_week is not None else (max_week + 1)
    today = date.today()

    for vessel, info in owners_map.items():
        for role in ("TSI", "TA"):
            owner_name = info.tsi_name if role == "TSI" else info.ta_name
            if not owner_name:
                continue
            c = curr_counts[(vessel, role)]
            db.add(
                PendingWeeklySnapshot(
                    week_index=next_week,
                    snapshot_date=today,
                    vessel_name=vessel,
                    owner_role=role,
                    owner_name=owner_name,
                    requisition_count=c["req"],
                    po_count=c["po"],
                    invoice_count=c["inv"],
                    total_count=c["total"],
                    critical_req_count=c["crit_req"],
                    ageing_90_req_count=c["age90_req"],
                )
            )
    db.commit()
    return {"status": "success", "recorded_week": next_week, "date": str(today)}


def _vessel_pr_scope_text(pr_type: str) -> str:
    if pr_type == "critical":
        return "are marked as Critical / High Priority and currently pending technical action"
    return "have been pending for more than 90 days"


def _default_vessel_pr_review_body(vessel_name: str, pr_type: str) -> str:
    scope_text = _vessel_pr_scope_text(pr_type)
    return (
        "Dear Captain,\n\n"
        f"Please be informed that the following purchase requisitions raised for {vessel_name} {scope_text}.\n\n"
        "We kindly request you to review the listed requisitions and confirm whether any of them are no longer required and can be cancelled:"
    )


def _build_vessel_pr_review_html(
    vessel_name: str,
    pr_type: str,
    items: list[PendingItemOut],
    tsi_name: str | None,
    ta_name: str | None,
    filename: str,
    custom_body: str | None = None,
) -> str:
    rows_html = []
    for idx, item in enumerate(items, start=1):
        age = item.ageing_days or 0
        if age > 90:
            age_badge = f'<span style="display:inline-block;padding:2px 7px;border-radius:4px;background:#FCE7F3;color:#831843;font-weight:700;font-size:11px;">{age}d</span>'
        elif age > 30:
            age_badge = f'<span style="display:inline-block;padding:2px 7px;border-radius:4px;background:#FEF3C7;color:#92400E;font-weight:700;font-size:11px;">{age}d</span>'
        else:
            age_badge = f'<span style="display:inline-block;padding:2px 7px;border-radius:4px;background:#EFF6FF;color:#1E40AF;font-weight:700;font-size:11px;">{age}d</span>'

        prio_str = _html_escape(str((item.priority or "NORMAL").upper()), quote=True)
        if item.critical:
            prio_badge = '<span style="display:inline-block;padding:2px 6px;border-radius:4px;background:#DC2626;color:#FFFFFF;font-weight:800;font-size:10px;">CRITICAL</span>'
        elif prio_str in ("URGENT/IMMEDIATE", "HIGH"):
            prio_badge = f'<span style="display:inline-block;padding:2px 6px;border-radius:4px;background:#F97316;color:#FFFFFF;font-weight:700;font-size:10px;">{prio_str}</span>'
        else:
            prio_badge = f'<span style="display:inline-block;padding:2px 6px;border-radius:4px;background:#E2E8F0;color:#475569;font-weight:600;font-size:10px;">{prio_str}</span>'

        date_formatted = item.reference_date.strftime("%d-%b-%Y") if item.reference_date else "—"
        dept = _html_escape(str(item.department or item.req_category or "Technical"), quote=True)
        title = _html_escape(str(item.title or "Requisition Items"), quote=True)
        st = _html_escape(str(item.status or "Pending"), quote=True)
        ref_no = _html_escape(str(item.reference_no or "—"), quote=True)

        rows_html.append(f"""
        <tr style="background:{'#FFFFFF' if idx % 2 != 0 else '#F8FAFC'};">
            <td style="padding:7px 10px;border:1px solid #CBD5E1;text-align:center;font-size:11px;color:#64748B;">{idx}</td>
            <td style="padding:7px 10px;border:1px solid #CBD5E1;font-weight:700;color:#0F172A;font-size:11.5px;white-space:nowrap;">{ref_no}</td>
            <td style="padding:7px 10px;border:1px solid #CBD5E1;font-size:11px;color:#334155;white-space:nowrap;">{date_formatted}</td>
            <td style="padding:7px 10px;border:1px solid #CBD5E1;font-size:11px;color:#475569;font-weight:600;">{dept}</td>
            <td style="padding:7px 10px;border:1px solid #CBD5E1;font-size:11.5px;color:#1E293B;">{title}</td>
            <td style="padding:7px 10px;border:1px solid #CBD5E1;text-align:center;">{prio_badge}</td>
            <td style="padding:7px 10px;border:1px solid #CBD5E1;text-align:center;font-size:11px;font-weight:700;color:#0F172A;">{st}</td>
            <td style="padding:7px 10px;border:1px solid #CBD5E1;text-align:center;">{age_badge}</td>
        </tr>
        """)

    rows_str = "".join(rows_html)

    scope_text = _vessel_pr_scope_text(pr_type)

    safe_vessel = _html_escape(str(vessel_name), quote=True)
    safe_filename = _html_escape(str(filename), quote=True)

    if custom_body is None:
        intro_html = f"""    <p style="margin:0 0 14px 0;font-size:14px;"><strong>Dear Captain,</strong></p>

    <p style="margin:0 0 12px 0;">
        Please be informed that the following purchase requisitions raised for <strong>{safe_vessel}</strong> {scope_text}.
    </p>

    <p style="margin:0 0 16px 0;">
        We kindly request you to review the listed requisitions and confirm whether any of them are no longer required and can be cancelled:
    </p>"""
    else:
        intro_html = _format_custom_email_body_html(custom_body, summary_top=False)

    body_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{safe_vessel} - Review of Pending Requisitions</title>
</head>
<body style="margin:0;padding:20px;background:#FFFFFF;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1E293B;font-size:13.5px;line-height:1.6;">

    <!-- VESSEL_PR_BODY_START -->
{intro_html}
    <!-- VESSEL_PR_BODY_END -->

    <table style="width:100%;border-collapse:collapse;border:1px solid #CBD5E1;font-size:11.5px;margin-bottom:16px;" cellpadding="0" cellspacing="0">
        <thead>
            <tr style="background:#0F172A;color:#FFFFFF;">
                <th style="padding:8px 10px;text-align:center;width:35px;">#</th>
                <th style="padding:8px 10px;text-align:left;width:155px;">PR Number</th>
                <th style="padding:8px 10px;text-align:left;width:95px;">Date</th>
                <th style="padding:8px 10px;text-align:left;width:85px;">Dept</th>
                <th style="padding:8px 10px;text-align:left;">Description / Equipment</th>
                <th style="padding:8px 10px;text-align:center;width:80px;">Priority</th>
                <th style="padding:8px 10px;text-align:center;width:95px;">Status</th>
                <th style="padding:8px 10px;text-align:center;width:75px;">Ageing</th>
            </tr>
        </thead>
        <tbody>
{rows_str}
        </tbody>
    </table>

    <p style="margin:0 0 14px 0;font-size:12.5px;color:#64748B;">
        The itemized Excel review workbook (<strong>{safe_filename}</strong>) has been generated and attached for your records and reference.
    </p>

    <p style="margin:16px 0 0 0;font-size:13px;color:#334155;">
        Best regards,<br>
        <strong>Technical &amp; Purchase Department</strong><br>
        Ozellar Marine
    </p>
</body>
</html>"""
    return body_html


def _build_vessel_pr_workbook(
    vessel_name: str,
    pr_type: str,
    items: list[PendingItemOut],
) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Requisition Review"
    ws.views.sheetView[0].showGridLines = True

    # Title Banner
    ws.merge_cells("A1:H1")
    ws.row_dimensions[1].height = 32
    c1 = ws["A1"]
    c1.value = f"OZELLAR MARINE MANAGEMENT • {vessel_name.upper()} REQUISITIONS TECHNICAL REVIEW"
    c1.fill = PatternFill("solid", fgColor="0F2942")
    c1.font = Font(name="Calibri", size=11, bold=True, color="FFFFFFFF")
    c1.alignment = Alignment(horizontal="center", vertical="center")

    # Subtitle
    ws.merge_cells("A2:H2")
    ws.row_dimensions[2].height = 20
    c2 = ws["A2"]
    c2.value = f"Generated on {datetime.now().strftime('%d-%b-%Y %H:%M')} | Total Scope: {len(items)} Requisitions | Max Ageing: {max([i.ageing_days or 0 for i in items], default=0)} Days"
    c2.fill = PatternFill("solid", fgColor="F1F5F9")
    c2.font = Font(name="Calibri", size=9.5, italic=True, color="FF475569")
    c2.alignment = Alignment(horizontal="center", vertical="center")

    ws.row_dimensions[3].height = 8

    # Headers
    headers = [
        ("Sl No.", 8, Alignment(horizontal="center", vertical="center")),
        ("Requisition No.", 22, Alignment(horizontal="center", vertical="center")),
        ("Created Date", 15, Alignment(horizontal="center", vertical="center")),
        ("Department", 16, Alignment(horizontal="left", vertical="center")),
        ("Description / Equipment", 42, Alignment(horizontal="left", vertical="center", wrap_text=True)),
        ("Priority", 14, Alignment(horizontal="center", vertical="center")),
        ("Status", 14, Alignment(horizontal="center", vertical="center")),
        ("Ageing (Days)", 14, Alignment(horizontal="center", vertical="center")),
    ]

    ws.row_dimensions[4].height = 24
    for col_idx, (h_title, width, align) in enumerate(headers, start=1):
        cell = ws.cell(row=4, column=col_idx, value=h_title)
        cell.fill = PatternFill("solid", fgColor="1E293B")
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        col_letter = get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = width

    border_thin = Border(
        left=Side(style="thin", color="E2E8F0"),
        right=Side(style="thin", color="E2E8F0"),
        top=Side(style="thin", color="E2E8F0"),
        bottom=Side(style="thin", color="E2E8F0"),
    )

    for row_idx, item in enumerate(items, start=5):
        ws.row_dimensions[row_idx].height = 24
        is_even = (row_idx % 2 == 0)
        row_fill = PatternFill("solid", fgColor="F8FAFC" if is_even else "FFFFFF")

        vals = [
            row_idx - 4,
            item.reference_no,
            item.reference_date.strftime("%d-%b-%Y") if item.reference_date else "—",
            item.department or item.req_category or "Technical",
            item.title or "Requisition Items",
            ("CRITICAL" if item.critical else (item.priority or "NORMAL")).upper(),
            item.status or "Pending",
            item.ageing_days or 0,
        ]

        for col_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.fill = row_fill
            cell.border = border_thin
            cell.alignment = headers[col_idx - 1][2]
            cell.font = Font(name="Calibri", size=9.5, color="FF0F172A")
            if col_idx == 8 and isinstance(val, int) and val > 90:
                cell.font = Font(name="Calibri", size=9.5, bold=True, color="FF991B1B")

    return wb


@router.post("/vessel-pr-review/preview-email", response_model=PreviewVesselPrReviewEmailResponse)
def preview_vessel_pr_review_email(
    payload: VesselPrReviewEmailRequest,
    db: Session = Depends(get_db),
) -> PreviewVesselPrReviewEmailResponse:
    target_vessel = payload.vessel_name.strip().upper()
    pr_type = (payload.pr_type or "ageing_90").strip().lower()
    role_filter = payload.role.strip().upper() if payload.role and payload.role.strip().upper() in ("TSI", "TA") else None

    owners_map = vessel_owners.load_vessel_owners(db)
    all_items = [i for i in _compute_pending_items(db, owners_map=owners_map) if i.stage == "Requisition"]
    vessel_items = [i for i in all_items if (i.vessel_name or "").strip().upper() == target_vessel]
    if role_filter:
        vessel_items = [i for i in vessel_items if i.owner_role == role_filter]

    if pr_type == "ageing_90":
        filtered_items = [i for i in vessel_items if (i.ageing_days or 0) > 90]
    elif pr_type == "critical":
        filtered_items = [i for i in vessel_items if i.critical is True]
    else:
        filtered_items = vessel_items

    filtered_items.sort(key=lambda x: (-(x.ageing_days or 0), x.reference_no or ""))

    info = owners_map.get(target_vessel)
    tsi_name = info.tsi_name if info else None
    ta_name = info.ta_name if info else None
    tsi_email = info.tsi_email if info else None
    ta_email = info.ta_email if info else None
    master_email = _get_vessel_master_email(target_vessel)

    to_emails = []
    if tsi_email:
        to_emails.append(tsi_email)
    if ta_email and ta_email not in to_emails:
        to_emails.append(ta_email)
    if master_email and master_email not in to_emails:
        to_emails.append(master_email)

    default_cc = ["purchase@ozellar.com"]

    clean_v_name = target_vessel.replace(" ", "_")
    if pr_type == "ageing_90":
        default_subject = f"{target_vessel} – Review of Requisitions Pending Over 90 Days"
        att_filename = f"{clean_v_name}_Overdue_PR_Review.xlsx"
    elif pr_type == "critical":
        default_subject = f"{target_vessel} – Review of Critical Requisitions"
        att_filename = f"{clean_v_name}_Critical_PR_Review.xlsx"
    else:
        default_subject = f"{target_vessel} – Review of Pending Requisitions"
        att_filename = f"{clean_v_name}_Requisitions_Review.xlsx"

    default_body = _default_vessel_pr_review_body(target_vessel, pr_type)
    html_body = _build_vessel_pr_review_html(
        vessel_name=target_vessel,
        pr_type=pr_type,
        items=filtered_items,
        tsi_name=tsi_name,
        ta_name=ta_name,
        filename=att_filename,
        custom_body=payload.body,
    )

    return PreviewVesselPrReviewEmailResponse(
        vessel_name=target_vessel,
        pr_type=pr_type,
        subject=default_subject,
        body=payload.body if payload.body is not None else default_body,
        from_mailbox="data@ozellar.com",
        default_to_emails=sorted(set(to_emails)),
        default_cc_emails=default_cc,
        items_count=len(filtered_items),
        items=filtered_items,
        html_body=html_body,
        attachment_filename=att_filename,
    )


@router.post("/vessel-pr-review/send-email", response_model=SendVesselPrReviewEmailResponse)
def send_vessel_pr_review_email(
    payload: VesselPrReviewEmailRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> SendVesselPrReviewEmailResponse:
    target_vessel = payload.vessel_name.strip().upper()
    pr_type = (payload.pr_type or "ageing_90").strip().lower()
    role_filter = payload.role.strip().upper() if payload.role and payload.role.strip().upper() in ("TSI", "TA") else None

    owners_map = vessel_owners.load_vessel_owners(db)
    all_items = [i for i in _compute_pending_items(db, owners_map=owners_map) if i.stage == "Requisition"]
    vessel_items = [i for i in all_items if (i.vessel_name or "").strip().upper() == target_vessel]
    if role_filter:
        vessel_items = [i for i in vessel_items if i.owner_role == role_filter]

    if pr_type == "ageing_90":
        filtered_items = [i for i in vessel_items if (i.ageing_days or 0) > 90]
    elif pr_type == "critical":
        filtered_items = [i for i in vessel_items if i.critical is True]
    else:
        filtered_items = vessel_items

    filtered_items.sort(key=lambda x: (-(x.ageing_days or 0), x.reference_no or ""))

    info = owners_map.get(target_vessel)
    tsi_name = info.tsi_name if info else None
    ta_name = info.ta_name if info else None
    clean_v_name = target_vessel.replace(" ", "_")
    if pr_type == "ageing_90":
        default_subject = f"{target_vessel} – Review of Requisitions Pending Over 90 Days"
        att_filename = f"{clean_v_name}_Overdue_PR_Review.xlsx"
    elif pr_type == "critical":
        default_subject = f"{target_vessel} – Review of Critical Requisitions"
        att_filename = f"{clean_v_name}_Critical_PR_Review.xlsx"
    else:
        default_subject = f"{target_vessel} – Review of Pending Requisitions"
        att_filename = f"{clean_v_name}_Requisitions_Review.xlsx"

    subject = payload.subject.strip() if payload.subject and payload.subject.strip() else default_subject

    # Recipients
    if payload.test_email and payload.test_email.strip():
        recipients = [payload.test_email.strip()]
        cc_recipients = []
    elif payload.to_emails and len(payload.to_emails) > 0:
        recipients = sorted({e.strip() for e in payload.to_emails if e and e.strip()})
        cc_source = payload.cc_emails if payload.cc_emails is not None else []
        cc_recipients = sorted({e.strip() for e in cc_source if e and e.strip()})
    else:
        tsi_email = info.tsi_email if info else None
        ta_email = info.ta_email if info else None
        master_email = _get_vessel_master_email(target_vessel)
        to_set = set()
        if tsi_email:
            to_set.add(tsi_email)
        if ta_email:
            to_set.add(ta_email)
        if master_email:
            to_set.add(master_email)
        recipients = sorted(to_set)
        cc_recipients = ["purchase@ozellar.com"]

    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No recipient email addresses available for vessel '{target_vessel}'.",
        )

    _validate_recipients(recipients, cc_recipients)

    # Build workbook
    wb = _build_vessel_pr_workbook(target_vessel, pr_type, filtered_items)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    att_bytes = buf.getvalue()

    # Build HTML
    html_body = _build_vessel_pr_review_html(
        vessel_name=target_vessel,
        pr_type=pr_type,
        items=filtered_items,
        tsi_name=tsi_name,
        ta_name=ta_name,
        filename=att_filename,
        custom_body=payload.body,
    )

    try:
        send_mail(
            to_emails=recipients,
            subject=subject,
            html_body=html_body,
            from_mailbox="data@ozellar.com",
            cc_emails=cc_recipients,
            attachments=[
                {
                    "name": att_filename,
                    "contentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "contentBytes": att_bytes,
                }
            ],
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to send vessel PR review email: {e}",
        ) from e

    return SendVesselPrReviewEmailResponse(
        sent=True,
        vessel_name=target_vessel,
        pr_type=pr_type,
        recipients=recipients,
        cc_recipients=cc_recipients,
        subject=subject,
        from_mailbox="data@ozellar.com",
        attachment_filename=att_filename,
        items_count=len(filtered_items),
    )


@router.get("/filter-options", response_model=PendingItemsFilterOptions)
def get_pending_items_filter_options(db: Session = Depends(get_db)) -> PendingItemsFilterOptions:
    items = _compute_pending_items(db)
    return PendingItemsFilterOptions(
        vessel_name=sorted({i.vessel_name for i in items if i.vessel_name}),
        stage=sorted({i.stage for i in items if i.stage}),
        owner_name=sorted({i.owner_name for i in items if i.owner_name}),
        status=sorted({i.status for i in items if i.status}),
    )


def _normalize_currency(code: str | None) -> str:
    c = (code or "").strip().upper()
    return c or "UNK"


def _fetch_vendor_payment_invoices(db: Session, fleet: str) -> list[VendorPaymentInvoiceItem]:
    """Loads eligible Finally Approved non-crew invoices for 'amns' or 'other' fleet."""
    excluded_po_nos = {r[0] for r in db.query(ExcludedCategoryPo.po_no).all()}

    def _is_crew_category(category_name: str | None, po_nos: str | None) -> bool:
        if _normalize_category(category_name) in _EXCLUDED_CATEGORIES:
            return True
        return bool(po_nos) and any(p.strip() in excluded_po_nos for p in po_nos.split(","))

    items: list[VendorPaymentInvoiceItem] = []

    if fleet == "amns":
        rows = db.query(
            ApprovedInvoiceEntry.vendor_name,
            ApprovedInvoiceEntry.invoice_no,
            ApprovedInvoiceEntry.vendor_invoice_no,
            ApprovedInvoiceEntry.vessel_name,
            ApprovedInvoiceEntry.po_nos,
            ApprovedInvoiceEntry.invoice_date,
            ApprovedInvoiceEntry.currency_code,
            ApprovedInvoiceEntry.amount,
            ApprovedInvoiceEntry.status,
            ApprovedInvoiceEntry.payment_status,
            ApprovedInvoiceEntry.category_name,
        ).all()
        for (
            vendor_name,
            invoice_no,
            vendor_invoice_no,
            vessel_name,
            po_nos,
            invoice_date,
            currency_code,
            amount,
            inv_status,
            payment_status,
            category_name,
        ) in rows:
            if not vendor_name or not vendor_name.strip():
                continue
            if _is_crew_category(category_name, po_nos):
                continue
            items.append(
                VendorPaymentInvoiceItem(
                    vendor_name=vendor_name.strip(),
                    invoice_no=invoice_no,
                    vendor_invoice_no=vendor_invoice_no,
                    vessel_name=vessel_name,
                    po_nos=po_nos,
                    invoice_date=invoice_date,
                    currency=_normalize_currency(currency_code),
                    amount=amount or Decimal("0"),
                    approval_status=inv_status,
                    is_paid=(payment_status == "PAID"),
                )
            )
    elif fleet == "other":
        rows = db.query(
            SmartpalInvoiceEntry.vendor_name,
            SmartpalInvoiceEntry.invoice_no,
            SmartpalInvoiceEntry.vendor_invoice_no,
            SmartpalInvoiceEntry.vessel_name,
            SmartpalInvoiceEntry.po_nos,
            SmartpalInvoiceEntry.invoice_date,
            SmartpalInvoiceEntry.currency_code,
            SmartpalInvoiceEntry.amount,
            SmartpalInvoiceEntry.status,
            SmartpalInvoiceEntry.paid_status,
            SmartpalInvoiceEntry.category_name,
        ).all()
        for (
            vendor_name,
            invoice_no,
            vendor_invoice_no,
            vessel_name,
            po_nos,
            invoice_date,
            currency_code,
            amount,
            inv_status,
            paid_status,
            category_name,
        ) in rows:
            if not vendor_name or not vendor_name.strip():
                continue
            vessel_upper = (vessel_name or "").strip().upper()
            if not vessel_upper or vessel_upper in _AMNS_VESSEL_NAMES_UPPER:
                continue
            if inv_status != "Finally Approved":
                continue
            if _is_crew_category(category_name, po_nos):
                continue
            items.append(
                VendorPaymentInvoiceItem(
                    vendor_name=vendor_name.strip(),
                    invoice_no=invoice_no,
                    vendor_invoice_no=vendor_invoice_no,
                    vessel_name=vessel_name,
                    po_nos=po_nos,
                    invoice_date=invoice_date,
                    currency=_normalize_currency(currency_code),
                    amount=amount or Decimal("0"),
                    approval_status=inv_status,
                    is_paid=((paid_status or "").strip().upper() == "PAID"),
                )
            )
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="fleet must be 'amns' or 'other'")

    return items


def _usd_totals(
    currency_totals: list[VendorPaymentCurrencyTotal],
    fx: FxSnapshot | None,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, list[str]]:
    """Sums per-currency paid/unpaid/total into USD. (None x3, []) when no rates are available at all;
    currencies without a rate are skipped and named in the last element so the UI can flag the figure."""
    if fx is None:
        return None, None, None, []
    paid = unpaid = Decimal("0")
    missing: list[str] = []
    for ct in currency_totals:
        p = fx.to_usd(ct.paid_amount, ct.currency)
        u = fx.to_usd(ct.unpaid_amount, ct.currency)
        if p is None or u is None:
            missing.append(ct.currency)
            continue
        paid += p
        unpaid += u
    q = Decimal("0.01")
    return paid.quantize(q), unpaid.quantize(q), (paid + unpaid).quantize(q), missing


def _aggregate_vendor_payment_summary(
    fleet: str,
    invoices: list[VendorPaymentInvoiceItem],
    search: str | None,
    fx: FxSnapshot | None = None,
) -> VendorPaymentSummaryResponse:
    # (vendor_name, currency) -> [paid_amount, unpaid_amount, paid_count, unpaid_count]
    buckets: dict[tuple[str, str], list] = defaultdict(lambda: [Decimal("0"), Decimal("0"), 0, 0])
    q = search.strip().casefold() if search else None

    for itm in invoices:
        if q and q not in itm.vendor_name.casefold():
            continue
        bucket = buckets[(itm.vendor_name, itm.currency)]
        if itm.is_paid:
            bucket[0] += itm.amount
            bucket[2] += 1
        else:
            bucket[1] += itm.amount
            bucket[3] += 1

    vendor_currencies: dict[str, list[VendorPaymentCurrencyTotal]] = defaultdict(list)
    vendor_counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [paid_count, unpaid_count]
    fleet_currency_totals: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal("0"), Decimal("0")])

    for (vendor_name, currency), (paid_amt, unpaid_amt, paid_cnt, unpaid_cnt) in buckets.items():
        vendor_currencies[vendor_name].append(
            VendorPaymentCurrencyTotal(
                currency=currency,
                paid_amount=paid_amt,
                unpaid_amount=unpaid_amt,
                total_amount=paid_amt + unpaid_amt,
            )
        )
        vendor_counts[vendor_name][0] += paid_cnt
        vendor_counts[vendor_name][1] += unpaid_cnt
        fleet_currency_totals[currency][0] += paid_amt
        fleet_currency_totals[currency][1] += unpaid_amt

    vendor_rows: list[VendorPaymentVendorRow] = []
    for vendor_name, currency_totals in vendor_currencies.items():
        currency_totals.sort(key=lambda c: -c.total_amount)
        primary = currency_totals[0] if currency_totals else None
        paid_cnt, unpaid_cnt = vendor_counts[vendor_name]
        paid_percent = None
        if primary:
            paid_percent = float(primary.paid_amount / primary.total_amount * 100) if primary.total_amount else 0.0
        paid_usd, unpaid_usd, total_usd, usd_missing = _usd_totals(currency_totals, fx)
        vendor_rows.append(
            VendorPaymentVendorRow(
                vendor_name=vendor_name,
                invoice_count=paid_cnt + unpaid_cnt,
                paid_invoice_count=paid_cnt,
                unpaid_invoice_count=unpaid_cnt,
                currency_totals=currency_totals,
                primary_currency=primary.currency if primary else None,
                paid_percent=paid_percent,
                paid_usd=paid_usd,
                unpaid_usd=unpaid_usd,
                total_usd=total_usd,
                usd_missing_currencies=usd_missing,
            )
        )

    vendor_rows.sort(key=lambda v: (-v.invoice_count, v.vendor_name))

    fleet_currency_list = [
        VendorPaymentCurrencyTotal(
            currency=currency,
            paid_amount=paid_amt,
            unpaid_amount=unpaid_amt,
            total_amount=paid_amt + unpaid_amt,
        )
        for currency, (paid_amt, unpaid_amt) in sorted(fleet_currency_totals.items())
    ]
    f_paid_usd, f_unpaid_usd, f_total_usd, f_missing = _usd_totals(fleet_currency_list, fx)
    totals = VendorPaymentFleetTotals(
        vendor_count=len(vendor_rows),
        invoice_count=sum(v.invoice_count for v in vendor_rows),
        paid_invoice_count=sum(v.paid_invoice_count for v in vendor_rows),
        unpaid_invoice_count=sum(v.unpaid_invoice_count for v in vendor_rows),
        currency_totals=fleet_currency_list,
        paid_usd=f_paid_usd,
        unpaid_usd=f_unpaid_usd,
        total_usd=f_total_usd,
        usd_missing_currencies=f_missing,
    )

    return VendorPaymentSummaryResponse(
        fleet=fleet,
        vendors=vendor_rows,
        totals=totals,
        fx_rates_as_of=fx.as_of if fx else None,
    )


# Same 9-field "vendor details" definition as vendor_management.py's Vendor Details / Bank Details
# Status columns (VENDOR_DETAIL_FIELDS in VendorManagementTable.tsx + _BANK_MANDATORY_FIELDS in
# vendor_management.py) — kept as a separate copy here since this module's vendor rows are keyed by
# free-text vendor_name, not vendor_code; update both by hand if either set of fields changes.
_VENDOR_MASTER_DETAIL_FIELDS: list[tuple[str, str]] = [
    ("email", "Email"),
    ("phone_1", "Mobile"),
    ("address", "Address"),
]
# IBAN was dropped from this mandatory set 2026-12-10 (confirmed with the user) — it's no longer
# required for completeness, but still surfaced folded into the Account Number row's label (see
# _vendor_account_number_label) whenever SmartPAL has it on file.
_VENDOR_BANK_DETAIL_FIELDS: list[tuple[str, str]] = [
    ("beneficiary_name", "Beneficiary Name"),
    ("bank_name", "Bank Name"),
    ("branch_name", "Branch Name"),
    ("account_number", "Account Number"),
    ("swift_code", "Swift Code"),
]


def _vendor_account_number_label(bank_row: VendorBankDetail | None) -> str:
    return "Account Number / IBAN" if bank_row and bank_row.iban else "Account Number"


def _vendor_bank_field_label(attr: str, label: str, bank_row: VendorBankDetail | None) -> str:
    return _vendor_account_number_label(bank_row) if attr == "account_number" else label


def _attach_vendor_details_missing(db: Session, vendor_rows: list[VendorPaymentVendorRow]) -> None:
    """Populates vendor_details_missing_fields and vendor_details_all_fields on each row in place,
    matched by normalized vendor name (same stance as _resolve_vendor_email above —
    smartpal_invoice_entries.vendor_name is free text, not a foreign key to vendor_master_entries).
    A vendor with no matching master row is treated as fully missing (8/8), same stance
    vendor_management.py takes for an untracked vendor."""
    if not vendor_rows:
        return

    masters_by_name: dict[str, VendorMasterEntry] = {}
    for m in db.query(VendorMasterEntry).all():
        if m.vendor_name:
            masters_by_name.setdefault(m.vendor_name.strip().casefold(), m)

    vendor_codes = {m.vendor_code for m in masters_by_name.values()}
    bank_rows_by_code: dict[str, VendorBankDetail] = {}
    if vendor_codes:
        for row in db.query(VendorBankDetail).filter(VendorBankDetail.vendor_code.in_(vendor_codes)).all():
            existing = bank_rows_by_code.get(row.vendor_code)
            if existing is None or (row.is_default and not existing.is_default):
                bank_rows_by_code[row.vendor_code] = row

    master_labels = [label for _, label in _VENDOR_MASTER_DETAIL_FIELDS]
    for row in vendor_rows:
        master = masters_by_name.get(row.vendor_name.strip().casefold())
        bank_row = bank_rows_by_code.get(master.vendor_code) if master else None
        bank_labels = [_vendor_bank_field_label(attr, label, bank_row) for attr, label in _VENDOR_BANK_DETAIL_FIELDS]
        all_labels = master_labels + bank_labels
        row.vendor_details_all_fields = all_labels

        if not master:
            row.vendor_details_missing_fields = list(all_labels)
            continue
        missing = [label for attr, label in _VENDOR_MASTER_DETAIL_FIELDS if not getattr(master, attr)]
        if not bank_row:
            missing.extend(bank_labels)
        else:
            missing.extend(
                _vendor_bank_field_label(attr, label, bank_row)
                for attr, label in _VENDOR_BANK_DETAIL_FIELDS
                if not getattr(bank_row, attr)
            )
        row.vendor_details_missing_fields = missing


def _compute_vendor_payment_summary(db: Session, fleet: str, search: str | None) -> VendorPaymentSummaryResponse:
    """Vendor-wise paid vs unpaid invoice totals for the Vendor Payment tab (Finally Approved
    non-crew invoices, keeping amounts per currency)."""
    invoices = _fetch_vendor_payment_invoices(db, fleet)
    summary = _aggregate_vendor_payment_summary(fleet, invoices, search, get_fx_snapshot())
    _attach_vendor_details_missing(db, summary.vendors)
    return summary


@router.get("/vendor-payment-summary", response_model=VendorPaymentSummaryResponse)
def get_vendor_payment_summary(
    db: Session = Depends(get_db),
    fleet: str = Query(default="amns", pattern="^(amns|other)$"),
    search: str | None = Query(default=None),
) -> VendorPaymentSummaryResponse:
    return _compute_vendor_payment_summary(db, fleet, search)


@router.get("/vendor-payment-summary/export")
def export_vendor_payment_summary(
    db: Session = Depends(get_db),
    fleet: str = Query(default="amns", pattern="^(amns|other|both)$"),
    search: str | None = Query(default=None),
    status_filter: str = Query(default="all", alias="status", pattern="^(all|unpaid|paid)$"),
    currency: str | None = Query(default=None),
    sort_by: str = Query(
        default="invoiceCount",
        pattern="^(vendorName|invoiceCount|paidInvoiceCount|unpaidInvoiceCount|paidAmount|unpaidAmount|totalAmount|paidPercent|paidUsd|unpaidUsd|totalUsd)$",
    ),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
) -> StreamingResponse:
    """Exports the Vendor Payment Detailed ledger table for AMNS Vessels, Other Vessels, or both,
    along with clickable drill-down invoice detail sheets (All / Paid / Unpaid)."""
    fleets = ("amns", "other") if fleet == "both" else (fleet,)
    invoices_by_fleet = {f: _fetch_vendor_payment_invoices(db, f) for f in fleets}
    fx = get_fx_snapshot()
    summaries = [_aggregate_vendor_payment_summary(f, invoices_by_fleet[f], None, fx) for f in fleets]
    for summary in summaries:
        _attach_vendor_details_missing(db, summary.vendors)
    workbook = build_vendor_payment_workbook(
        summaries,
        invoices_by_fleet=invoices_by_fleet,
        search=search,
        status_filter=status_filter,
        currency_filter=currency,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    if fleet == "amns":
        filename = "AMNS_Vessels_Vendor_Payment_Ledger.xlsx"
    elif fleet == "other":
        filename = "Other_Vessels_Vendor_Payment_Ledger.xlsx"
    else:
        filename = "All_Fleets_Vendor_Payment_Ledger.xlsx"

    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _resolve_vendor_email(vendor_name: str | None, db: Session) -> str | None:
    """Looks up the vendor's registered email from vendor_master_entries (the nightly SmartPAL
    vendor list scrape, ~1,098 vendors — see that model's docstring), matched by normalized name
    since smartpal_invoice_entries.vendor_name is free text copied from the invoice row, not a
    foreign key. Same normalize-and-compare-in-Python stance as the rest of this module (cheap at
    this table size) rather than a SQL-side lower()/trim() filter."""
    if not vendor_name:
        return None
    target = vendor_name.strip().casefold()
    for vn, email in db.query(VendorMasterEntry.vendor_name, VendorMasterEntry.email).all():
        if (vn or "").strip().casefold() == target and email and email.strip():
            return email.strip()
    return None


def _get_disputed_invoice_or_404(invoice_no: str, db: Session) -> SmartpalInvoiceEntry:
    inv = (
        db.query(SmartpalInvoiceEntry)
        .filter(SmartpalInvoiceEntry.invoice_no == invoice_no, SmartpalInvoiceEntry.status == _DISPUTED_ROLE)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No disputed invoice found for '{invoice_no}'.")
    return inv


def _build_dispute_mail_subject_body(inv: SmartpalInvoiceEntry) -> tuple[str, str]:
    # Sign-off is always "Purchase Team" regardless of which logged-in user sends it — confirmed
    # with the user 2026-11-27. The From address still reflects the actual sender's mailbox; only
    # the visible signature is fixed.
    #
    # The vendor only recognizes their OWN invoice number, not SmartPAL's internal one — confirmed
    # with the user 2026-11-27 (same reasoning as the Disputed table's "Vendor Invoice No." column,
    # which this mirrors). Falls back to SmartPAL's own number only on the rare row where
    # vendor_invoice_no wasn't scraped/populated.
    display_invoice_no = inv.vendor_invoice_no or inv.invoice_no or ""
    subject = f"Dispute on Invoice {display_invoice_no} — Action Required"
    remarks = inv.disputed_remarks or "No remarks were provided."
    body = (
        f"Dear {inv.vendor_name or 'Vendor'},<br><br>"
        f"Your invoice <b>{display_invoice_no}</b>"
        + (f" for vessel <b>{inv.vessel_name}</b>" if inv.vessel_name else "")
        + " has been disputed, with the following remark:<br><br>"
        f"<i>\"{remarks}\"</i><br><br>"
        "Kindly review and revert to us at the earliest so this can be resolved.<br><br>"
        "Regards,<br>"
        "Purchase Team"
    )
    return subject, body


@router.post("/invoice-dispute-mail/preview", response_model=InvoiceDisputeMailPreviewResponse)
def preview_invoice_dispute_mail(
    payload: InvoiceDisputeMailPreviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> InvoiceDisputeMailPreviewResponse:
    inv = _get_disputed_invoice_or_404(payload.invoice_no, db)
    vendor_email = _resolve_vendor_email(inv.vendor_name, db)
    subject, body = _build_dispute_mail_subject_body(inv)

    return InvoiceDisputeMailPreviewResponse(
        invoice_no=inv.invoice_no or payload.invoice_no,
        vessel_name=inv.vessel_name,
        vendor_name=inv.vendor_name,
        subject=subject,
        body=body,
        default_to_emails=[vendor_email] if vendor_email else [],
        vendor_email_found=vendor_email is not None,
        from_mailbox=current_user.email,
    )


@router.post("/invoice-dispute-mail/send", response_model=SendInvoiceDisputeMailResponse)
def send_invoice_dispute_mail(
    payload: SendInvoiceDisputeMailRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> SendInvoiceDisputeMailResponse:
    # Confirms the invoice is still a real, currently-Disputed row before sending — same
    # defense-in-depth stance as everything else in this module, not strictly needed for mail
    # sending itself but keeps this endpoint from being usable to spam an arbitrary address with
    # an arbitrary subject/body unrelated to any real dispute.
    _get_disputed_invoice_or_404(payload.invoice_no, db)

    recipients = sorted({e.strip() for e in payload.to_emails if e and e.strip()})
    cc_recipients = sorted({e.strip() for e in (payload.cc_emails or []) if e and e.strip()})
    if not recipients:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No recipient email provided.")
    _validate_recipients(recipients, cc_recipients)

    if not payload.subject.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Subject cannot be empty.")
    if not payload.body.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email body cannot be empty.")

    try:
        send_mail(
            to_emails=recipients,
            subject=payload.subject.strip(),
            html_body=payload.body,
            from_mailbox=current_user.email,
            cc_emails=cc_recipients,
        )
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Failed to send email: {e}") from e

    return SendInvoiceDisputeMailResponse(
        sent=True,
        recipients=recipients,
        cc_recipients=cc_recipients,
        subject=payload.subject.strip(),
        from_mailbox=current_user.email,
    )


_BLOCK_COLUMNS: list[tuple[str, int, Alignment]] = [
    ("Sl No.", 8, Alignment(horizontal="center", vertical="center")),
    ("Stage", 16, Alignment(horizontal="center", vertical="center")),
    ("Reference No.", 22, Alignment(horizontal="center", vertical="center")),
    ("Title / Description", 38, Alignment(horizontal="left", vertical="center", wrap_text=True)),
    ("Vendor", 26, Alignment(horizontal="left", vertical="center")),
    ("Status", 16, Alignment(horizontal="center", vertical="center")),
    ("Ageing (Days)", 14, Alignment(horizontal="center", vertical="center")),
    ("Reference Date", 16, Alignment(horizontal="center", vertical="center")),
]


def _build_pending_items_ageing_workbook(
    items: list[PendingItemOut],
    stage_filter: list[str] | None = None,
    role_filter: list[str] | None = None,
    search_filter: str | None = None,
    vessel_filter: list[str] | None = None,
    owner_filter: list[str] | None = None,
    ageing_bracket_filter: str | None = None,
    owners_map: dict[str, vessel_owners.VesselOwnerInfo] | None = None,
) -> Workbook:
    """Build an interactive, modern standard Excel report (.xlsx):
    - When exporting Invoice items:
      * Sheet 1 ('Vendor Summary'): High-level vendor-grouped matrix showing all vendors in rows,
        columns grouped by Ageing (Above 90 Days, 30-90 Days, Below 30 Days) with TSI/TA
        separation. Non-zero counts are clickable hyperlinks jumping directly to that vendor's items.
      * Sheet 2 ('Ageing Summary'): Vessel-grouped matrix with TSI/TA separation.
      * Sheet 3 ('Above 90 Days'): Critical items > 90 days pending, organized into dedicated visual cards.
      * Sheet 4 ('30 - 90 Days'): Items 31-90 days pending, organized into dedicated visual cards.
      * Sheet 5 ('Below 30 Days'): Items <= 30 days pending, organized into dedicated visual cards.
      * Sheet 6 ('All Details'): Complete fleet items list, organized into dedicated visual cards.
    - When exporting other stages (Requisition, PO):
      * 5 clean sheets starting with 'Ageing Summary' matrix.

    Clicking any cell count in the Summary matrix jumps directly to that specific block or vendor!
    """
    workbook = Workbook()

    # ─────────────────────────────────────────────────────────────────────────
    # REFINED MODERN PROFESSIONAL PALETTE (Sophisticated & Harmonious)
    # ─────────────────────────────────────────────────────────────────────────
    NAVY_TOP = "0F2942"          # Deep Maritime Navy
    SLATE_SUBTITLE = "F8FAFC"    # Crisp light slate
    BORDER_LIGHT = "E2E8F0"      # Light slate border
    BORDER_CARD = "CBD5E1"       # Subtle card outline
    ZEBRA_FILL = "F8FAFC"        # Very subtle row alternation

    # Harmonious Header Colors (Balanced, corporate, elegant)
    COLOR_VESSEL_HDR = "1E293B"   # Slate 800 (used for TSI block headers & vessel columns)
    COLOR_VESSEL_SUB = "334155"   # Slate 700 (used for TA block headers & subheaders)
    COLOR_0_30_HDR = "1E3A8A"     # Deep Sapphire Navy
    COLOR_30_90_HDR = "854D0E"    # Refined Warm Bronze / Ochre
    COLOR_90_PLUS_HDR = "831843"  # Refined Deep Wine / Burgundy
    COLOR_TOTAL_HDR = "0F172A"    # Executive Charcoal Navy

    # Subheaders (Tier 2 in Summary)
    COLOR_0_30_SUB = "2563EB"
    COLOR_30_90_SUB = "B45309"
    COLOR_90_PLUS_SUB = "9F1239"
    COLOR_TOTAL_SUB = "1E293B"

    # Number Colors in Data Rows (NO UNDERLINE, Clean and Bold!)
    COLOR_0_30_NUM = "1E3A8A"
    COLOR_30_90_NUM = "854D0E"
    COLOR_90_PLUS_NUM = "831843"
    COLOR_TOTAL_NUM = "0F172A"

    # Soft Badge Colors in Detail Sheets
    PILL_0_30_BG = "EFF6FF"
    PILL_0_30_FG = "1E40AF"
    PILL_30_90_BG = "FEF3C7"
    PILL_30_90_FG = "92400E"
    PILL_90_PLUS_BG = "FCE7F3"
    PILL_90_PLUS_FG = "831843"

    # Fonts (Full 8-char ARGB hex for crisp rendering)
    font_title = Font(name="Calibri", size=14, bold=True, color="FFFFFFFF")
    font_subtitle = Font(name="Calibri", size=9, italic=True, color="FF475569")
    font_tier1 = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
    font_tier2 = Font(name="Calibri", size=9.5, bold=True, color="FFFFFFFF")
    font_vessel_name = Font(name="Calibri", size=9.5, bold=True, color="FF0F172A")
    font_incharge = Font(name="Calibri", size=9.5, color="FF475569")
    font_cell_muted = Font(name="Calibri", size=9.5, color="FF94A3B8")
    font_nav_back = Font(name="Calibri", size=9.5, bold=True, color="FFFFFFFF")
    font_detail_data = Font(name="Calibri", size=9.5, color="FF1E293B")
    font_detail_data_bold = Font(name="Calibri", size=9.5, bold=True, color="FF0F172A")

    font_block_hdr = Font(name="Calibri", size=11, bold=True, color="FFFFFFFF")
    font_block_subhdr = Font(name="Calibri", size=9, bold=True, color="FFFFFFFF")
    font_block_tot = Font(name="Calibri", size=9.5, bold=True, color="FF0F172A")

    # Fills
    fill_title = PatternFill("solid", fgColor=NAVY_TOP)
    fill_subtitle = PatternFill("solid", fgColor=SLATE_SUBTITLE)
    fill_white = PatternFill("solid", fgColor="FFFFFF")
    fill_zebra = PatternFill("solid", fgColor=ZEBRA_FILL)
    fill_grand = PatternFill("solid", fgColor=COLOR_TOTAL_HDR)

    # Borders
    border_cell = Border(
        left=Side(style="thin", color=BORDER_LIGHT),
        right=Side(style="thin", color=BORDER_LIGHT),
        top=Side(style="thin", color=BORDER_LIGHT),
        bottom=Side(style="thin", color=BORDER_LIGHT),
    )
    border_grand = Border(
        left=Side(style="thin", color=COLOR_TOTAL_HDR),
        right=Side(style="thin", color=COLOR_TOTAL_HDR),
        top=Side(style="medium", color=COLOR_TOTAL_HDR),
        bottom=Side(style="double", color=COLOR_TOTAL_HDR),
    )
    border_card = Border(
        left=Side(style="thin", color=BORDER_CARD),
        right=Side(style="thin", color=BORDER_CARD),
        top=Side(style="thin", color=BORDER_CARD),
        bottom=Side(style="thin", color=BORDER_CARD),
    )
    border_block_tot = Border(
        left=Side(style="thin", color=BORDER_CARD),
        right=Side(style="thin", color=BORDER_CARD),
        top=Side(style="thin", color=BORDER_CARD),
        bottom=Side(style="medium", color=COLOR_VESSEL_HDR),
    )

    align_center = Alignment(horizontal="center", vertical="center")
    align_left = Alignment(horizontal="left", vertical="center")
    align_text_wrap = Alignment(horizontal="left", vertical="center", wrap_text=True)

    def style_range(ws, min_col: int, min_row: int, max_col: int, max_row: int, fill=None, font=None, alignment=None, border=None):
        for r in range(min_row, max_row + 1):
            for c in range(min_col, max_col + 1):
                cell = ws.cell(row=r, column=c)
                if fill is not None:
                    cell.fill = fill
                if font is not None:
                    cell.font = font
                if alignment is not None:
                    cell.alignment = alignment
                if border is not None:
                    cell.border = border

    def set_link(cell, sheet_name: str, target_coord: str = "A1", font=None):
        cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{sheet_name}'!{target_coord}")
        if font is not None:
            cell.font = font

    # Classify items into buckets
    def bucket_key(age: int | None) -> str:
        if age is None or age <= 30:
            return "0_30"
        elif age <= 90:
            return "30_90"
        else:
            return "90_plus"

    items_0_30 = [i for i in items if bucket_key(i.ageing_days) == "0_30"]
    items_30_90 = [i for i in items if bucket_key(i.ageing_days) == "30_90"]
    items_90_plus = [i for i in items if bucket_key(i.ageing_days) == "90_plus"]

    # Active vessels list
    if vessel_filter:
        active_vessels = sorted({v.strip().upper() for v in vessel_filter if v.strip()})
    else:
        all_v = set(owners_map.keys()) if owners_map else set()
        for itm in items:
            if itm.vessel_name:
                all_v.add(itm.vessel_name.strip().upper())
        active_vessels = sorted(all_v)

    # Subtitle metadata & active filters
    clean_roles = [r.strip().upper() for r in (role_filter or []) if r and r.strip().upper() != "ALL"]
    if clean_roles:
        clean_role_display = ROLE_DISPLAY_NAMES.get(clean_roles[0], clean_roles[0])
        role_label = f"{clean_role_display} Pending"
        role_banner_prefix = f"{clean_role_display.upper()} PENDING ITEMS"
    else:
        role_label = f"All Pending ({ROLE_DISPLAY_NAMES['TSI']} & {ROLE_DISPLAY_NAMES['TA']})"
        role_banner_prefix = f"{ROLE_DISPLAY_NAMES['TSI'].upper()} / {ROLE_DISPLAY_NAMES['TA'].upper()} PENDING ITEMS"

    meta_parts: list[str] = []
    if stage_filter:
        meta_parts.append(f"Stage: {', '.join(stage_filter)}")
    meta_parts.append(f"Role: {role_label}")
    if vessel_filter:
        meta_parts.append(f"Vessels: {len(vessel_filter)} selected")
    if owner_filter:
        meta_parts.append(f"Owners: {', '.join(owner_filter)}")
    if ageing_bracket_filter:
        meta_parts.append(f"Bracket: {ageing_bracket_filter}")
    if search_filter:
        meta_parts.append(f"Search: '{search_filter}'")
    meta_parts.append(f"Generated: {datetime.now().strftime('%d-%b-%Y %H:%M')}")
    meta_parts.append(f"Total Pending: {len(items)}")
    subtitle_text = "   |   ".join(meta_parts)

    # For Invoice stage, items have no title/description (title=None). Omit column entirely!
    is_invoice = (
        (stage_filter and any(s.strip().lower() == "invoice" for s in stage_filter) and len(stage_filter) == 1)
        or (bool(items) and all((i.stage or "").strip().lower() == "invoice" for i in items))
    )

    if is_invoice:
        ws_vendor = workbook.active
        ws_vendor.title = "Vendor Summary"
        ws_vendor.views.sheetView[0].showGridLines = True

    if is_invoice:
        block_columns: list[tuple[str, int, Alignment]] = [
            ("Sl No.", 8, align_center),
            ("Stage", 16, align_center),
            ("Reference No.", 24, align_center),
            ("Vendor", 32, align_left),
            ("Status", 18, align_center),
            ("Ageing (Days)", 14, align_center),
            ("Reference Date", 16, align_center),
        ]
    else:
        block_columns: list[tuple[str, int, Alignment]] = [
            ("Sl No.", 8, align_center),
            ("Stage", 16, align_center),
            ("Reference No.", 22, align_center),
            ("Title / Description", 38, align_text_wrap),
            ("Vendor", 26, align_left),
            ("Status", 16, align_center),
            ("Ageing (Days)", 14, align_center),
            ("Reference Date", 16, align_center),
        ]

    num_detail_cols = len(block_columns)

    # ─────────────────────────────────────────────────────────────────────────
    # Function to build detail sheets with DISTINCT VISUAL BLOCKS / CARDS
    # ─────────────────────────────────────────────────────────────────────────
    def build_block_detail_sheet(sheet_title: str, banner_label: str, hdr_color: str, sheet_items: list[PendingItemOut]) -> tuple[dict[tuple[str, str], int], dict[str, int], dict[tuple[str, str], int]]:
        ws = workbook.create_sheet(title=sheet_title)
        ws.views.sheetView[0].showGridLines = True

        # Row 1: Return Button(s) & Title
        ws.row_dimensions[1].height = 34
        if is_invoice:
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
            btn_vend = ws.cell(row=1, column=1, value="⟵ Vendor Summary")
            style_range(ws, 1, 1, 2, 1, fill=fill_title, font=font_nav_back, alignment=align_center)
            set_link(btn_vend, "Vendor Summary", "A1", font=font_nav_back)

            ws.cell(row=1, column=3, value="⟵ Vessel Matrix")
            style_range(ws, 3, 1, 3, 1, fill=PatternFill("solid", fgColor="1E293B"), font=font_nav_back, alignment=align_center)
            set_link(ws.cell(row=1, column=3), "Ageing Summary", "A1", font=font_nav_back)

            ws.merge_cells(start_row=1, start_column=4, end_row=1, end_column=num_detail_cols)
            ws.cell(row=1, column=4, value=banner_label)
            style_range(ws, 4, 1, num_detail_cols, 1, fill=PatternFill("solid", fgColor=hdr_color), font=font_title, alignment=align_center)
        else:
            ws.cell(row=1, column=1, value="⟵ Back to Summary")
            style_range(ws, 1, 1, 1, 1, fill=fill_title, font=font_nav_back, alignment=align_center)
            set_link(ws.cell(row=1, column=1), "Ageing Summary", "A1", font=font_nav_back)

            ws.merge_cells(start_row=1, start_column=2, end_row=1, end_column=num_detail_cols)
            ws.cell(row=1, column=2, value=banner_label)
            style_range(ws, 2, 1, num_detail_cols, 1, fill=PatternFill("solid", fgColor=hdr_color), font=font_title, alignment=align_center)

        # Row 2: Subtitle
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=num_detail_cols)
        ws.row_dimensions[2].height = 20
        if is_invoice:
            ws.cell(row=2, column=1, value=f"{len(sheet_items)} item(s) in this view   |   Organized by Vessel & In-charge Blocks   |   Click '⟵ Vendor Summary' or '⟵ Vessel Matrix' anytime")
        else:
            ws.cell(row=2, column=1, value=f"{len(sheet_items)} item(s) in this view   |   Organized by Vessel & In-charge Blocks   |   Click '⟵ Back to Summary' in A1 anytime")
        style_range(ws, 1, 2, num_detail_cols, 2, fill=fill_subtitle, font=font_subtitle, alignment=align_center)

        # Row 3: Gap
        ws.row_dimensions[3].height = 6

        # Set column widths
        for col_idx, (_name, width, _al) in enumerate(block_columns, start=1):
            col_letter = get_column_letter(col_idx)
            ws.column_dimensions[col_letter].width = width

        # Group sheet_items by (vessel_name, owner_role)
        grouped: dict[str, dict[str, list[PendingItemOut]]] = defaultdict(lambda: defaultdict(list))
        for itm in sheet_items:
            v = (itm.vessel_name or "UNASSIGNED").strip().upper()
            role = (itm.owner_role or "UNASSIGNED").strip().upper()
            grouped[v][role].append(itm)

        # Sort items inside each group by ageing desc
        for v in grouped:
            for role in grouped[v]:
                grouped[v][role].sort(key=lambda x: (-(x.ageing_days if x.ageing_days is not None else -1), x.reference_no or ""))

        # Track row jumps: (vessel, role) -> row, (vessel, "ALL") -> row, vendor -> row, (vendor, role) -> row
        row_map: dict[tuple[str, str], int] = {}
        vendor_row_map: dict[str, int] = {}
        vendor_role_row_map: dict[tuple[str, str], int] = {}
        curr_r = 4

        if not sheet_items:
            ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_detail_cols)
            ws.row_dimensions[curr_r].height = 24
            ws.cell(row=curr_r, column=1, value=f"— No pending items match {sheet_title} bracket under current filters —")
            style_range(ws, 1, curr_r, num_detail_cols, curr_r, fill=fill_white, font=font_subtitle, alignment=align_center, border=border_cell)
            curr_r += 1
            ws.freeze_panes = "A4"
            return row_map, vendor_row_map, vendor_role_row_map

        ordered_vessels = list(active_vessels)
        for v in sorted(grouped.keys()):
            if v not in ordered_vessels:
                ordered_vessels.append(v)

        # Build each vessel & in-charge block
        for v_name in ordered_vessels:
            if v_name not in grouped:
                continue

            info = owners_map.get(v_name) if owners_map else None
            tsi_name = (info.tsi_name if info and info.tsi_name else None) or "—"
            ta_name = (info.ta_name if info and info.ta_name else None) or "—"
            roles_order = [("TSI", tsi_name), ("TA", ta_name)]
            for r_extra in grouped[v_name]:
                if r_extra not in ("TSI", "TA"):
                    extra_owner = grouped[v_name][r_extra][0].owner_name if grouped[v_name][r_extra] else "—"
                    roles_order.append((r_extra, extra_owner or "—"))

            for role_key, owner_name in roles_order:
                b_items = grouped[v_name].get(role_key, [])
                if not b_items:
                    continue

                # 1. Block Header Banner (Prominently Highlighted!)
                ws.row_dimensions[curr_r].height = 28
                ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_detail_cols)
                role_key_display = ROLE_DISPLAY_NAMES.get(role_key, role_key)
                block_title = f"  ■  {v_name}   |   {role_key_display.upper()} IN-CHARGE: {owner_name}   |   {len(b_items)} Item(s) Pending"
                ws.cell(row=curr_r, column=1, value=block_title)

                # Rich vibrant distinctive highlights: Sapphire Blue for TSI, Royal Amethyst Purple for TA
                if role_key == "TSI":
                    hdr_color = "1E3A8A"
                elif role_key == "TA":
                    hdr_color = "581C87"
                else:
                    hdr_color = "334155"

                hdr_fill = PatternFill("solid", fgColor=hdr_color)
                style_range(ws, 1, curr_r, num_detail_cols, curr_r, fill=hdr_fill, font=font_block_hdr, alignment=align_left)

                # Record coordinate for hyperlinks
                row_map[(v_name, role_key)] = curr_r
                if (v_name, "ALL") not in row_map:
                    row_map[(v_name, "ALL")] = curr_r

                curr_r += 1

                # 2. Block Mini-Table Headers (Dark executive slate for strong contrast with block banner)
                ws.row_dimensions[curr_r].height = 22
                for col_idx, (col_name, _w, _al) in enumerate(block_columns, start=1):
                    c = ws.cell(row=curr_r, column=col_idx, value=col_name)
                    c.fill = PatternFill("solid", fgColor="1E293B")
                    c.font = font_block_subhdr
                    c.alignment = align_center
                    c.border = border_cell
                curr_r += 1

                # 3. Block Data Rows
                for b_idx, itm in enumerate(b_items, start=1):
                    ws.row_dimensions[curr_r].height = 20
                    row_fill = fill_white if b_idx % 2 != 0 else fill_zebra

                    age = itm.ageing_days
                    if age is None or age <= 30:
                        age_pill = PatternFill("solid", fgColor=PILL_0_30_BG)
                        age_font = Font(name="Calibri", size=9.5, bold=True, color=PILL_0_30_FG)
                    elif age <= 90:
                        age_pill = PatternFill("solid", fgColor=PILL_30_90_BG)
                        age_font = Font(name="Calibri", size=9.5, bold=True, color=PILL_30_90_FG)
                    else:
                        age_pill = PatternFill("solid", fgColor=PILL_90_PLUS_BG)
                        age_font = Font(name="Calibri", size=9.5, bold=True, color=PILL_90_PLUS_FG)

                    ref_date_val = itm.reference_date
                    if isinstance(ref_date_val, datetime):
                        ref_date_val = ref_date_val.date()

                    if is_invoice:
                        row_vals = [
                            (b_idx, align_center, font_detail_data_bold, row_fill, None),
                            (itm.stage or "—", align_center, font_detail_data, row_fill, None),
                            (itm.reference_no or "—", align_center, font_detail_data_bold, row_fill, None),
                            (itm.vendor or "—", align_left, font_detail_data, row_fill, None),
                            (itm.status or "—", align_center, font_detail_data, row_fill, None),
                            (f"{itm.ageing_days}d" if itm.ageing_days is not None else "—", align_center, age_font, age_pill, None),
                            (ref_date_val if isinstance(ref_date_val, (date, datetime)) else "—", align_center, font_detail_data, row_fill, "DD-MMM-YYYY" if isinstance(ref_date_val, (date, datetime)) else None),
                        ]
                    else:
                        row_vals = [
                            (b_idx, align_center, font_detail_data_bold, row_fill, None),
                            (itm.stage or "—", align_center, font_detail_data, row_fill, None),
                            (itm.reference_no or "—", align_center, font_detail_data_bold, row_fill, None),
                            (itm.title or "—", align_text_wrap, font_detail_data, row_fill, None),
                            (itm.vendor or "—", align_left, font_detail_data, row_fill, None),
                            (itm.status or "—", align_center, font_detail_data, row_fill, None),
                            (f"{itm.ageing_days}d" if itm.ageing_days is not None else "—", align_center, age_font, age_pill, None),
                            (ref_date_val if isinstance(ref_date_val, (date, datetime)) else "—", align_center, font_detail_data, row_fill, "DD-MMM-YYYY" if isinstance(ref_date_val, (date, datetime)) else None),
                        ]

                    for col_idx, (val, al, fnt, fll, num_fmt) in enumerate(row_vals, start=1):
                        c = ws.cell(row=curr_r, column=col_idx, value=val)
                        c.alignment = al
                        c.font = fnt
                        c.fill = fll
                        c.border = border_cell
                        if num_fmt:
                            c.number_format = num_fmt

                    # Track row location for vendor jump links
                    v_raw = (itm.vendor or "").strip()
                    v_norm = v_raw.upper() if v_raw else "UNASSIGNED / NO VENDOR"
                    if v_norm not in vendor_row_map:
                        vendor_row_map[v_norm] = curr_r
                    if (v_norm, role_key) not in vendor_role_row_map:
                        vendor_role_row_map[(v_norm, role_key)] = curr_r

                    curr_r += 1

                # 4. Block Subtotal Row
                ws.row_dimensions[curr_r].height = 20
                ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_detail_cols - 2)
                ws.cell(row=curr_r, column=1, value=f"   Subtotal {v_name} ({role_key_display} - {owner_name})")
                style_range(ws, 1, curr_r, num_detail_cols - 2, curr_r, fill=PatternFill("solid", fgColor="F1F5F9"), font=font_block_tot, alignment=align_left, border=border_block_tot)

                ws.merge_cells(start_row=curr_r, start_column=num_detail_cols - 1, end_row=curr_r, end_column=num_detail_cols)
                ws.cell(row=curr_r, column=num_detail_cols - 1, value=f"{len(b_items)} item(s)")
                style_range(ws, num_detail_cols - 1, curr_r, num_detail_cols, curr_r, fill=PatternFill("solid", fgColor="F1F5F9"), font=font_block_tot, alignment=align_center, border=border_block_tot)
                curr_r += 1

                # 5. Spacer between blocks (creates the visual card / block feel!)
                ws.row_dimensions[curr_r].height = 12
                curr_r += 1

        # Sheet Grand Total Row
        ws.row_dimensions[curr_r].height = 24
        ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_detail_cols - 2)
        ws.cell(row=curr_r, column=1, value=f"   TOTAL {sheet_title.upper()} ITEMS")
        style_range(ws, 1, curr_r, num_detail_cols - 2, curr_r, fill=fill_grand, font=font_tier1, alignment=align_left, border=border_grand)

        ws.merge_cells(start_row=curr_r, start_column=num_detail_cols - 1, end_row=curr_r, end_column=num_detail_cols)
        ws.cell(row=curr_r, column=num_detail_cols - 1, value=f"{len(sheet_items)} item(s)")
        style_range(ws, num_detail_cols - 1, curr_r, num_detail_cols, curr_r, fill=fill_grand, font=font_tier1, alignment=align_center, border=border_grand)

        # Freeze panes at row 4 so Rows 1-3 stay pinned at top
        ws.freeze_panes = "A4"

        return row_map, vendor_row_map, vendor_role_row_map

    # ─────────────────────────────────────────────────────────────────────────
    # Function to build VENDOR-GROUPED detail sheets with dedicated vendor cards
    # ─────────────────────────────────────────────────────────────────────────
    vendor_display_names: dict[str, str] = {}
    for item in items:
        v_raw = (item.vendor or "").strip()
        if not v_raw:
            v_norm = "UNASSIGNED / NO VENDOR"
            v_disp = "Unassigned / No Vendor"
        else:
            v_norm = v_raw.upper()
            v_disp = v_raw
        if v_norm not in vendor_display_names:
            vendor_display_names[v_norm] = v_disp

    vendor_detail_columns: list[tuple[str, int, Alignment]] = [
        ("Sl No.", 8, align_center),
        ("Invoice No.", 24, align_center),
        ("Vessel Name", 26, align_left),
        ("In-Charge", 22, align_center),
        ("Status", 18, align_center),
        ("Ageing (Days)", 14, align_center),
        ("Reference Date", 16, align_center),
    ]
    num_vendor_detail_cols = len(vendor_detail_columns)

    def build_vendor_block_detail_sheet(
        sheet_title: str,
        banner_label: str,
        hdr_color: str,
        sheet_items: list[PendingItemOut],
    ) -> dict[str, int]:
        ws = workbook.create_sheet(title=sheet_title)
        ws.views.sheetView[0].showGridLines = True

        # Row 1: Return Buttons & Banner Header
        ws.row_dimensions[1].height = 34
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
        btn_vend = ws.cell(row=1, column=1, value="⟵ Vendor Summary")
        style_range(ws, 1, 1, 2, 1, fill=fill_title, font=font_nav_back, alignment=align_center)
        set_link(btn_vend, "Vendor Summary", "A1", font=font_nav_back)

        ws.cell(row=1, column=3, value="⟵ Vessel Matrix")
        style_range(ws, 3, 1, 3, 1, fill=PatternFill("solid", fgColor="1E293B"), font=font_nav_back, alignment=align_center)
        set_link(ws.cell(row=1, column=3), "Ageing Summary", "A1", font=font_nav_back)

        ws.merge_cells(start_row=1, start_column=4, end_row=1, end_column=num_vendor_detail_cols)
        ws.cell(row=1, column=4, value=banner_label)
        style_range(ws, 4, 1, num_vendor_detail_cols, 1, fill=PatternFill("solid", fgColor=hdr_color), font=font_title, alignment=align_center)

        # Row 2: Subtitle
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=num_vendor_detail_cols)
        ws.row_dimensions[2].height = 20
        ws.cell(row=2, column=1, value=f"{len(sheet_items)} invoice(s) in this view   |   Grouped into Dedicated Vendor Cards   |   Click '⟵ Vendor Summary' in A1 anytime")
        style_range(ws, 1, 2, num_vendor_detail_cols, 2, fill=fill_subtitle, font=font_subtitle, alignment=align_center)

        # Row 3: Gap
        ws.row_dimensions[3].height = 6

        # Set column widths
        for col_idx, (_name, width, _al) in enumerate(vendor_detail_columns, start=1):
            col_letter = get_column_letter(col_idx)
            ws.column_dimensions[col_letter].width = width

        # Group sheet_items by Vendor
        grouped_by_vendor: dict[str, list[PendingItemOut]] = defaultdict(list)
        for itm in sheet_items:
            v_raw = (itm.vendor or "").strip()
            v_norm = v_raw.upper() if v_raw else "UNASSIGNED / NO VENDOR"
            grouped_by_vendor[v_norm].append(itm)

        # Sort items inside each vendor group by ageing desc
        for v_norm in grouped_by_vendor:
            grouped_by_vendor[v_norm].sort(
                key=lambda x: (-(x.ageing_days if x.ageing_days is not None else -1), x.reference_no or "")
            )

        # Track row jumps: vendor -> row
        vendor_block_map: dict[str, int] = {}
        curr_r = 4

        if not sheet_items:
            ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_vendor_detail_cols)
            ws.row_dimensions[curr_r].height = 24
            ws.cell(row=curr_r, column=1, value=f"— No pending invoices match {sheet_title} bracket under current filters —")
            style_range(ws, 1, curr_r, num_vendor_detail_cols, curr_r, fill=fill_white, font=font_subtitle, alignment=align_center, border=border_cell)
            curr_r += 1
            ws.freeze_panes = "A4"
            return vendor_block_map

        ordered_vendor_keys = sorted(
            grouped_by_vendor.keys(),
            key=lambda k: (-len(grouped_by_vendor[k]), k)
        )

        for v_norm in ordered_vendor_keys:
            v_items = grouped_by_vendor[v_norm]
            v_disp = vendor_display_names.get(v_norm, v_norm)

            vessels_for_vendor = sorted({itm.vessel_name.strip().upper() for itm in v_items if itm.vessel_name and itm.vessel_name.strip()})
            vessels_txt = ", ".join(vessels_for_vendor) if vessels_for_vendor else "Unassigned"

            # 1. Vendor Block Header Banner
            ws.row_dimensions[curr_r].height = 28
            ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_vendor_detail_cols)
            block_title = f"  ■  {v_disp}   |   {len(v_items)} Invoice(s) Pending   |   Vessels: {vessels_txt}"
            ws.cell(row=curr_r, column=1, value=block_title)
            v_hdr_fill = PatternFill("solid", fgColor="1E293B")
            style_range(ws, 1, curr_r, num_vendor_detail_cols, curr_r, fill=v_hdr_fill, font=font_block_hdr, alignment=align_left)

            vendor_block_map[v_norm] = curr_r
            curr_r += 1

            # 2. Mini-table column headers
            ws.row_dimensions[curr_r].height = 22
            for col_idx, (col_name, _w, _al) in enumerate(vendor_detail_columns, start=1):
                c = ws.cell(row=curr_r, column=col_idx, value=col_name)
                c.fill = PatternFill("solid", fgColor="334155")
                c.font = font_block_subhdr
                c.alignment = align_center
                c.border = border_cell
            curr_r += 1

            # 3. Data rows
            for b_idx, itm in enumerate(v_items, start=1):
                ws.row_dimensions[curr_r].height = 20
                row_fill = fill_white if b_idx % 2 != 0 else fill_zebra

                age = itm.ageing_days
                if age is None or age <= 30:
                    age_pill = PatternFill("solid", fgColor=PILL_0_30_BG)
                    age_font = Font(name="Calibri", size=9.5, bold=True, color=PILL_0_30_FG)
                elif age <= 90:
                    age_pill = PatternFill("solid", fgColor=PILL_30_90_BG)
                    age_font = Font(name="Calibri", size=9.5, bold=True, color=PILL_30_90_FG)
                else:
                    age_pill = PatternFill("solid", fgColor=PILL_90_PLUS_BG)
                    age_font = Font(name="Calibri", size=9.5, bold=True, color=PILL_90_PLUS_FG)

                ref_date_val = itm.reference_date
                if isinstance(ref_date_val, datetime):
                    ref_date_val = ref_date_val.date()

                incharge_str = f"{itm.owner_name} ({itm.owner_role})" if itm.owner_name else (itm.owner_role or "—")

                row_vals = [
                    (b_idx, align_center, font_detail_data_bold, row_fill, None),
                    (itm.reference_no or "—", align_center, font_detail_data_bold, row_fill, None),
                    (itm.vessel_name or "—", align_left, font_detail_data_bold, row_fill, None),
                    (incharge_str, align_center, font_detail_data, row_fill, None),
                    (itm.status or "—", align_center, font_detail_data, row_fill, None),
                    (f"{itm.ageing_days}d" if itm.ageing_days is not None else "—", align_center, age_font, age_pill, None),
                    (ref_date_val if isinstance(ref_date_val, (date, datetime)) else "—", align_center, font_detail_data, row_fill, "DD-MMM-YYYY" if isinstance(ref_date_val, (date, datetime)) else None),
                ]

                for col_idx, (val, al, fnt, fll, num_fmt) in enumerate(row_vals, start=1):
                    c = ws.cell(row=curr_r, column=col_idx, value=val)
                    c.alignment = al
                    c.font = fnt
                    c.fill = fll
                    c.border = border_cell
                    if num_fmt:
                        c.number_format = num_fmt

                curr_r += 1

            # 4. Block Subtotal Row
            ws.row_dimensions[curr_r].height = 20
            ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_vendor_detail_cols - 2)
            ws.cell(row=curr_r, column=1, value=f"   Subtotal {v_disp}")
            style_range(ws, 1, curr_r, num_vendor_detail_cols - 2, curr_r, fill=PatternFill("solid", fgColor="F1F5F9"), font=font_block_tot, alignment=align_left, border=border_block_tot)

            ws.merge_cells(start_row=curr_r, start_column=num_vendor_detail_cols - 1, end_row=curr_r, end_column=num_vendor_detail_cols)
            ws.cell(row=curr_r, column=num_vendor_detail_cols - 1, value=f"{len(v_items)} invoice(s)")
            style_range(ws, num_vendor_detail_cols - 1, curr_r, num_vendor_detail_cols, curr_r, fill=PatternFill("solid", fgColor="F1F5F9"), font=font_block_tot, alignment=align_center, border=border_block_tot)
            curr_r += 1

            # 5. Spacer between vendor cards
            ws.row_dimensions[curr_r].height = 12
            curr_r += 1

        # Sheet Grand Total Row
        ws.row_dimensions[curr_r].height = 24
        ws.merge_cells(start_row=curr_r, start_column=1, end_row=curr_r, end_column=num_vendor_detail_cols - 2)
        ws.cell(row=curr_r, column=1, value=f"   TOTAL {sheet_title.upper()} INVOICES")
        style_range(ws, 1, curr_r, num_vendor_detail_cols - 2, curr_r, fill=fill_grand, font=font_tier1, alignment=align_left, border=border_grand)

        ws.merge_cells(start_row=curr_r, start_column=num_vendor_detail_cols - 1, end_row=curr_r, end_column=num_vendor_detail_cols)
        ws.cell(row=curr_r, column=num_vendor_detail_cols - 1, value=f"{len(sheet_items)} invoice(s)")
        style_range(ws, num_vendor_detail_cols - 1, curr_r, num_vendor_detail_cols, curr_r, fill=fill_grand, font=font_tier1, alignment=align_center, border=border_grand)

        ws.freeze_panes = "A4"
        return vendor_block_map

    # Build detail sheets
    d_role = clean_roles[0] if clean_roles else None
    all_hdr_color = "1E3A8A" if d_role == "TSI" else ("581C87" if d_role == "TA" else COLOR_TOTAL_HDR)

    if is_invoice:
        map_v_90_plus = build_vendor_block_detail_sheet(
            "Vendor - Above 90",
            f"VENDOR INVOICES — 90+ DAYS PENDING (CRITICAL)",
            COLOR_90_PLUS_HDR,
            items_90_plus,
        )
        map_v_30_90 = build_vendor_block_detail_sheet(
            "Vendor - 30 to 90",
            f"VENDOR INVOICES — 30 TO 90 DAYS PENDING (ATTENTION)",
            COLOR_30_90_HDR,
            items_30_90,
        )
        map_v_0_30 = build_vendor_block_detail_sheet(
            "Vendor - Below 30",
            f"VENDOR INVOICES — BELOW 30 DAYS PENDING (NORMAL)",
            COLOR_0_30_HDR,
            items_0_30,
        )
        map_v_all = build_vendor_block_detail_sheet(
            "Vendor - All Details",
            f"VENDOR INVOICES — ALL PENDING INVOICES LIST",
            all_hdr_color,
            items,
        )
    else:
        map_v_90_plus = {}
        map_v_30_90 = {}
        map_v_0_30 = {}
        map_v_all = {}

    map_90_plus, vmap_90_plus, vrole_map_90 = build_block_detail_sheet("Above 90 Days", f"{role_banner_prefix} — 90+ DAYS (CRITICAL)", COLOR_90_PLUS_HDR, items_90_plus)
    map_30_90, vmap_30_90, vrole_map_30_90 = build_block_detail_sheet("30 - 90 Days", f"{role_banner_prefix} — 30 TO 90 DAYS (ATTENTION)", COLOR_30_90_HDR, items_30_90)
    map_0_30, vmap_0_30, vrole_map_0_30 = build_block_detail_sheet("Below 30 Days", f"{role_banner_prefix} — BELOW 30 DAYS (NORMAL)", "6D28D9" if d_role == "TA" else COLOR_0_30_HDR, items_0_30)
    map_all, vmap_all, vrole_map_all = build_block_detail_sheet("All Details", f"{role_banner_prefix} — ALL DETAILED ITEMS", all_hdr_color, items)

    # ─────────────────────────────────────────────────────────────────────────
    # Sheet 1 or Sheet 2: The Main Vessel Matrix Summary Table
    # ─────────────────────────────────────────────────────────────────────────
    if is_invoice:
        ws_main = workbook.create_sheet(title="Ageing Summary", index=1)
    else:
        ws_main = workbook.active
        ws_main.title = "Ageing Summary"
    ws_main.views.sheetView[0].showGridLines = True

    single_role = clean_roles[0] if len(clean_roles) == 1 and clean_roles[0] in ("TSI", "TA") else None
    single_role_display = ROLE_DISPLAY_NAMES.get(single_role, single_role)
    TOTAL_COLS = 6 if single_role else 15

    # 1. Main Title Banner
    stage_upper = " / ".join(stage_filter).upper() if stage_filter else ""
    if stage_upper and single_role:
        summary_main_title = f"{stage_upper} ({single_role_display.upper()} PENDING) — VESSEL AGEING MATRIX"
    elif stage_upper:
        summary_main_title = f"{stage_upper} (ALL PENDING) — VESSEL AGEING MATRIX"
    elif single_role:
        summary_main_title = f"{single_role_display.upper()} PENDING ITEMS — VESSEL AGEING MATRIX"
    else:
        summary_main_title = f"{ROLE_DISPLAY_NAMES['TSI'].upper()} / {ROLE_DISPLAY_NAMES['TA'].upper()} PENDING ITEMS — VESSEL AGEING MATRIX"

    title_bg = "1E3A8A" if single_role == "TSI" else ("581C87" if single_role == "TA" else NAVY_TOP)
    fill_summary_title = PatternFill("solid", fgColor=title_bg)

    ws_main.row_dimensions[1].height = 36
    if is_invoice:
        ws_main.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
        btn_vsum = ws_main.cell(row=1, column=1, value="⟵ Vendor Summary")
        style_range(ws_main, 1, 1, 2, 1, fill=PatternFill("solid", fgColor="1E293B"), font=font_nav_back, alignment=align_center)
        set_link(btn_vsum, "Vendor Summary", "A1", font=font_nav_back)

        ws_main.merge_cells(start_row=1, start_column=3, end_row=1, end_column=TOTAL_COLS)
        ws_main.cell(row=1, column=3, value=summary_main_title)
        style_range(ws_main, 3, 1, TOTAL_COLS, 1, fill=fill_summary_title, font=font_title, alignment=align_center)
    else:
        ws_main.merge_cells(start_row=1, start_column=1, end_row=1, end_column=TOTAL_COLS)
        ws_main.cell(row=1, column=1, value=summary_main_title)
        style_range(ws_main, 1, 1, TOTAL_COLS, 1, fill=fill_summary_title, font=font_title, alignment=align_center)

    # 2. Subtitle Banner
    ws_main.merge_cells(start_row=2, start_column=1, end_row=2, end_column=TOTAL_COLS)
    ws_main.row_dimensions[2].height = 20
    ws_main.cell(row=2, column=1, value=f"{subtitle_text}   |   Tip: Click any number to jump directly to that vessel & in-charge block")
    style_range(ws_main, 1, 2, TOTAL_COLS, 2, fill=fill_subtitle, font=font_subtitle, alignment=align_center)

    ws_main.row_dimensions[3].height = 8

    # 3. KPI Summary Cards (Minimalist & Clean)
    ws_main.row_dimensions[4].height = 16
    ws_main.row_dimensions[5].height = 24

    if single_role == "TSI":
        kpi_defs = [
            (f"TOTAL {ROLE_DISPLAY_NAMES['TSI'].upper()} PENDING", len(items), "FFFFFF", "1E3A8A", 1, 2, "All Details"),
            ("90+ DAYS (CRITICAL)", len(items_90_plus), "FFFFFF", COLOR_90_PLUS_HDR, 3, 3, "Above 90 Days"),
            ("30 TO 90 DAYS (ATTENTION)", len(items_30_90), "FFFFFF", COLOR_30_90_HDR, 4, 4, "30 - 90 Days"),
            ("BELOW 30 DAYS (NORMAL)", len(items_0_30), "FFFFFF", COLOR_0_30_HDR, 5, 6, "Below 30 Days"),
        ]
    elif single_role == "TA":
        kpi_defs = [
            (f"TOTAL {ROLE_DISPLAY_NAMES['TA'].upper()} PENDING", len(items), "FFFFFF", "581C87", 1, 2, "All Details"),
            ("90+ DAYS (CRITICAL)", len(items_90_plus), "FFFFFF", COLOR_90_PLUS_HDR, 3, 3, "Above 90 Days"),
            ("30 TO 90 DAYS (ATTENTION)", len(items_30_90), "FFFFFF", COLOR_30_90_HDR, 4, 4, "30 - 90 Days"),
            ("BELOW 30 DAYS (NORMAL)", len(items_0_30), "FFFFFF", "6D28D9", 5, 6, "Below 30 Days"),
        ]
    else:
        kpi_defs = [
            ("TOTAL FLEET PENDING", len(items), "FFFFFF", COLOR_TOTAL_HDR, 2, 4, "All Details"),
            ("90+ DAYS (CRITICAL)", len(items_90_plus), "FFFFFF", COLOR_90_PLUS_HDR, 5, 7, "Above 90 Days"),
            ("30 TO 90 DAYS (ATTENTION)", len(items_30_90), "FFFFFF", COLOR_30_90_HDR, 8, 10, "30 - 90 Days"),
            ("BELOW 30 DAYS (NORMAL)", len(items_0_30), "FFFFFF", COLOR_0_30_HDR, 11, 13, "Below 30 Days"),
        ]

    for label, count_val, bg_hex, fg_hex, c_start, c_end, target_sheet in kpi_defs:
        if c_end > c_start:
            ws_main.merge_cells(start_row=4, start_column=c_start, end_row=4, end_column=c_end)
        ws_main.cell(row=4, column=c_start, value=label)
        style_range(ws_main, c_start, 4, c_end, 4, fill=PatternFill("solid", fgColor=bg_hex), font=Font(name="Calibri", size=8.5, bold=True, color="FF64748B"), alignment=align_center, border=border_card)

        if c_end > c_start:
            ws_main.merge_cells(start_row=5, start_column=c_start, end_row=5, end_column=c_end)
        c_val = ws_main.cell(row=5, column=c_start, value=count_val)
        f_kpi = Font(name="Calibri", size=14, bold=True, color=f"FF{fg_hex}")
        style_range(ws_main, c_start, 5, c_end, 5, fill=PatternFill("solid", fgColor=bg_hex), font=f_kpi, alignment=align_center, border=border_card)
        set_link(c_val, target_sheet, "A1", font=f_kpi)

    ws_main.row_dimensions[6].height = 12

    # 4. Table Header Tier 1 (Category Banners) — Pure bold white text, NO hyperlinks
    ws_main.row_dimensions[7].height = 28

    if single_role == "TSI":
        tier1_groups = [
            ("VESSEL & IN-CHARGE", 1, 2, "1E293B"),
            ("90+ DAYS (CRITICAL)", 3, 3, "BE123C"),
            ("30 TO 90 DAYS (ATTENTION)", 4, 4, "B45309"),
            ("BELOW 30 DAYS (NORMAL)", 5, 5, "1E40AF"),
            ("TOTAL PENDING", 6, 6, "1E3A8A"),
        ]
    elif single_role == "TA":
        tier1_groups = [
            ("VESSEL & IN-CHARGE", 1, 2, "1E293B"),
            ("90+ DAYS (CRITICAL)", 3, 3, "BE123C"),
            ("30 TO 90 DAYS (ATTENTION)", 4, 4, "B45309"),
            ("BELOW 30 DAYS (NORMAL)", 5, 5, "6D28D9"),
            ("TOTAL PENDING", 6, 6, "581C87"),
        ]
    else:
        tier1_groups = [
            ("VESSEL & IN-CHARGE", 1, 3, "1E293B"),
            ("90+ DAYS (CRITICAL)", 4, 6, "BE123C"),
            ("30 TO 90 DAYS (ATTENTION)", 7, 9, "B45309"),
            ("BELOW 30 DAYS (NORMAL)", 10, 12, "1E40AF"),
            ("TOTAL PENDING", 13, 15, "0F2942"),
        ]

    for title_text, c_start, c_end, color_hex in tier1_groups:
        if c_end > c_start:
            ws_main.merge_cells(start_row=7, start_column=c_start, end_row=7, end_column=c_end)
        ws_main.cell(row=7, column=c_start, value=title_text)
        style_range(
            ws_main,
            c_start,
            7,
            c_end,
            7,
            fill=PatternFill("solid", fgColor=color_hex),
            font=Font(name="Calibri", size=10.5, bold=True, color="FFFFFFFF"),
            alignment=align_center,
            border=border_cell,
        )

    # 5. Table Header Tier 2 (Column Headers) — High-contrast bold white text, NO hyperlinks
    ws_main.row_dimensions[8].height = 24

    # Column widths widened below wherever "TSI"/"TA" became the much longer "Vessel
    # Manager"/"Purchaser" labels, so the new text doesn't overflow/truncate in Excel - the old
    # widths (e.g. 10-18) were sized for the short 2-3 letter codes.
    if single_role == "TSI":
        tier2_cols = [
            ("Vessel Name", 24, align_left, "1E293B", 9.5),
            (f"{ROLE_DISPLAY_NAMES['TSI']} In-charge", 26, align_center, "1E3A8A", 9.5),
            ("90+", 16, align_center, "E11D48", 9.5),
            ("30-90", 16, align_center, "D97706", 9.5),
            ("<30", 16, align_center, "2563EB", 9.5),
            (f"{ROLE_DISPLAY_NAMES['TSI']} Total", 22, align_center, "1E3A8A", 9.5),
        ]
    elif single_role == "TA":
        tier2_cols = [
            ("Vessel Name", 24, align_left, "1E293B", 9.5),
            (f"{ROLE_DISPLAY_NAMES['TA']} In-charge", 21, align_center, "581C87", 9.5),
            ("90+", 16, align_center, "E11D48", 9.5),
            ("30-90", 16, align_center, "D97706", 9.5),
            ("<30", 16, align_center, "7C3AED", 9.5),
            (f"{ROLE_DISPLAY_NAMES['TA']} Total", 17, align_center, "581C87", 9.5),
        ]
    else:
        tier2_cols = [
            ("Vessel Name", 22, align_left, "1E293B", 9.5),
            (f"{ROLE_DISPLAY_NAMES['TSI']} In-charge", 26, align_center, "1E3A8A", 9.5),
            (f"{ROLE_DISPLAY_NAMES['TA']} In-charge", 21, align_center, "581C87", 9.5),
            # 90+ Days
            (ROLE_DISPLAY_NAMES["TSI"], 16, align_center, "E11D48", 9.5),
            (ROLE_DISPLAY_NAMES["TA"], 12, align_center, "C026D3", 9.5),
            ("Total", 11, align_center, "BE123C", 9.5),
            # 30 to 90 Days
            (ROLE_DISPLAY_NAMES["TSI"], 16, align_center, "D97706", 9.5),
            (ROLE_DISPLAY_NAMES["TA"], 12, align_center, "8B5CF6", 9.5),
            ("Total", 11, align_center, "B45309", 9.5),
            # Below 30 Days
            (ROLE_DISPLAY_NAMES["TSI"], 16, align_center, "2563EB", 9.5),
            (ROLE_DISPLAY_NAMES["TA"], 12, align_center, "7C3AED", 9.5),
            ("Total", 11, align_center, "1D4ED8", 9.5),
            # Total Pending
            (f"{ROLE_DISPLAY_NAMES['TSI']} Total", 22, align_center, "1E3A8A", 9.5),
            (f"{ROLE_DISPLAY_NAMES['TA']} Total", 17, align_center, "581C87", 9.5),
            ("Fleet Total", 13, align_center, "0F172A", 10.0),
        ]

    for col_idx, (col_name, width, al, bg_hex, f_size) in enumerate(tier2_cols, start=1):
        cell = ws_main.cell(row=8, column=col_idx, value=col_name)
        cell.fill = PatternFill("solid", fgColor=bg_hex)
        cell.font = Font(name="Calibri", size=f_size, bold=True, color="FFFFFFFF")
        cell.alignment = align_center
        cell.border = border_cell
        col_letter = get_column_letter(col_idx)
        ws_main.column_dimensions[col_letter].width = width

    # Organize counts per vessel for summary table
    vessel_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for item in items:
        v = (item.vessel_name or "").strip().upper()
        b = bucket_key(item.ageing_days)
        role = (item.owner_role or "").strip().upper()
        if role in ("TSI", "TA"):
            vessel_counts[v][f"{b}_{role.lower()}"] += 1
            vessel_counts[v][f"{b}_tot"] += 1
            vessel_counts[v][f"tot_{role.lower()}"] += 1
            vessel_counts[v]["tot_all"] += 1

    # 6. Data Rows (Vessels)
    curr_row = 9
    fleet_sums = defaultdict(int)

    for idx, v_name in enumerate(active_vessels, start=1):
        ws_main.row_dimensions[curr_row].height = 21
        row_fill = fill_white if idx % 2 != 0 else fill_zebra

        info = owners_map.get(v_name) if owners_map else None
        tsi_incharge = (info.tsi_name if info and info.tsi_name else None) or "—"
        ta_incharge = (info.ta_name if info and info.ta_name else None) or "—"
        vc = vessel_counts[v_name]

        c_0_30_tsi = vc["0_30_tsi"]
        c_0_30_ta = vc["0_30_ta"]
        c_0_30_tot = vc["0_30_tot"]

        c_30_90_tsi = vc["30_90_tsi"]
        c_30_90_ta = vc["30_90_ta"]
        c_30_90_tot = vc["30_90_tot"]

        c_90_tsi = vc["90_plus_tsi"]
        c_90_ta = vc["90_plus_ta"]
        c_90_tot = vc["90_plus_tot"]

        c_tot_tsi = vc["tot_tsi"]
        c_tot_ta = vc["tot_ta"]
        c_tot_all = vc["tot_all"]

        fleet_sums["0_30_tsi"] += c_0_30_tsi
        fleet_sums["0_30_ta"] += c_0_30_ta
        fleet_sums["0_30_tot"] += c_0_30_tot

        fleet_sums["30_90_tsi"] += c_30_90_tsi
        fleet_sums["30_90_ta"] += c_30_90_ta
        fleet_sums["30_90_tot"] += c_30_90_tot

        fleet_sums["90_plus_tsi"] += c_90_tsi
        fleet_sums["90_plus_ta"] += c_90_ta
        fleet_sums["90_plus_tot"] += c_90_tot

        fleet_sums["tot_tsi"] += c_tot_tsi
        fleet_sums["tot_ta"] += c_tot_ta
        fleet_sums["tot_all"] += c_tot_all

        # Determine exact row coordinates in detail sheets
        r_0_30_tsi = map_0_30.get((v_name, "TSI"))
        r_0_30_ta = map_0_30.get((v_name, "TA"))
        r_0_30_all = map_0_30.get((v_name, "ALL"))

        r_30_90_tsi = map_30_90.get((v_name, "TSI"))
        r_30_90_ta = map_30_90.get((v_name, "TA"))
        r_30_90_all = map_30_90.get((v_name, "ALL"))

        r_90_tsi = map_90_plus.get((v_name, "TSI"))
        r_90_ta = map_90_plus.get((v_name, "TA"))
        r_90_all = map_90_plus.get((v_name, "ALL"))

        r_all_tsi = map_all.get((v_name, "TSI"))
        r_all_ta = map_all.get((v_name, "TA"))
        r_all_all = map_all.get((v_name, "ALL"))

        target_row_for_vessel = r_all_tsi if single_role == "TSI" else (r_all_ta if single_role == "TA" else r_all_all)

        # Vessel name cell (links to that vessel's block in All Details) — Prominently bold
        v_cell = ws_main.cell(row=curr_row, column=1, value=v_name)
        v_cell.font = Font(name="Calibri", size=10, bold=True, color="FF0F172A")
        v_cell.alignment = align_left
        v_cell.fill = row_fill
        v_cell.border = border_cell
        if target_row_for_vessel:
            set_link(v_cell, "All Details", f"A{target_row_for_vessel}", font=Font(name="Calibri", size=10, bold=True, color="FF0F172A"))

        if single_role == "TSI":
            # TSI In-charge (Col 2)
            cell_tsi = ws_main.cell(row=curr_row, column=2, value=tsi_incharge)
            cell_tsi.font = Font(name="Calibri", size=9.5, bold=True, color="FF1E40AF")
            cell_tsi.alignment = align_center
            cell_tsi.fill = row_fill
            cell_tsi.border = border_cell

            count_mappings = [
                (3, c_90_tsi, COLOR_90_PLUS_NUM, "Above 90 Days", f"A{r_90_tsi}" if r_90_tsi else None),
                (4, c_30_90_tsi, COLOR_30_90_NUM, "30 - 90 Days", f"A{r_30_90_tsi}" if r_30_90_tsi else None),
                (5, c_0_30_tsi, COLOR_0_30_NUM, "Below 30 Days", f"A{r_0_30_tsi}" if r_0_30_tsi else None),
                (6, c_tot_tsi, COLOR_TOTAL_NUM, "All Details", f"A{r_all_tsi}" if r_all_tsi else None),
            ]
        elif single_role == "TA":
            # TA In-charge (Col 2)
            cell_ta = ws_main.cell(row=curr_row, column=2, value=ta_incharge)
            cell_ta.font = Font(name="Calibri", size=9.5, bold=True, color="FF6D28D9")
            cell_ta.alignment = align_center
            cell_ta.fill = row_fill
            cell_ta.border = border_cell

            count_mappings = [
                (3, c_90_ta, COLOR_90_PLUS_NUM, "Above 90 Days", f"A{r_90_ta}" if r_90_ta else None),
                (4, c_30_90_ta, COLOR_30_90_NUM, "30 - 90 Days", f"A{r_30_90_ta}" if r_30_90_ta else None),
                (5, c_0_30_ta, "6D28D9", "Below 30 Days", f"A{r_0_30_ta}" if r_0_30_ta else None),
                (6, c_tot_ta, "581C87", "All Details", f"A{r_all_ta}" if r_all_ta else None),
            ]
        else:
            # Full 15-column matrix
            # TSI In-charge (Col 2)
            cell_tsi = ws_main.cell(row=curr_row, column=2, value=tsi_incharge)
            cell_tsi.font = Font(name="Calibri", size=9.5, bold=True, color="FF1E40AF")
            cell_tsi.alignment = align_center
            cell_tsi.fill = row_fill
            cell_tsi.border = border_cell

            # TA In-charge (Col 3)
            cell_ta = ws_main.cell(row=curr_row, column=3, value=ta_incharge)
            cell_ta.font = Font(name="Calibri", size=9.5, bold=True, color="FF6D28D9")
            cell_ta.alignment = align_center
            cell_ta.fill = row_fill
            cell_ta.border = border_cell

            count_mappings = [
                (4, c_90_tsi, COLOR_90_PLUS_NUM, "Above 90 Days", f"A{r_90_tsi}" if r_90_tsi else None),
                (5, c_90_ta, COLOR_90_PLUS_NUM, "Above 90 Days", f"A{r_90_ta}" if r_90_ta else None),
                (6, c_90_tot, COLOR_90_PLUS_NUM, "Above 90 Days", f"A{r_90_all}" if r_90_all else None),

                (7, c_30_90_tsi, COLOR_30_90_NUM, "30 - 90 Days", f"A{r_30_90_tsi}" if r_30_90_tsi else None),
                (8, c_30_90_ta, COLOR_30_90_NUM, "30 - 90 Days", f"A{r_30_90_ta}" if r_30_90_ta else None),
                (9, c_30_90_tot, COLOR_30_90_NUM, "30 - 90 Days", f"A{r_30_90_all}" if r_30_90_all else None),

                (10, c_0_30_tsi, COLOR_0_30_NUM, "Below 30 Days", f"A{r_0_30_tsi}" if r_0_30_tsi else None),
                (11, c_0_30_ta, "6D28D9", "Below 30 Days", f"A{r_0_30_ta}" if r_0_30_ta else None),
                (12, c_0_30_tot, COLOR_0_30_NUM, "Below 30 Days", f"A{r_0_30_all}" if r_0_30_all else None),

                (13, c_tot_tsi, "1E3A8A", "All Details", f"A{r_all_tsi}" if r_all_tsi else None),
                (14, c_tot_ta, "581C87", "All Details", f"A{r_all_ta}" if r_all_ta else None),
                (15, c_tot_all, COLOR_TOTAL_NUM, "All Details", f"A{r_all_all}" if r_all_all else None),
            ]

        for col_idx, cnt, num_color, tgt_sheet, tgt_coord in count_mappings:
            cell = ws_main.cell(row=curr_row, column=col_idx)
            cell.alignment = align_center
            cell.fill = row_fill
            cell.border = border_cell

            if cnt == 0:
                cell.value = "—"
                cell.font = font_cell_muted
            else:
                cell.value = cnt
                # NO UNDERLINE! Clean, bold, elegant number!
                f_num = Font(name="Calibri", size=10, bold=True, color=f"FF{num_color}")
                cell.font = f_num

                if tgt_sheet and tgt_coord:
                    set_link(cell, tgt_sheet, tgt_coord, font=f_num)

        curr_row += 1

    # 7. Bottom Fleet Total Row — High-contrast bold white text, NO hyperlinks
    label_cols = 2 if single_role else 3
    ws_main.merge_cells(start_row=curr_row, start_column=1, end_row=curr_row, end_column=label_cols)
    ws_main.row_dimensions[curr_row].height = 26
    ws_main.cell(row=curr_row, column=1, value="   FLEET GRAND TOTAL")
    fleet_grand_bg = "1E3A8A" if single_role == "TSI" else ("581C87" if single_role == "TA" else COLOR_TOTAL_HDR)
    fill_fleet_grand = PatternFill("solid", fgColor=fleet_grand_bg)
    border_fleet_grand = Border(
        left=Side(style="thin", color=fleet_grand_bg),
        right=Side(style="thin", color=fleet_grand_bg),
        top=Side(style="medium", color=fleet_grand_bg),
        bottom=Side(style="double", color=fleet_grand_bg),
    )
    style_range(ws_main, 1, curr_row, label_cols, curr_row, fill=fill_fleet_grand, font=Font(name="Calibri", size=10, bold=True, color="FFFFFFFF"), alignment=align_left, border=border_fleet_grand)

    if single_role == "TSI":
        fleet_col_map = [
            (3, fleet_sums["90_plus_tsi"]),
            (4, fleet_sums["30_90_tsi"]),
            (5, fleet_sums["0_30_tsi"]),
            (6, fleet_sums["tot_tsi"]),
        ]
    elif single_role == "TA":
        fleet_col_map = [
            (3, fleet_sums["90_plus_ta"]),
            (4, fleet_sums["30_90_ta"]),
            (5, fleet_sums["0_30_ta"]),
            (6, fleet_sums["tot_ta"]),
        ]
    else:
        fleet_col_map = [
            (4, fleet_sums["90_plus_tsi"]),
            (5, fleet_sums["90_plus_ta"]),
            (6, fleet_sums["90_plus_tot"]),
            (7, fleet_sums["30_90_tsi"]),
            (8, fleet_sums["30_90_ta"]),
            (9, fleet_sums["30_90_tot"]),
            (10, fleet_sums["0_30_tsi"]),
            (11, fleet_sums["0_30_ta"]),
            (12, fleet_sums["0_30_tot"]),
            (13, fleet_sums["tot_tsi"]),
            (14, fleet_sums["tot_ta"]),
            (15, fleet_sums["tot_all"]),
        ]

    for col_idx, tot_val in fleet_col_map:
        cell = ws_main.cell(row=curr_row, column=col_idx, value=tot_val)
        cell.fill = fill_fleet_grand
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
        cell.alignment = align_center
        cell.border = border_fleet_grand

    # Freeze panes on summary sheet at row 9 so headers stay locked
    ws_main.freeze_panes = "A9"

    # ─────────────────────────────────────────────────────────────────────────
    # Sheet 1: The Vendor Matrix Summary Table (When is_invoice)
    # ─────────────────────────────────────────────────────────────────────────
    if is_invoice:
        TOTAL_VENDOR_COLS = 6 if single_role else 14

        # 1. Main Title Banner
        if stage_upper and single_role:
            summary_vendor_title = f"{stage_upper} ({single_role_display.upper()} PENDING) — VENDOR AGEING MATRIX"
        elif stage_upper:
            summary_vendor_title = f"{stage_upper} (ALL PENDING) — VENDOR AGEING MATRIX"
        elif single_role:
            summary_vendor_title = f"{single_role_display.upper()} PENDING ITEMS — VENDOR AGEING MATRIX"
        else:
            summary_vendor_title = "INVOICE PENDING ITEMS — VENDOR AGEING MATRIX"

        v_title_bg = "1E3A8A" if single_role == "TSI" else ("581C87" if single_role == "TA" else NAVY_TOP)
        fill_vendor_title = PatternFill("solid", fgColor=v_title_bg)

        # Row 1: Title and Link to Vessel Matrix
        nav_cols = 2 if single_role else 3
        title_end_col = TOTAL_VENDOR_COLS - nav_cols

        ws_vendor.merge_cells(start_row=1, start_column=1, end_row=1, end_column=title_end_col)
        ws_vendor.row_dimensions[1].height = 36
        ws_vendor.cell(row=1, column=1, value=summary_vendor_title)
        style_range(ws_vendor, 1, 1, title_end_col, 1, fill=fill_vendor_title, font=font_title, alignment=align_center)

        ws_vendor.merge_cells(start_row=1, start_column=title_end_col + 1, end_row=1, end_column=TOTAL_VENDOR_COLS)
        btn_vessel_matrix = ws_vendor.cell(row=1, column=title_end_col + 1, value="View Vessel Matrix ⟶")
        style_range(ws_vendor, title_end_col + 1, 1, TOTAL_VENDOR_COLS, 1, fill=PatternFill("solid", fgColor="1E293B"), font=font_nav_back, alignment=align_center)
        set_link(btn_vessel_matrix, "Ageing Summary", "A1", font=font_nav_back)

        # 2. Subtitle Banner
        ws_vendor.merge_cells(start_row=2, start_column=1, end_row=2, end_column=TOTAL_VENDOR_COLS)
        ws_vendor.row_dimensions[2].height = 20
        ws_vendor.cell(row=2, column=1, value=f"{subtitle_text}   |   Tip: Click any number to jump directly to that vendor's items in the detail sheet")
        style_range(ws_vendor, 1, 2, TOTAL_VENDOR_COLS, 2, fill=fill_subtitle, font=font_subtitle, alignment=align_center)

        ws_vendor.row_dimensions[3].height = 8

        # Group items by Vendor
        vendor_display_names: dict[str, str] = {}
        vendor_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for item in items:
            v_raw = (item.vendor or "").strip()
            if not v_raw:
                v_norm = "UNASSIGNED / NO VENDOR"
                v_disp = "Unassigned / No Vendor"
            else:
                v_norm = v_raw.upper()
                v_disp = v_raw

            if v_norm not in vendor_display_names:
                vendor_display_names[v_norm] = v_disp

            b = bucket_key(item.ageing_days)
            role = (item.owner_role or "").strip().upper()
            if role in ("TSI", "TA"):
                vendor_counts[v_norm][f"{b}_{role.lower()}"] += 1
                vendor_counts[v_norm][f"{b}_tot"] += 1
                vendor_counts[v_norm][f"tot_{role.lower()}"] += 1
                vendor_counts[v_norm]["tot_all"] += 1
            else:
                vendor_counts[v_norm][f"{b}_tot"] += 1
                vendor_counts[v_norm]["tot_all"] += 1

        vendors_sorted = sorted(
            vendor_counts.keys(),
            key=lambda v: (-vendor_counts[v]["tot_all"], -vendor_counts[v]["90_plus_tot"], -vendor_counts[v]["30_90_tot"], v)
        )

        # 3. KPI Summary Cards
        ws_vendor.row_dimensions[4].height = 16
        ws_vendor.row_dimensions[5].height = 24

        if single_role == "TSI":
            kpi_vendor_defs = [
                (f"TOTAL {ROLE_DISPLAY_NAMES['TSI'].upper()} INVOICES", len(items), "FFFFFF", "1E3A8A", 1, 2, "Vendor - All Details"),
                ("90+ DAYS (CRITICAL)", len(items_90_plus), "FFFFFF", COLOR_90_PLUS_HDR, 3, 3, "Vendor - Above 90"),
                ("30 TO 90 DAYS (ATTENTION)", len(items_30_90), "FFFFFF", COLOR_30_90_HDR, 4, 4, "Vendor - 30 to 90"),
                ("BELOW 30 DAYS (NORMAL)", len(items_0_30), "FFFFFF", COLOR_0_30_HDR, 5, 6, "Vendor - Below 30"),
            ]
        elif single_role == "TA":
            kpi_vendor_defs = [
                (f"TOTAL {ROLE_DISPLAY_NAMES['TA'].upper()} INVOICES", len(items), "FFFFFF", "581C87", 1, 2, "Vendor - All Details"),
                ("90+ DAYS (CRITICAL)", len(items_90_plus), "FFFFFF", COLOR_90_PLUS_HDR, 3, 3, "Vendor - Above 90"),
                ("30 TO 90 DAYS (ATTENTION)", len(items_30_90), "FFFFFF", COLOR_30_90_HDR, 4, 4, "Vendor - 30 to 90"),
                ("BELOW 30 DAYS (NORMAL)", len(items_0_30), "FFFFFF", "6D28D9", 5, 6, "Vendor - Below 30"),
            ]
        else:
            kpi_vendor_defs = [
                ("TOTAL VENDORS", len(vendors_sorted), "FFFFFF", "0F172A", 1, 2, None),
                ("TOTAL INVOICES PENDING", len(items), "FFFFFF", COLOR_TOTAL_HDR, 3, 5, "Vendor - All Details"),
                ("90+ DAYS (CRITICAL)", len(items_90_plus), "FFFFFF", COLOR_90_PLUS_HDR, 6, 8, "Vendor - Above 90"),
                ("30 TO 90 DAYS (ATTENTION)", len(items_30_90), "FFFFFF", COLOR_30_90_HDR, 9, 11, "Vendor - 30 to 90"),
                ("BELOW 30 DAYS (NORMAL)", len(items_0_30), "FFFFFF", COLOR_0_30_HDR, 12, 14, "Vendor - Below 30"),
            ]

        for label, count_val, bg_hex, fg_hex, c_start, c_end, target_sheet in kpi_vendor_defs:
            if c_end > c_start:
                ws_vendor.merge_cells(start_row=4, start_column=c_start, end_row=4, end_column=c_end)
            ws_vendor.cell(row=4, column=c_start, value=label)
            style_range(ws_vendor, c_start, 4, c_end, 4, fill=PatternFill("solid", fgColor=bg_hex), font=Font(name="Calibri", size=8.5, bold=True, color="FF64748B"), alignment=align_center, border=border_card)

            if c_end > c_start:
                ws_vendor.merge_cells(start_row=5, start_column=c_start, end_row=5, end_column=c_end)
            c_val = ws_vendor.cell(row=5, column=c_start, value=count_val)
            f_kpi = Font(name="Calibri", size=14, bold=True, color=f"FF{fg_hex}")
            style_range(ws_vendor, c_start, 5, c_end, 5, fill=PatternFill("solid", fgColor=bg_hex), font=f_kpi, alignment=align_center, border=border_card)
            if target_sheet:
                set_link(c_val, target_sheet, "A1", font=f_kpi)

        ws_vendor.row_dimensions[6].height = 12

        # 4. Table Header Tier 1 (Category Banners)
        ws_vendor.row_dimensions[7].height = 28
        if single_role == "TSI":
            v_tier1_groups = [
                ("VENDOR INFORMATION", 1, 2, "1E293B"),
                ("90+ DAYS (CRITICAL)", 3, 3, "BE123C"),
                ("30 TO 90 DAYS (ATTENTION)", 4, 4, "B45309"),
                ("BELOW 30 DAYS (NORMAL)", 5, 5, "1E40AF"),
                ("TOTAL PENDING", 6, 6, "1E3A8A"),
            ]
        elif single_role == "TA":
            v_tier1_groups = [
                ("VENDOR INFORMATION", 1, 2, "1E293B"),
                ("90+ DAYS (CRITICAL)", 3, 3, "BE123C"),
                ("30 TO 90 DAYS (ATTENTION)", 4, 4, "B45309"),
                ("BELOW 30 DAYS (NORMAL)", 5, 5, "6D28D9"),
                ("TOTAL PENDING", 6, 6, "581C87"),
            ]
        else:
            v_tier1_groups = [
                ("VENDOR INFORMATION", 1, 2, "1E293B"),
                ("90+ DAYS (CRITICAL)", 3, 5, "BE123C"),
                ("30 TO 90 DAYS (ATTENTION)", 6, 8, "B45309"),
                ("BELOW 30 DAYS (NORMAL)", 9, 11, "1E40AF"),
                ("TOTAL PENDING", 12, 14, "0F2942"),
            ]

        for title_text, c_start, c_end, color_hex in v_tier1_groups:
            if c_end > c_start:
                ws_vendor.merge_cells(start_row=7, start_column=c_start, end_row=7, end_column=c_end)
            ws_vendor.cell(row=7, column=c_start, value=title_text)
            style_range(
                ws_vendor,
                c_start,
                7,
                c_end,
                7,
                fill=PatternFill("solid", fgColor=color_hex),
                font=Font(name="Calibri", size=10.5, bold=True, color="FFFFFFFF"),
                alignment=align_center,
                border=border_cell,
            )

        # 5. Table Header Tier 2 (Column Headers)
        ws_vendor.row_dimensions[8].height = 24
        if single_role == "TSI":
            v_tier2_cols = [
                ("Sl No.", 8, align_center, "1E293B", 9.5),
                ("Vendor Name", 42, align_left, "1E293B", 9.5),
                ("90+", 16, align_center, "E11D48", 9.5),
                ("30-90", 16, align_center, "D97706", 9.5),
                ("<30", 16, align_center, "2563EB", 9.5),
                (f"{ROLE_DISPLAY_NAMES['TSI']} Total", 22, align_center, "1E3A8A", 9.5),
            ]
        elif single_role == "TA":
            v_tier2_cols = [
                ("Sl No.", 8, align_center, "1E293B", 9.5),
                ("Vendor Name", 42, align_left, "1E293B", 9.5),
                ("90+", 16, align_center, "E11D48", 9.5),
                ("30-90", 16, align_center, "D97706", 9.5),
                ("<30", 16, align_center, "7C3AED", 9.5),
                (f"{ROLE_DISPLAY_NAMES['TA']} Total", 17, align_center, "581C87", 9.5),
            ]
        else:
            v_tier2_cols = [
                ("Sl No.", 8, align_center, "1E293B", 9.5),
                ("Vendor Name", 40, align_left, "1E293B", 9.5),
                # 90+ Days
                (ROLE_DISPLAY_NAMES["TSI"], 16, align_center, "E11D48", 9.5),
                (ROLE_DISPLAY_NAMES["TA"], 12, align_center, "C026D3", 9.5),
                ("Total", 11, align_center, "BE123C", 9.5),
                # 30 to 90 Days
                (ROLE_DISPLAY_NAMES["TSI"], 16, align_center, "D97706", 9.5),
                (ROLE_DISPLAY_NAMES["TA"], 12, align_center, "8B5CF6", 9.5),
                ("Total", 11, align_center, "B45309", 9.5),
                # Below 30 Days
                (ROLE_DISPLAY_NAMES["TSI"], 16, align_center, "2563EB", 9.5),
                (ROLE_DISPLAY_NAMES["TA"], 12, align_center, "7C3AED", 9.5),
                ("Total", 11, align_center, "1D4ED8", 9.5),
                # Total Pending
                (f"{ROLE_DISPLAY_NAMES['TSI']} Total", 22, align_center, "1E3A8A", 9.5),
                (f"{ROLE_DISPLAY_NAMES['TA']} Total", 17, align_center, "581C87", 9.5),
                ("Grand Total", 13, align_center, "0F172A", 10.0),
            ]

        for col_idx, (col_name, width, al, bg_hex, f_size) in enumerate(v_tier2_cols, start=1):
            cell = ws_vendor.cell(row=8, column=col_idx, value=col_name)
            cell.fill = PatternFill("solid", fgColor=bg_hex)
            cell.font = Font(name="Calibri", size=f_size, bold=True, color="FFFFFFFF")
            cell.alignment = align_center
            cell.border = border_cell
            col_letter = get_column_letter(col_idx)
            ws_vendor.column_dimensions[col_letter].width = width

        # 6. Data Rows (Vendors)
        v_curr_row = 9
        v_fleet_sums = defaultdict(int)

        if not vendors_sorted:
            ws_vendor.merge_cells(start_row=v_curr_row, start_column=1, end_row=v_curr_row, end_column=TOTAL_VENDOR_COLS)
            ws_vendor.row_dimensions[v_curr_row].height = 24
            ws_vendor.cell(row=v_curr_row, column=1, value="— No pending invoices match current filters —")
            style_range(ws_vendor, 1, v_curr_row, TOTAL_VENDOR_COLS, v_curr_row, fill=fill_white, font=font_subtitle, alignment=align_center, border=border_cell)
            v_curr_row += 1
        else:
            for idx, v_norm in enumerate(vendors_sorted, start=1):
                ws_vendor.row_dimensions[v_curr_row].height = 21
                row_fill = fill_white if idx % 2 != 0 else fill_zebra

                v_disp = vendor_display_names.get(v_norm, v_norm)
                vc = vendor_counts[v_norm]

                c_0_30_tsi = vc["0_30_tsi"]
                c_0_30_ta = vc["0_30_ta"]
                c_0_30_tot = vc["0_30_tot"]

                c_30_90_tsi = vc["30_90_tsi"]
                c_30_90_ta = vc["30_90_ta"]
                c_30_90_tot = vc["30_90_tot"]

                c_90_tsi = vc["90_plus_tsi"]
                c_90_ta = vc["90_plus_ta"]
                c_90_tot = vc["90_plus_tot"]

                c_tot_tsi = vc["tot_tsi"]
                c_tot_ta = vc["tot_ta"]
                c_tot_all = vc["tot_all"]

                v_fleet_sums["0_30_tsi"] += c_0_30_tsi
                v_fleet_sums["0_30_ta"] += c_0_30_ta
                v_fleet_sums["0_30_tot"] += c_0_30_tot

                v_fleet_sums["30_90_tsi"] += c_30_90_tsi
                v_fleet_sums["30_90_ta"] += c_30_90_ta
                v_fleet_sums["30_90_tot"] += c_30_90_tot

                v_fleet_sums["90_plus_tsi"] += c_90_tsi
                v_fleet_sums["90_plus_ta"] += c_90_ta
                v_fleet_sums["90_plus_tot"] += c_90_tot

                v_fleet_sums["tot_tsi"] += c_tot_tsi
                v_fleet_sums["tot_ta"] += c_tot_ta
                v_fleet_sums["tot_all"] += c_tot_all

                # Row coordinates in dedicated vendor detail sheets
                r_v_90 = map_v_90_plus.get(v_norm)
                r_v_30_90 = map_v_30_90.get(v_norm)
                r_v_0_30 = map_v_0_30.get(v_norm)
                r_v_all = map_v_all.get(v_norm)

                # Col 1: Sl No.
                c_sl = ws_vendor.cell(row=v_curr_row, column=1, value=idx)
                c_sl.alignment = align_center
                c_sl.font = Font(name="Calibri", size=9.5, bold=True, color="FF64748B")
                c_sl.fill = row_fill
                c_sl.border = border_cell

                # Col 2: Vendor Name
                c_vname = ws_vendor.cell(row=v_curr_row, column=2, value=v_disp)
                f_vname = Font(name="Calibri", size=9.5, bold=True, color="FF0F172A")
                c_vname.font = f_vname
                c_vname.alignment = align_left
                c_vname.fill = row_fill
                c_vname.border = border_cell
                if r_v_all:
                    set_link(c_vname, "Vendor - All Details", f"A{r_v_all}", font=f_vname)

                if single_role == "TSI":
                    v_count_mappings = [
                        (3, c_90_tsi, COLOR_90_PLUS_NUM, "Vendor - Above 90", f"A{r_v_90}" if r_v_90 else None),
                        (4, c_30_90_tsi, COLOR_30_90_NUM, "Vendor - 30 to 90", f"A{r_v_30_90}" if r_v_30_90 else None),
                        (5, c_0_30_tsi, COLOR_0_30_NUM, "Vendor - Below 30", f"A{r_v_0_30}" if r_v_0_30 else None),
                        (6, c_tot_tsi, COLOR_TOTAL_NUM, "Vendor - All Details", f"A{r_v_all}" if r_v_all else None),
                    ]
                elif single_role == "TA":
                    v_count_mappings = [
                        (3, c_90_ta, COLOR_90_PLUS_NUM, "Vendor - Above 90", f"A{r_v_90}" if r_v_90 else None),
                        (4, c_30_90_ta, COLOR_30_90_NUM, "Vendor - 30 to 90", f"A{r_v_30_90}" if r_v_30_90 else None),
                        (5, c_0_30_ta, "6D28D9", "Vendor - Below 30", f"A{r_v_0_30}" if r_v_0_30 else None),
                        (6, c_tot_ta, "581C87", "Vendor - All Details", f"A{r_v_all}" if r_v_all else None),
                    ]
                else:
                    v_count_mappings = [
                        (3, c_90_tsi, COLOR_90_PLUS_NUM, "Vendor - Above 90", f"A{r_v_90}" if r_v_90 else None),
                        (4, c_90_ta, COLOR_90_PLUS_NUM, "Vendor - Above 90", f"A{r_v_90}" if r_v_90 else None),
                        (5, c_90_tot, COLOR_90_PLUS_NUM, "Vendor - Above 90", f"A{r_v_90}" if r_v_90 else None),

                        (6, c_30_90_tsi, COLOR_30_90_NUM, "Vendor - 30 to 90", f"A{r_v_30_90}" if r_v_30_90 else None),
                        (7, c_30_90_ta, COLOR_30_90_NUM, "Vendor - 30 to 90", f"A{r_v_30_90}" if r_v_30_90 else None),
                        (8, c_30_90_tot, COLOR_30_90_NUM, "Vendor - 30 to 90", f"A{r_v_30_90}" if r_v_30_90 else None),

                        (9, c_0_30_tsi, COLOR_0_30_NUM, "Vendor - Below 30", f"A{r_v_0_30}" if r_v_0_30 else None),
                        (10, c_0_30_ta, "6D28D9", "Vendor - Below 30", f"A{r_v_0_30}" if r_v_0_30 else None),
                        (11, c_0_30_tot, COLOR_0_30_NUM, "Vendor - Below 30", f"A{r_v_0_30}" if r_v_0_30 else None),

                        (12, c_tot_tsi, "1E3A8A", "Vendor - All Details", f"A{r_v_all}" if r_v_all else None),
                        (13, c_tot_ta, "581C87", "Vendor - All Details", f"A{r_v_all}" if r_v_all else None),
                        (14, c_tot_all, COLOR_TOTAL_NUM, "Vendor - All Details", f"A{r_v_all}" if r_v_all else None),
                    ]

                for col_idx, cnt, num_color, tgt_sheet, tgt_coord in v_count_mappings:
                    cell = ws_vendor.cell(row=v_curr_row, column=col_idx)
                    cell.alignment = align_center
                    cell.fill = row_fill
                    cell.border = border_cell

                    if cnt == 0:
                        cell.value = "—"
                        cell.font = font_cell_muted
                    else:
                        cell.value = cnt
                        f_num = Font(name="Calibri", size=10, bold=True, color=f"FF{num_color}")
                        cell.font = f_num
                        if tgt_sheet and tgt_coord:
                            set_link(cell, tgt_sheet, tgt_coord, font=f_num)

                v_curr_row += 1

        # 7. Bottom Vendor Grand Total Row
        ws_vendor.merge_cells(start_row=v_curr_row, start_column=1, end_row=v_curr_row, end_column=2)
        ws_vendor.row_dimensions[v_curr_row].height = 26
        ws_vendor.cell(row=v_curr_row, column=1, value=f"   GRAND TOTAL ({len(vendors_sorted)} Vendors)")
        style_range(ws_vendor, 1, v_curr_row, 2, v_curr_row, fill=fill_fleet_grand, font=Font(name="Calibri", size=10, bold=True, color="FFFFFFFF"), alignment=align_left, border=border_fleet_grand)

        if single_role == "TSI":
            v_fleet_col_map = [
                (3, v_fleet_sums["90_plus_tsi"], "Vendor - Above 90"),
                (4, v_fleet_sums["30_90_tsi"], "Vendor - 30 to 90"),
                (5, v_fleet_sums["0_30_tsi"], "Vendor - Below 30"),
                (6, v_fleet_sums["tot_tsi"], "Vendor - All Details"),
            ]
        elif single_role == "TA":
            v_fleet_col_map = [
                (3, v_fleet_sums["90_plus_ta"], "Vendor - Above 90"),
                (4, v_fleet_sums["30_90_ta"], "Vendor - 30 to 90"),
                (5, v_fleet_sums["0_30_ta"], "Vendor - Below 30"),
                (6, v_fleet_sums["tot_ta"], "Vendor - All Details"),
            ]
        else:
            v_fleet_col_map = [
                (3, v_fleet_sums["90_plus_tsi"], "Vendor - Above 90"),
                (4, v_fleet_sums["90_plus_ta"], "Vendor - Above 90"),
                (5, v_fleet_sums["90_plus_tot"], "Vendor - Above 90"),
                (6, v_fleet_sums["30_90_tsi"], "Vendor - 30 to 90"),
                (7, v_fleet_sums["30_90_ta"], "Vendor - 30 to 90"),
                (8, v_fleet_sums["30_90_tot"], "Vendor - 30 to 90"),
                (9, v_fleet_sums["0_30_tsi"], "Vendor - Below 30"),
                (10, v_fleet_sums["0_30_ta"], "Vendor - Below 30"),
                (11, v_fleet_sums["0_30_tot"], "Vendor - Below 30"),
                (12, v_fleet_sums["tot_tsi"], "Vendor - All Details"),
                (13, v_fleet_sums["tot_ta"], "Vendor - All Details"),
                (14, v_fleet_sums["tot_all"], "Vendor - All Details"),
            ]

        for col_idx, tot_val, tgt_sheet in v_fleet_col_map:
            cell = ws_vendor.cell(row=v_curr_row, column=col_idx, value=tot_val)
            cell.fill = fill_fleet_grand
            f_tot = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
            cell.font = f_tot
            cell.alignment = align_center
            cell.border = border_fleet_grand
            if tgt_sheet:
                set_link(cell, tgt_sheet, "A1", font=f_tot)

        ws_vendor.freeze_panes = "A9"

    # Ensure Vendor Summary (if invoice) or Ageing Summary is active tab when opened
    if is_invoice:
        workbook.active = ws_vendor
    else:
        workbook.active = ws_main

    return workbook


@router.get("/export")
def export_pending_items(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    vessel_name: list[str] | None = Query(default=None),
    stage: list[str] | None = Query(default=None),
    owner_role: list[str] | None = Query(default=None),
    owner_name: list[str] | None = Query(default=None),
    ageing_bracket: str | None = Query(default=None),
    critical: bool | None = Query(default=None),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
) -> StreamingResponse:
    owners_map = vessel_owners.load_vessel_owners(db)
    items = _sorted(
        _filtered(_compute_pending_items(db, owners_map=owners_map), search, vessel_name, stage, owner_role, owner_name, ageing_bracket, critical),
        sort_by,
        sort_dir,
    )

    workbook = _build_pending_items_ageing_workbook(
        items=items,
        stage_filter=stage,
        role_filter=owner_role,
        search_filter=search,
        vessel_filter=vessel_name,
        owner_filter=owner_name,
        ageing_bracket_filter=ageing_bracket,
        owners_map=owners_map,
    )

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    # Frontend sends stage + optional owner_role (its tab/sub-tab selection), so
    # name the file after them; falls back to a generic name for any other combination.
    stage_clean = [s for s in (stage or []) if s]
    role_clean = [r.strip().upper() for r in (owner_role or []) if r and r.strip().upper() != "ALL"]
    if len(stage_clean) == 1 and len(role_clean) == 1:
        filename = f"{stage_clean[0].replace(' ', '_')}_{role_clean[0]}_Pending_Ageing.xlsx"
    elif len(stage_clean) == 1:
        filename = f"{stage_clean[0].replace(' ', '_')}_All_Pending_Ageing.xlsx"
    elif len(role_clean) == 1:
        filename = f"Fleet_{role_clean[0]}_Pending_Ageing.xlsx"
    else:
        filename = "Fleet_All_Pending_Ageing.xlsx"

    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _build_pending_items_html_summary(
    tsi_groups: list[PendingStageSummaryOwnerGroup],
    ta_groups: list[PendingStageSummaryOwnerGroup],
    tsi_totals: PendingStageSummaryTotals,
    ta_totals: PendingStageSummaryTotals,
    fleet_totals: PendingStageSummaryTotals,
    week_labels: list[str],
    role_label: str = "ALL",
    filename: str = "report.xlsx",
    stage_label: str | None = None,
    sub_filter: str = "all",
    custom_body: str | None = None,
) -> str:
    date_str = datetime.now().strftime("%d %b %Y")
    clean_role = (role_label or "ALL").strip().upper()
    clean_sub = (sub_filter or "all").strip().lower()
    wk_start = week_labels[0] if week_labels else "W1"
    wk_end = week_labels[-1] if week_labels else "W5"

    stage_upper = (stage_label or "").strip().upper()
    if stage_upper == "REQUISITION":
        if clean_sub == "critical":
            stage_heading = "Critical Requisitions"
        elif clean_sub == "ageing_90":
            stage_heading = "90+ Days Overdue Requisitions"
        else:
            stage_heading = "Requisitions"
    elif stage_upper == "PURCHASE ORDER":
        stage_heading = "Purchase Orders"
    elif stage_upper == "INVOICE":
        stage_heading = "Invoices"
    elif stage_label:
        stage_heading = stage_label.strip()
    else:
        stage_heading = "Fleet Pending Items"

    tsi_disp = ROLE_DISPLAY_NAMES["TSI"]
    ta_disp = ROLE_DISPLAY_NAMES["TA"]

    if clean_role == "TSI":
        active_totals = tsi_totals
        banner_title = f"{tsi_disp} {stage_heading} & 5-Week Trend Summary"
        banner_bg = "linear-gradient(135deg, #1E3A8A 0%, #0F172A 100%)"
        accent_color = "#1E3A8A"
        sections = [(f"{tsi_disp} — {stage_heading}", "TSI", tsi_groups, tsi_totals, "#1E3A8A")]
    elif clean_role == "TA":
        active_totals = ta_totals
        banner_title = f"{ta_disp} {stage_heading} & 5-Week Trend Summary"
        banner_bg = "linear-gradient(135deg, #581C87 0%, #0F172A 100%)"
        accent_color = "#581C87"
        sections = [(f"{ta_disp} — {stage_heading}", "TA", ta_groups, ta_totals, "#581C87")]
    else:
        active_totals = fleet_totals
        banner_title = f"{stage_heading} — {tsi_disp} & {ta_disp} Pending & 5-Week Trend Summary"
        banner_bg = "linear-gradient(135deg, #0F2942 0%, #0F172A 100%)"
        accent_color = "#0F4C81"
        sections = [
            (f"{tsi_disp} — {stage_heading}", "TSI", tsi_groups, tsi_totals, "#1E3A8A"),
            (f"{ta_disp} — {stage_heading}", "TA", ta_groups, ta_totals, "#581C87"),
        ]

    kpi_trend_val, kpi_trend_sub, kpi_trend_color = _format_trend_kpi(active_totals)

    def _age_badge(val: int, bg: str, fg: str, bold: bool = False) -> str:
        if val <= 0:
            return '<span style="color:#CBD5E1;">&mdash;</span>'
        fw = "800" if bold else "700"
        return f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;background:{bg};color:{fg};font-weight:{fw};font-size:12px;">{val}</span>'

    sections_html = []
    visible_vessel_count = 0
    for sec_title, sec_role, groups, totals, hdr_color in sections:
        sec_role_disp = ROLE_DISPLAY_NAMES.get(sec_role, sec_role)
        nz_groups = [
            (g, [v for v in g.vessels if v.total_count > 0])
            for g in groups
            if g.total_count > 0
        ]
        nz_groups = [(g, vs) for g, vs in nz_groups if vs]
        if clean_role == "ALL" and not nz_groups:
            continue

        visible_vessel_count += sum(len(vs) for _, vs in nz_groups)
        rows_html = []
        for g, nz_vessels in nz_groups:
            for v_idx, v in enumerate(nz_vessels):
                trend_markup = _make_trend_html_circles(
                    v.weekly_trend, v.weekly_trend_statuses, v.trend_diff, v.trend_status, week_labels
                )
                owner_cell = ""
                if v_idx == 0:
                    owner_cell = (
                        f'<td rowspan="{len(nz_vessels)}" style="padding:10px 12px;border:1px solid #E2E8F0;font-weight:700;color:#0F172A;vertical-align:middle;background:#FFFFFF;">'
                        f'{_html_escape(str(g.owner_name), quote=True)}'
                        f'<div style="font-size:11px;color:#64748B;font-weight:normal;">{len(nz_vessels)} Pending {"Vessel" if len(nz_vessels) == 1 else "Vessels"}</div>'
                        f'</td>'
                    )

                b90 = _age_badge(v.above_90_count, "#FEE2E2", "#B91C1C")
                b3090 = _age_badge(v.between_30_90_count, "#FEF3C7", "#92400E")
                b030 = _age_badge(v.below_30_count, "#EFF6FF", "#1E40AF")
                tot_val = f'<strong style="color:{hdr_color};font-size:13px;">{v.total_count}</strong>'

                rows_html.append(f"""
                <tr style="background:#FFFFFF;">
                    {owner_cell}
                    <td style="padding:8px 12px;border:1px solid #E2E8F0;font-weight:600;color:#1E293B;vertical-align:middle;">{_html_escape(str(v.vessel_name), quote=True)}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{b90}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{b3090}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{b030}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{tot_val}</td>
                    <td style="padding:8px 10px;border:1px solid #E2E8F0;text-align:center;vertical-align:middle;">{trend_markup}</td>
                </tr>
                """)

            sub_trend_markup = _make_trend_html_circles(
                g.weekly_trend, g.weekly_trend_statuses, g.trend_diff, g.trend_status, week_labels
            )
            sub_90 = _age_badge(g.above_90_total, "#FEE2E2", "#B91C1C", bold=True)
            sub_3090 = _age_badge(g.between_30_90_total, "#FEF3C7", "#92400E", bold=True)
            sub_030 = _age_badge(g.below_30_total, "#EFF6FF", "#1E40AF", bold=True)
            rows_html.append(f"""
            <tr style="background:#F1F5F9;border-top:1px solid #CBD5E1;font-weight:700;">
                <td colspan="2" style="padding:9px 12px;border:1px solid #CBD5E1;color:#0F172A;vertical-align:middle;">
                    <span style="display:inline-block;padding:1px 6px;border-radius:4px;background:#E2E8F0;color:#334155;font-size:10px;margin-right:6px;letter-spacing:0.5px;">&#8721; SUBTOTAL</span>
                    <strong>{_html_escape(str(g.owner_name), quote=True)}</strong>
                    <span style="font-size:11px;color:#64748B;font-weight:normal;margin-left:6px;">({len(nz_vessels)} {"vessel" if len(nz_vessels) == 1 else "vessels"})</span>
                </td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{sub_90}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{sub_3090}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{sub_030}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;color:{hdr_color};font-size:13px;font-weight:800;">{g.total_count}</td>
                <td style="padding:9px 10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{sub_trend_markup}</td>
            </tr>
            """)

        if not rows_html:
            rows_html.append(
                f'<tr><td colspan="7" style="padding:18px;text-align:center;color:#64748B;border:1px solid #E2E8F0;">No pending {_html_escape(stage_heading.lower(), quote=True)} found for {_html_escape(sec_role_disp, quote=True)}.</td></tr>'
            )

        fleet_trend_markup = _make_trend_html_circles(
            totals.weekly_trend, totals.weekly_trend_statuses, totals.trend_diff, totals.trend_status, week_labels
        )
        tot_90 = _age_badge(totals.above_90_total, "#FEE2E2", "#B91C1C", bold=True)
        tot_3090 = _age_badge(totals.between_30_90_total, "#FEF3C7", "#92400E", bold=True)
        tot_030 = _age_badge(totals.below_30_total, "#EFF6FF", "#1E40AF", bold=True)

        sections_html.append(f"""
        <div style="margin-top:24px;border-radius:8px;overflow:hidden;border:1px solid #CBD5E1;box-shadow:0 1px 3px rgba(15,23,42,0.06);">
            <div style="background:{hdr_color};padding:12px 16px;color:#FFFFFF;font-weight:700;font-size:14px;letter-spacing:0.3px;">
                {_html_escape(sec_title, quote=True)}
            </div>
            <div style="overflow-x:auto;-webkit-overflow-scrolling:touch;">
            <table style="width:100%;min-width:680px;border-collapse:collapse;font-size:12px;background:#FFFFFF;" cellpadding="0" cellspacing="0">
                <thead>
                    <tr style="background:#334155;color:#FFFFFF;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;">
                        <th style="padding:8px 12px;text-align:left;border:1px solid #475569;">Owner ({_html_escape(sec_role_disp, quote=True)})</th>
                        <th style="padding:8px 12px;text-align:left;border:1px solid #475569;">Vessel Name</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:80px;">90+ Days</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:85px;">30&ndash;90 Days</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:80px;">&lt; 30 Days</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:75px;">Total</th>
                        <th style="padding:8px 10px;text-align:center;border:1px solid #475569;width:220px;">5-Wk Trend ({_html_escape(str(wk_start), quote=True)} &rarr; {_html_escape(str(wk_end), quote=True)})</th>
                    </tr>
                </thead>
                <tbody>
                    {''.join(rows_html)}
                </tbody>
                <tfoot>
                    <tr style="background:#E2E8F0;border-top:2px solid #0F172A;font-weight:800;">
                        <td colspan="2" style="padding:10px 12px;border:1px solid #CBD5E1;color:{hdr_color};font-size:12px;">
                            FLEET {_html_escape(sec_role_disp.upper(), quote=True)} TOTAL
                        </td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{tot_90}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{tot_3090}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{tot_030}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;color:{hdr_color};font-size:14px;font-weight:900;">{totals.grand_total}</td>
                        <td style="padding:10px;border:1px solid #CBD5E1;text-align:center;vertical-align:middle;">{fleet_trend_markup}</td>
                    </tr>
                </tfoot>
            </table>
            </div>
        </div>
        """)

    if not sections_html:
        sections_html.append(f"""
        <div style="margin-top:24px;padding:24px;text-align:center;background:#F8FAFC;border:1px solid #CBD5E1;border-radius:8px;color:#64748B;font-size:13px;">
            No pending {_html_escape(stage_heading.lower(), quote=True)} items found.
        </div>
        """)

    safe_summary_filename = _html_escape(str(filename), quote=True)
    if stage_upper == "INVOICE":
        attachment_desc = "Full interactive Excel workbook with Vendor Summary, Vessel Ageing Matrix, ageing bracket breakdowns (Below 30, 30-90, Above 90 Days), and complete item details."
    else:
        attachment_desc = "Full interactive Excel workbook with Vessel Ageing Matrix, ageing bracket breakdowns (Below 30, 30-90, Above 90 Days), and all vessel-wise item details."

    custom_body_block = _format_custom_email_body_html(custom_body, summary_top=True) or "<!-- CUSTOM_BODY_SLOT -->"

    body_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{_html_escape(banner_title, quote=True)}</title>
</head>
<body style="margin:0;padding:24px 12px;background:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1E293B;">
{custom_body_block}
<div style="max-width:960px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:12px;overflow:hidden;box-shadow:0 4px 12px rgba(15,23,42,0.06);">

    <!-- Header Banner -->
    <div style="background:{banner_bg};padding:24px 28px;color:#FFFFFF;">
        <div style="font-size:11px;text-transform:uppercase;letter-spacing:1px;opacity:0.8;margin-bottom:4px;font-weight:700;">OZELLAR MARINE MANAGEMENT &bull; PI TRACKER</div>
        <h1 style="margin:0;font-size:20px;font-weight:800;letter-spacing:-0.2px;">{_html_escape(banner_title, quote=True)}</h1>
        <div style="margin-top:6px;font-size:12px;opacity:0.85;">Generated on {date_str} &bull; 5-Week Weekly Backlog Trend ({_html_escape(str(wk_start), quote=True)} to {_html_escape(str(wk_end), quote=True)}) &bull; {visible_vessel_count} Active {"Vessel" if visible_vessel_count == 1 else "Vessels"}</div>
    </div>

    <div style="padding:24px 28px;">
        <!-- KPI Summary Cards -->
        <div style="overflow-x:auto;-webkit-overflow-scrolling:touch;">
        <table style="width:100%;min-width:520px;border-collapse:separate;border-spacing:8px;margin-bottom:8px;" cellpadding="0" cellspacing="0">
            <tr>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">Total Pending</div>
                    <div style="font-size:22px;font-weight:800;color:{accent_color};margin-top:4px;">{active_totals.grand_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">90+ Days</div>
                    <div style="font-size:22px;font-weight:800;color:#DC2626;margin-top:4px;">{active_totals.above_90_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">30&ndash;90 Days</div>
                    <div style="font-size:22px;font-weight:800;color:#D97706;margin-top:4px;">{active_totals.between_30_90_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">&lt; 30 Days</div>
                    <div style="font-size:22px;font-weight:800;color:#0284C7;margin-top:4px;">{active_totals.below_30_total}</div>
                </td>
                <td style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 14px;text-align:center;width:20%;">
                    <div style="font-size:10px;font-weight:700;color:#64748B;text-transform:uppercase;letter-spacing:0.5px;">5-Wk Net Change</div>
                    <div style="font-size:20px;font-weight:800;color:{kpi_trend_color};margin-top:4px;">{kpi_trend_val}</div>
                    <div style="font-size:9.5px;color:#64748B;margin-top:2px;">{kpi_trend_sub}</div>
                </td>
            </tr>
        </table>
        </div>

        <!-- Role Sections Tables -->
        {''.join(sections_html)}

        <!-- Attachment Box -->
        <div style="margin-top:24px;padding:14px 18px;background:#F8FAFC;border:1px dashed #CBD5E1;border-radius:8px;">
            <strong style="color:#0F172A;font-size:13px;">Attached Spreadsheet: {safe_summary_filename}</strong>
            <div style="font-size:11px;color:#64748B;margin-top:3px;">
                {attachment_desc}
            </div>
        </div>

        <!-- Footer -->
        <div style="margin-top:24px;border-top:1px solid #E2E8F0;padding-top:14px;font-size:11px;color:#64748B;line-height:1.5;">
            This summary was dispatched automatically by Ozellar PI Monitoring Engine.<br>
            For live updates, interactive vessel drill-down, or immediate action, please access the <strong>PI Tracker</strong>.
        </div>
    </div>
</div>
</body>
</html>"""
    return body_html


def _prepare_stage_summary_email_context(
    db: Session,
    payload: SendPendingSummaryEmailRequest,
) -> dict:
    target_role = (payload.role or "ALL").strip().upper()
    if target_role not in ("ALL", "TSI", "TA"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid role. Must be 'ALL', 'TSI', or 'TA'.",
        )

    owners_map = vessel_owners.load_vessel_owners(db)
    all_items = _compute_pending_items(db, owners_map=owners_map)
    stage_clean = payload.stage.strip() if payload.stage and payload.stage.strip() else None
    stage_upper = (stage_clean or "").upper()

    sub_filter = "all"
    metric = "total"
    if stage_upper == "REQUISITION":
        stage_items = [i for i in all_items if (i.stage or "").upper() == "REQUISITION"]
        if payload.critical is True:
            sub_filter = "critical"
            metric = "crit_req"
            stage_items = [i for i in stage_items if i.critical is True]
        elif payload.ageing_90 is True:
            sub_filter = "ageing_90"
            metric = "age90_req"
            stage_items = [i for i in stage_items if (i.ageing_days or 0) > 90]
        else:
            metric = "req"
    elif stage_upper == "PURCHASE ORDER":
        metric = "po"
        stage_items = [i for i in all_items if (i.stage or "").upper() == "PURCHASE ORDER"]
    elif stage_upper == "INVOICE":
        metric = "inv"
        stage_items = [i for i in all_items if (i.stage or "").upper() == "INVOICE"]
    elif stage_clean:
        stage_items = [i for i in all_items if (i.stage or "").upper() == stage_upper]
    else:
        stage_items = all_items

    target_role_display = ROLE_DISPLAY_NAMES.get(target_role, target_role)
    role_suffix = target_role_display.replace(" ", "_") if target_role != "ALL" else "All"
    items_for_role = (
        [i for i in stage_items if (i.owner_role or "").upper() in _OWNER_ROLES]
        if target_role == "ALL"
        else [i for i in stage_items if (i.owner_role or "").upper() == target_role]
    )

    date_str = datetime.now().strftime("%d %b %Y")
    if stage_upper == "REQUISITION" and sub_filter == "critical":
        attachment_filename = f"Critical_Requisition_{role_suffix}_Pending_Ageing.xlsx"
        default_subject = f"Critical Requisitions - {target_role_display} Pending Ageing & Trend Summary ({date_str})"
    elif stage_upper == "REQUISITION" and sub_filter == "ageing_90":
        attachment_filename = f"Overdue_90_Requisition_{role_suffix}_Pending_Ageing.xlsx"
        default_subject = f"90+ Days Requisitions - {target_role_display} Pending Ageing & Trend Summary ({date_str})"
    elif stage_clean:
        attachment_filename = f"{stage_clean.replace(' ', '_')}_{role_suffix}_Pending_Ageing.xlsx"
        default_subject = f"{stage_clean} - {target_role_display} Pending Ageing & Trend Summary ({date_str})"
    else:
        attachment_filename = f"Fleet_{role_suffix}_Pending_Ageing.xlsx"
        default_subject = f"Fleet {target_role_display} Pending Ageing & Trend Summary ({date_str})"

    trend_map, week_labels = _compute_5_week_trends(db, all_items, metric=metric, owners_map=owners_map)
    tsi_groups, tsi_totals = _build_stage_summary_role_groups("TSI", stage_items, trend_map, owners_map=owners_map)
    ta_groups, ta_totals = _build_stage_summary_role_groups("TA", stage_items, trend_map, owners_map=owners_map)

    fleet_trend, fleet_statuses, fleet_diff, fleet_status = _aggregate_trend_series(
        [tsi_totals.weekly_trend, ta_totals.weekly_trend]
    )
    fleet_totals = PendingStageSummaryTotals(
        above_90_total=tsi_totals.above_90_total + ta_totals.above_90_total,
        between_30_90_total=tsi_totals.between_30_90_total + ta_totals.between_30_90_total,
        below_30_total=tsi_totals.below_30_total + ta_totals.below_30_total,
        grand_total=tsi_totals.grand_total + ta_totals.grand_total,
        weekly_trend=fleet_trend,
        weekly_trend_statuses=fleet_statuses,
        trend_diff=fleet_diff,
        trend_status=fleet_status,
    )

    html_body = _build_pending_items_html_summary(
        tsi_groups=tsi_groups,
        ta_groups=ta_groups,
        tsi_totals=tsi_totals,
        ta_totals=ta_totals,
        fleet_totals=fleet_totals,
        week_labels=week_labels,
        role_label=target_role,
        filename=attachment_filename,
        stage_label=stage_clean,
        sub_filter=sub_filter,
        custom_body=payload.body,
    )

    return {
        "target_role": target_role,
        "stage_clean": stage_clean,
        "stage_items": stage_items,
        "items_for_role": items_for_role,
        "attachment_filename": attachment_filename,
        "default_subject": default_subject,
        "html_body": html_body,
    }


@router.post("/preview-summary-email", response_model=PreviewPendingSummaryEmailResponse)
def preview_pending_items_summary_email(
    payload: SendPendingSummaryEmailRequest,
    db: Session = Depends(get_db),
) -> PreviewPendingSummaryEmailResponse:
    ctx = _prepare_stage_summary_email_context(db, payload)
    default_to_emails, default_cc_emails = _resolve_summary_recipients(db, ctx["target_role"])

    return PreviewPendingSummaryEmailResponse(
        role=ctx["target_role"],
        stage=ctx["stage_clean"],
        subject=ctx["default_subject"],
        body=payload.body or "",
        from_mailbox="data@ozellar.com",
        default_to_emails=default_to_emails,
        default_cc_emails=default_cc_emails,
        attachment_filename=ctx["attachment_filename"],
        items_count=len(ctx["items_for_role"]),
        html_body=ctx["html_body"],
    )


@router.post("/send-summary-email", response_model=SendPendingSummaryEmailResponse)
def send_pending_items_summary_email(
    payload: SendPendingSummaryEmailRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> SendPendingSummaryEmailResponse:
    ctx = _prepare_stage_summary_email_context(db, payload)
    target_role = ctx["target_role"]
    stage_clean = ctx["stage_clean"]
    role_filter = [target_role] if target_role in ("TSI", "TA") else None
    stage_filter = [stage_clean] if stage_clean else None

    workbook = _build_pending_items_ageing_workbook(
        items=ctx["stage_items"],
        stage_filter=stage_filter,
        role_filter=role_filter,
        owners_map=vessel_owners.load_vessel_owners(db),
    )

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    attachment_bytes = buffer.getvalue()

    recipients, cc_recipients = _resolve_summary_recipients(
        db,
        target_role,
        to_emails=payload.to_emails,
        cc_emails=payload.cc_emails,
        test_email=payload.test_email,
    )

    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No active recipient emails provided or found for '{ROLE_DISPLAY_NAMES.get(target_role, target_role)}'.",
        )

    _validate_recipients(recipients, cc_recipients)

    subject = payload.subject.strip() if payload.subject and payload.subject.strip() else ctx["default_subject"]
    from_mailbox = "data@ozellar.com"

    try:
        send_mail(
            to_emails=recipients,
            subject=subject,
            html_body=ctx["html_body"],
            from_mailbox=from_mailbox,
            cc_emails=cc_recipients,
            attachments=[
                {
                    "name": ctx["attachment_filename"],
                    "contentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "contentBytes": attachment_bytes,
                }
            ],
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to send email: {e}",
        ) from e

    return SendPendingSummaryEmailResponse(
        sent=True,
        role=target_role,
        stage=stage_clean,
        recipients=recipients,
        cc_recipients=cc_recipients,
        subject=subject,
        from_mailbox=from_mailbox,
        attachment_filename=ctx["attachment_filename"],
        items_count=len(ctx["items_for_role"]),
    )

