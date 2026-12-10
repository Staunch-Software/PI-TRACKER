import math
import uuid
from datetime import date, datetime
from io import BytesIO

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.api.deps import require_module_access, require_roles
from app.core.enums import AuditAction, AuditEntityType, BankDetailsStatus, UserRole
from app.db.session import get_db
from app.models.user import User
from app.models.vendor_bank_attachment import VendorBankAttachment
from app.models.vendor_bank_detail import VendorBankDetail
from app.models.vendor_detail_bulk_scrape_run import VendorDetailBulkScrapeRun
from app.models.vendor_master_attachment import VendorMasterAttachment
from app.models.po_entry import PoEntry
from app.models.vendor_master_entry import VendorMasterEntry
from app.models.vendor_tracker_entry import VendorTrackerEntry
from app.schemas.common import PaginatedResult
from app.schemas.vendor_management import (
    VendorActivityOut,
    VendorAttachmentSummaryOut,
    VendorBankDetailOut,
    VendorBankRequestPreview,
    VendorBankRequestSend,
    VendorDetailBulkScrapeRunOut,
    VendorMasterLookupResult,
    VendorTrackerEntryCreate,
    VendorTrackerEntryDetailOut,
    VendorTrackerEntryOut,
    VendorVerificationReminderPreview,
    VendorVerificationReminderSend,
    VendorVesselBreakdownOut,
)
from app.services.audit import write_audit_log
from app.services.blob_storage import generate_download_sas_url
from app.services.pi_reminder_mailer import ALWAYS_CC, send_mail, validate_recipient_emails
from app.services.pi_reminder_templates import bank_details_request_email, verification_reminder_email
from app.services.vendor_master_scraper.detail_scraper import run_bulk_detail_scrape, scrape_vendor_detail

VERIFICATION_REMINDER_DEFAULT_TO = "accountspayable@ozellar.com"

# Module-level gate (can_access_vendor, Admin always passes) on every route; writes additionally
# need Admin/Editor, same stance as every other module in this app.
router = APIRouter(
    prefix="/vendor-management",
    tags=["vendor-management"],
    dependencies=[Depends(require_module_access("vendor"))],
)

_writers = require_roles(UserRole.ADMIN, UserRole.EDITOR)

# The 5 fields SmartPAL's own Bank Details tab is checked against (same set the purchaser manually
# re-keys into the Verified Bank Fields column) — (VendorBankDetail attribute, display label).
# IBAN was dropped from this mandatory set 2026-12-10 (confirmed with the user) — it's no longer
# required for completeness, but still shown folded into the Account Number row's label (see
# _account_number_label) whenever SmartPAL has it on file, since it's still useful banking context.
_BANK_MANDATORY_FIELDS: list[tuple[str, str]] = [
    ("beneficiary_name", "Beneficiary Name"),
    ("bank_name", "Bank Name"),
    ("branch_name", "Branch Name"),
    ("account_number", "Account Number"),
    ("swift_code", "Swift Code"),
]

# Fixed, short allowlist for the "Send Bank Details Request" preview modal's From dropdown —
# validated server-side so a client can't send as an arbitrary mailbox (Mail.Send is an
# application-wide Graph permission, see pi_reminder_mailer.py).
BANK_REQUEST_SENDERS: dict[str, str] = {
    "jayasri.v@ozellar.com": "Jayasri Viswanathan",
    "gayathri.p@ozellar.com": "Gayathri Sarvanan",
    "radhakrishnan.p@ozellar.com": "Radhakrishnan Perumal",
}

# Added 2026-11-04 (confirmed with the user): both vendor-bank mail drafts should default-CC this
# address, on top of send_mail's own ALWAYS_CC — these are editable defaults, not enforced, so the
# user can still remove it in the modal before sending.
VENDOR_MANAGEMENT_DEFAULT_CC = "vrm@ozellar.com"


def _actor_name(db: Session, user_id: uuid.UUID | None) -> str | None:
    if not user_id:
        return None
    user = db.get(User, user_id)
    return user.full_name if user else None


def _bank_rep_row(db: Session, vendor_code: str) -> tuple[VendorBankDetail | None, int]:
    """The vendor's representative SmartPAL bank row (the one marked Default, else the first) plus
    the total row count — used both for display (bank_details_count) and for the PAL-completeness
    gate (_pal_bank_completeness)."""
    rows = db.query(VendorBankDetail).filter(VendorBankDetail.vendor_code == vendor_code).all()
    if not rows:
        return None, 0
    rep = next((r for r in rows if r.is_default), rows[0])
    return rep, len(rows)


def _account_number_label(bank_row: VendorBankDetail | None) -> str:
    """IBAN isn't itself a mandatory field anymore, but SmartPAL's IBAN value (when present) is
    still worth surfacing, so it rides along on the Account Number row's label instead."""
    return "Account Number / IBAN" if bank_row and bank_row.iban else "Account Number"


def _bank_field_label(attr: str, label: str, bank_row: VendorBankDetail | None) -> str:
    return _account_number_label(bank_row) if attr == "account_number" else label


def _pal_bank_completeness(bank_row: VendorBankDetail | None) -> tuple[bool, list[str], list[str]]:
    """Returns (complete, missing_labels, all_labels). all_labels is this vendor's exact ordered
    label set — only the Account Number label varies (see _account_number_label) — so the frontend
    can render a full present/missing checklist, not just what's missing."""
    all_labels = [_bank_field_label(attr, label, bank_row) for attr, label in _BANK_MANDATORY_FIELDS]
    if not bank_row:
        return False, list(all_labels), all_labels
    missing = [
        _bank_field_label(attr, label, bank_row) for attr, label in _BANK_MANDATORY_FIELDS if not getattr(bank_row, attr)
    ]
    return len(missing) == 0, missing, all_labels


def _attachments_map(
    db: Session,
    vendor_codes: set[str],
    tracker_entries_by_code: dict[str, VendorTrackerEntry | None],
) -> dict[str, list[VendorAttachmentSummaryOut]]:
    if not vendor_codes:
        return {}

    result: dict[str, list[VendorAttachmentSummaryOut]] = {code: [] for code in vendor_codes}

    master_rows = (
        db.query(VendorMasterAttachment)
        .filter(VendorMasterAttachment.vendor_code.in_(vendor_codes))
        .order_by(VendorMasterAttachment.downloaded_at.desc())
        .all()
    )
    for ma in master_rows:
        if ma.vendor_code in result:
            result[ma.vendor_code].append(
                VendorAttachmentSummaryOut(
                    id=ma.id,
                    file_name=ma.file_name,
                    content_type=ma.content_type,
                    size_bytes=ma.size_bytes,
                    source="smartpal",
                    download_url=generate_download_sas_url(ma.blob_key),
                )
            )

    entry_id_to_code: dict[uuid.UUID, str] = {}
    for code, entry in tracker_entries_by_code.items():
        if entry and entry.id:
            entry_id_to_code[entry.id] = code

    if entry_id_to_code:
        bank_rows = (
            db.query(VendorBankAttachment)
            .filter(VendorBankAttachment.vendor_tracker_entry_id.in_(list(entry_id_to_code.keys())))
            .order_by(VendorBankAttachment.uploaded_at.desc())
            .all()
        )
        for ba in bank_rows:
            code = entry_id_to_code.get(ba.vendor_tracker_entry_id)
            if code and code in result:
                result[code].append(
                    VendorAttachmentSummaryOut(
                        id=ba.id,
                        file_name=ba.file_name,
                        content_type=ba.content_type,
                        size_bytes=ba.size_bytes,
                        source="bank",
                        download_url=generate_download_sas_url(ba.blob_key),
                    )
                )

    return result


def _single_vendor_attachments(
    db: Session, vendor_code: str, entry: VendorTrackerEntry | None
) -> list[VendorAttachmentSummaryOut]:
    if not vendor_code:
        return []
    t_map = {vendor_code: entry} if entry else {}
    return _attachments_map(db, {vendor_code}, t_map).get(vendor_code, [])


def _to_out(
    entry: VendorTrackerEntry | None,
    master: VendorMasterEntry | None,
    bank_row: VendorBankDetail | None,
    bank_count: int,
    db: Session,
    attachments: list[VendorAttachmentSummaryOut] | None = None,
) -> VendorTrackerEntryOut:
    """entry is None for an "All Vendors" row with no vendor_tracker_entries row yet — every
    tracker-owned field below falls back to its untracked default in that case (see
    VendorTrackerEntryOut's nullable id/seq_no/created_at/updated_at). See
    /vendor-management/by-vendor-code/{vendor_code}/ensure-tracking for how such a row becomes
    real on first user action."""
    code = entry.vendor_code if entry else (master.vendor_code if master else "")
    if attachments is None and code:
        attachments = _single_vendor_attachments(db, code, entry)
    has_mandatory = bool(master and master.email and master.address and master.phone_1)
    pal_complete, pal_missing, pal_labels = _pal_bank_completeness(bank_row)
    return VendorTrackerEntryOut(
        id=entry.id if entry else None,
        seq_no=entry.seq_no if entry else None,
        vendor_code=code,
        is_dd_vendor=entry.is_dd_vendor if entry else False,
        bank_details_status=entry.bank_details_status if entry else BankDetailsStatus.MISSING.value,
        bank_request_sent_at=entry.bank_request_sent_at if entry else None,
        bank_request_sent_by_name=_actor_name(db, entry.bank_request_sent_by) if entry else None,
        bank_details_received_at=entry.bank_details_received_at if entry else None,
        bank_details_received_by_name=_actor_name(db, entry.bank_details_received_by) if entry else None,
        bank_details_updated_at=entry.bank_details_updated_at if entry else None,
        bank_details_updated_by_name=_actor_name(db, entry.bank_details_updated_by) if entry else None,
        bank_beneficiary_name=entry.bank_beneficiary_name if entry else None,
        bank_name=entry.bank_name if entry else None,
        bank_branch_name=entry.bank_branch_name if entry else None,
        bank_account_number=entry.bank_account_number if entry else None,
        bank_iban=entry.bank_iban if entry else None,
        bank_swift_code=entry.bank_swift_code if entry else None,
        bank_verification_completed=entry.bank_verification_completed if entry else False,
        bank_verification_completed_by_name=_actor_name(db, entry.bank_verification_completed_by) if entry else None,
        bank_verification_completed_at=entry.bank_verification_completed_at if entry else None,
        created_at=entry.created_at if entry else None,
        updated_at=entry.updated_at if entry else None,
        vendor_name=master.vendor_name if master else None,
        vendor_type=master.vendor_type if master else None,
        vendor_email=master.email if master else None,
        vendor_phone_1=master.phone_1 if master else None,
        vendor_address=master.address if master else None,
        vendor_city=master.city if master else None,
        vendor_country=master.country if master else None,
        vendor_state=master.state if master else None,
        detail_scrape_pending=not (master and master.detail_scraped_at),
        has_mandatory_details=has_mandatory,
        bank_details_count=bank_count,
        bank_details_in_pal_complete=pal_complete,
        bank_details_in_pal_missing_fields=pal_missing,
        bank_details_in_pal_field_labels=pal_labels,
        attachments=attachments or [],
    )


def _get_or_create_tracker_entry(
    db: Session, vendor_code: str, current_user: User
) -> tuple[VendorTrackerEntry, bool]:
    """Returns (entry, was_created). Used by both the idempotent "+ Add DD Vendor" POST and the
    "All Vendors" tab's ensure-tracking endpoint — the only difference between those two call
    sites is whether is_dd_vendor gets flipped True afterward, not whether/how the row itself gets
    created."""
    entry = db.query(VendorTrackerEntry).filter(VendorTrackerEntry.vendor_code == vendor_code).first()
    if entry:
        return entry, False
    entry = VendorTrackerEntry(vendor_code=vendor_code, created_by=current_user.id, updated_by=current_user.id)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry, True


def _bank_rep_map(db: Session, vendor_codes: set[str]) -> dict[str, tuple[VendorBankDetail | None, int]]:
    """vendor_code -> (representative bank row, total row count), batch-loaded for a page of
    vendor_codes at once — shared by the DD-only list, the All Vendors list, and anywhere else that
    needs this for more than one vendor at a time."""
    if not vendor_codes:
        return {}
    bank_rows_by_vendor: dict[str, list[VendorBankDetail]] = {}
    for row in db.query(VendorBankDetail).filter(VendorBankDetail.vendor_code.in_(vendor_codes)).all():
        bank_rows_by_vendor.setdefault(row.vendor_code, []).append(row)
    result: dict[str, tuple[VendorBankDetail | None, int]] = {}
    for code, rows in bank_rows_by_vendor.items():
        result[code] = (next((r for r in rows if r.is_default), rows[0]), len(rows))
    return result


def _attach_live_data(db: Session, entries: list[VendorTrackerEntry]) -> list[VendorTrackerEntryOut]:
    vendor_codes = {e.vendor_code for e in entries}
    masters = {
        m.vendor_code: m for m in db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code.in_(vendor_codes)).all()
    } if vendor_codes else {}
    bank_reps = _bank_rep_map(db, vendor_codes)
    tracker_entries_by_code = {e.vendor_code: e for e in entries}
    attachments_map = _attachments_map(db, vendor_codes, tracker_entries_by_code)

    out = []
    for e in entries:
        rep, count = bank_reps.get(e.vendor_code, (None, 0))
        atts = attachments_map.get(e.vendor_code, [])
        out.append(_to_out(e, masters.get(e.vendor_code), rep, count, db, attachments=atts))
    return out


def _dd_vendors_query(db: Session, search: str | None):
    query = db.query(VendorTrackerEntry).filter(VendorTrackerEntry.is_dd_vendor.is_(True))
    if search and search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.filter(VendorTrackerEntry.vendor_code.ilike(pattern, escape="\\"))
    return query.order_by(VendorTrackerEntry.seq_no.asc())


@router.get("", response_model=PaginatedResult[VendorTrackerEntryOut])
def list_vendor_tracker_entries(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=1000),
) -> PaginatedResult[VendorTrackerEntryOut]:
    query = _dd_vendors_query(db, search)

    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    return PaginatedResult[VendorTrackerEntryOut](items=_attach_live_data(db, rows), total=total, page=page, page_size=page_size)


@router.get("/dd/export")
def export_dd_vendors(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
) -> StreamingResponse:
    """Exports tracked DD Vendors matching the current search filter using the shared modern
    two-tier Vendor Management Excel layout (with Full Documents listing file names only)."""
    entries = _dd_vendors_query(db, search).all()
    vendor_codes = {e.vendor_code for e in entries}
    masters = {
        m.vendor_code: m
        for m in db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code.in_(vendor_codes)).all()
    } if vendor_codes else {}
    pairs = [(e.vendor_code, masters.get(e.vendor_code), e) for e in entries]
    return _build_vendor_tracker_export_response(
        db,
        pairs=pairs,
        sheet_title="DD Vendors",
        banner_title="DD VENDORS — MASTER DETAILS, BANK STATUS & DOCUMENTS",
        filename="DD_Vendors_Details.xlsx",
        search=search,
    )


def _all_vendors_query(db: Session, search: str | None):
    query = db.query(VendorMasterEntry)
    if search and search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.filter(
            (VendorMasterEntry.vendor_code.ilike(pattern, escape="\\"))
            | (VendorMasterEntry.vendor_name.ilike(pattern, escape="\\"))
        )
    return query.order_by(VendorMasterEntry.vendor_name.asc())


def _attachment_names_map(
    db: Session,
    vendor_codes: set[str],
    tracker_entries_by_code: dict[str, VendorTrackerEntry | None],
) -> dict[str, list[str]]:
    """Lightweight variant of _attachments_map returning file_name strings only (no SAS signing)."""
    if not vendor_codes:
        return {}
    result: dict[str, list[str]] = {code: [] for code in vendor_codes}

    master_rows = (
        db.query(VendorMasterAttachment.vendor_code, VendorMasterAttachment.file_name)
        .filter(VendorMasterAttachment.vendor_code.in_(vendor_codes))
        .order_by(VendorMasterAttachment.downloaded_at.desc())
        .all()
    )
    for code, file_name in master_rows:
        if code in result and file_name:
            result[code].append(file_name)

    entry_id_to_code = {
        entry.id: code
        for code, entry in tracker_entries_by_code.items()
        if entry and entry.id
    }
    if entry_id_to_code:
        bank_rows = (
            db.query(VendorBankAttachment.vendor_tracker_entry_id, VendorBankAttachment.file_name)
            .filter(VendorBankAttachment.vendor_tracker_entry_id.in_(list(entry_id_to_code.keys())))
            .order_by(VendorBankAttachment.uploaded_at.desc())
            .all()
        )
        for entry_id, file_name in bank_rows:
            code = entry_id_to_code.get(entry_id)
            if code and code in result and file_name:
                result[code].append(file_name)
    return result


@router.get("/all", response_model=PaginatedResult[VendorTrackerEntryOut])
def list_all_vendors(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=1000),
) -> PaginatedResult[VendorTrackerEntryOut]:
    """Every vendor in the SmartPAL master, LEFT-joined to its vendor_tracker_entries row if one
    exists — the "All Vendors" tab. Rows without a tracker entry yet come back with id=None; every
    row action on the frontend calls ensure-tracking first to materialize one on demand (see
    VendorManagementTable.tsx). Driven by VendorMasterEntry, not VendorTrackerEntry, since the
    whole point of this tab is to show vendors that AREN'T tracked yet too."""
    query = _all_vendors_query(db, search)

    total = query.count()
    masters = query.offset((page - 1) * page_size).limit(page_size).all()
    vendor_codes = {m.vendor_code for m in masters}

    tracker_entries = {
        e.vendor_code: e
        for e in db.query(VendorTrackerEntry).filter(VendorTrackerEntry.vendor_code.in_(vendor_codes)).all()
    } if vendor_codes else {}
    bank_reps = _bank_rep_map(db, vendor_codes)
    attachments_map = _attachments_map(db, vendor_codes, tracker_entries)

    items = []
    for m in masters:
        rep, count = bank_reps.get(m.vendor_code, (None, 0))
        atts = attachments_map.get(m.vendor_code, [])
        items.append(_to_out(tracker_entries.get(m.vendor_code), m, rep, count, db, attachments=atts))
    return PaginatedResult[VendorTrackerEntryOut](items=items, total=total, page=page, page_size=page_size)


def _clean_inline(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())


def _clean_address(value: str | None) -> str:
    if not value:
        return ""
    parts = [" ".join(line.split()).rstrip(",").strip() for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return ", ".join(p for p in parts if p)


def _estimate_lines(value: object, col_width: float) -> int:
    if value is None:
        return 1
    text = str(value)
    if not text:
        return 1
    chars_per_line = max(8, int(col_width - 3))
    lines = 0
    for paragraph in text.split("\n"):
        lines += max(1, math.ceil(len(paragraph) / chars_per_line))
    return lines


def _build_vendor_tracker_export_response(
    db: Session,
    *,
    pairs: list[tuple[str, VendorMasterEntry | None, VendorTrackerEntry | None]],
    sheet_title: str,
    banner_title: str,
    filename: str,
    search: str | None,
) -> StreamingResponse:
    """Shared modern colored Excel builder for DD Vendors, All Vendors, and ANMS Vendors tabs."""
    vendor_codes = {code for code, _m, _e in pairs if code}
    tracker_entries = {code: entry for code, _m, entry in pairs if entry is not None}
    bank_reps = _bank_rep_map(db, vendor_codes)
    doc_names_map = _attachment_names_map(db, vendor_codes, tracker_entries)
    user_names = {
        u.id: (u.full_name or u.email)
        for u in db.query(User.id, User.full_name, User.email).all()
    }

    workbook = Workbook()
    ws = workbook.active
    ws.title = sheet_title
    ws.views.sheetView[0].showGridLines = True

    columns: list[tuple[str, float, Alignment, str, str]] = [
        ("S.No", 8, Alignment(horizontal="center", vertical="center"), "F8FAFC", "334155"),
        ("Vendor Code", 18, Alignment(horizontal="center", vertical="center"), "F8FAFC", "334155"),
        ("Vendor Name", 40, Alignment(horizontal="left", vertical="center", wrap_text=True), "F8FAFC", "334155"),
        ("Vendor Type", 15, Alignment(horizontal="center", vertical="center"), "F8FAFC", "334155"),
        ("Email", 34, Alignment(horizontal="left", vertical="center", wrap_text=True), "EFF6FF", "1E3A8A"),
        ("Mobile", 19, Alignment(horizontal="left", vertical="center"), "EFF6FF", "1E3A8A"),
        ("Address", 46, Alignment(horizontal="left", vertical="center", wrap_text=True), "EFF6FF", "1E3A8A"),
        ("City", 17, Alignment(horizontal="left", vertical="center", wrap_text=True), "EFF6FF", "1E3A8A"),
        ("State", 17, Alignment(horizontal="left", vertical="center", wrap_text=True), "EFF6FF", "1E3A8A"),
        ("Country", 17, Alignment(horizontal="left", vertical="center"), "EFF6FF", "1E3A8A"),
        ("DD Vendor", 12, Alignment(horizontal="center", vertical="center"), "F0FDFA", "0F766E"),
        ("Bank Details Status", 19, Alignment(horizontal="center", vertical="center"), "F0FDFA", "0F766E"),
        ("Missing Bank Fields", 30, Alignment(horizontal="left", vertical="center", wrap_text=True), "F0FDFA", "0F766E"),
        ("Beneficiary Name", 30, Alignment(horizontal="left", vertical="center", wrap_text=True), "F0FDFA", "0F766E"),
        ("Bank Name", 28, Alignment(horizontal="left", vertical="center", wrap_text=True), "F0FDFA", "0F766E"),
        ("Branch Name", 24, Alignment(horizontal="left", vertical="center", wrap_text=True), "F0FDFA", "0F766E"),
        ("Account Number", 21, Alignment(horizontal="left", vertical="center"), "F0FDFA", "0F766E"),
        ("IBAN", 23, Alignment(horizontal="left", vertical="center"), "F0FDFA", "0F766E"),
        ("Swift Code", 16, Alignment(horizontal="center", vertical="center"), "F0FDFA", "0F766E"),
        ("Verification Status", 18, Alignment(horizontal="center", vertical="center"), "ECFDF5", "047857"),
        ("Verified By", 22, Alignment(horizontal="left", vertical="center"), "ECFDF5", "047857"),
        ("Verified Date", 15, Alignment(horizontal="center", vertical="center"), "ECFDF5", "047857"),
        ("Docs Count", 12, Alignment(horizontal="center", vertical="center"), "F5F3FF", "5B21B6"),
        ("Full Documents", 56, Alignment(horizontal="left", vertical="center", wrap_text=True), "F5F3FF", "5B21B6"),
    ]
    total_cols = len(columns)

    thin_side = Side(style="thin", color="E2E8F0")
    group_sep_side = Side(style="thin", color="CBD5E1")
    row_bottom_side = Side(style="thin", color="CBD5E1")

    for col_idx, (_title, width, _al, _sub_bg, _sub_fg) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    status_labels = {
        BankDetailsStatus.MISSING.value: "Missing",
        BankDetailsStatus.REQUESTED.value: "Requested",
        BankDetailsStatus.RECEIVED.value: "Received",
        BankDetailsStatus.UPDATED.value: "Updated",
    }

    prepared_rows = []
    dd_count = 0
    complete_count = 0
    verified_count = 0
    with_docs_count = 0

    for idx, (code, master, entry) in enumerate(pairs, start=1):
        bank_row, _bank_count = bank_reps.get(code, (None, 0))
        pal_complete, _pal_missing, _pal_labels = _pal_bank_completeness(bank_row)

        if pal_complete:
            bank_status_label = "Complete"
            complete_count += 1
        else:
            raw_status = entry.bank_details_status if entry else BankDetailsStatus.MISSING.value
            bank_status_label = status_labels.get(raw_status, raw_status)

        is_dd = bool(entry and entry.is_dd_vendor)
        if is_dd:
            dd_count += 1
        verified = bool(entry and entry.bank_verification_completed)
        if verified:
            verified_count += 1

        verified_by = (
            _clean_inline(user_names.get(entry.bank_verification_completed_by, ""))
            if entry and entry.bank_verification_completed_by
            else ""
        )
        verified_at = (
            entry.bank_verification_completed_at.date()
            if entry and entry.bank_verification_completed_at
            else None
        )
        doc_names = [_clean_inline(n) for n in doc_names_map.get(code, []) if _clean_inline(n)]
        if doc_names:
            with_docs_count += 1
            full_docs_text = "\n".join(f"{i}. {name}" for i, name in enumerate(doc_names, start=1))
        else:
            full_docs_text = "—"

        clean_code = _clean_inline(code)
        prepared_rows.append((
            idx,
            bank_status_label,
            verified,
            len(doc_names),
            [
                idx,
                clean_code,
                _clean_inline(master.vendor_name if master else None) or clean_code,
                _clean_inline(master.vendor_type if master else None),
                _clean_inline(master.email if master else None),
                _clean_inline(master.phone_1 if master else None),
                _clean_address(master.address if master else None),
                _clean_inline(master.city if master else None),
                _clean_inline(master.state if master else None),
                _clean_inline(master.country if master else None),
                "Yes" if is_dd else "No",
                bank_status_label,
                "" if pal_complete else ", ".join(pal_missing),
                _clean_inline(bank_row.beneficiary_name) if bank_row else "",
                _clean_inline(bank_row.bank_name) if bank_row else "",
                _clean_inline(bank_row.branch_name) if bank_row else "",
                _clean_inline(bank_row.account_number) if bank_row else "",
                _clean_inline(bank_row.iban) if bank_row else "",
                _clean_inline(bank_row.swift_code) if bank_row else "",
                "Verified" if verified else "Not Verified",
                verified_by,
                verified_at,
                len(doc_names),
                full_docs_text,
            ],
        ))

    # Row 1: Modern Executive Title Banner
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    ws.row_dimensions[1].height = 34
    ws.cell(row=1, column=1, value=banner_title)
    for c in range(1, total_cols + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = PatternFill("solid", fgColor="0F4C81")
        cell.font = Font(name="Calibri", size=13.5, bold=True, color="FFFFFFFF")
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)

    # Row 2: Telemetry Summary Strip
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    ws.row_dimensions[2].height = 20
    q_note = f"   |   Filter: '{search.strip()}'" if search and search.strip() else ""
    subtitle = (
        f"Generated {datetime.now().strftime('%d %b %Y %H:%M')}   |   Total Vendors: {len(pairs)}   |   "
        f"DD Vendors: {dd_count}   |   Bank Complete: {complete_count}   |   Verified: {verified_count}   |   "
        f"With Documents: {with_docs_count}{q_note}"
    )
    ws.cell(row=2, column=1, value=subtitle)
    for c in range(1, total_cols + 1):
        cell = ws.cell(row=2, column=c)
        cell.fill = PatternFill("solid", fgColor="F1F5F9")
        cell.font = Font(name="Calibri", size=9.5, italic=True, color="FF475569")
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        cell.border = Border(bottom=group_sep_side)

    ws.row_dimensions[3].height = 6

    # Row 4: Colored Semantic Group Header Banners
    ws.row_dimensions[4].height = 24
    groups = [
        (1, 4, "IDENTITY", "1E293B", "475569"),
        (5, 10, "VENDOR DETAILS", "1E3A8A", "2563EB"),
        (11, 19, "BANK DETAILS STATUS & ACCOUNT INFO", "0F766E", "14B8A6"),
        (20, 22, "BANK VERIFICATION", "047857", "10B981"),
        (23, 24, "FULL DOCUMENTS", "5B21B6", "7C3AED"),
    ]
    for g_start, g_end, g_label, g_bg, g_accent in groups:
        ws.merge_cells(start_row=4, start_column=g_start, end_row=4, end_column=g_end)
        ws.cell(row=4, column=g_start, value=g_label)
        accent_side = Side(style="medium", color=g_accent)
        for c in range(g_start, g_end + 1):
            cell = ws.cell(row=4, column=c)
            cell.fill = PatternFill("solid", fgColor=g_bg)
            cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = Border(
                top=accent_side,
                bottom=accent_side,
                right=Side(style="thin", color="FFFFFF") if c == g_end else Side(style=None),
            )

    # Row 5: Pastel Sub-Headers with Accent Bottom Border
    ws.row_dimensions[5].height = 22
    group_end_cols = {4, 10, 19, 22, 24}
    sub_accents = {
        **{c: "334155" for c in range(1, 5)},
        **{c: "2563EB" for c in range(5, 11)},
        **{c: "14B8A6" for c in range(11, 20)},
        **{c: "10B981" for c in range(20, 23)},
        **{c: "7C3AED" for c in range(23, 25)},
    }
    for col_idx, (col_title, _width, _al, sub_bg, sub_fg) in enumerate(columns, start=1):
        c = ws.cell(row=5, column=col_idx, value=col_title)
        c.fill = PatternFill("solid", fgColor=sub_bg)
        c.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{sub_fg}")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(
            bottom=Side(style="medium", color=sub_accents[col_idx]),
            left=thin_side,
            right=group_sep_side if col_idx in group_end_cols else thin_side,
        )

    fill_white = PatternFill("solid", fgColor="FFFFFF")
    fill_zebra = PatternFill("solid", fgColor="F8FAFC")
    fill_ok = PatternFill("solid", fgColor="ECFDF5")
    fill_warn = PatternFill("solid", fgColor="FEF2F2")
    fill_info = PatternFill("solid", fgColor="EFF6FF")
    fill_docs_pill = PatternFill("solid", fgColor="F5F3FF")

    font_default = Font(name="Calibri", size=10, color="0F172A")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_ok = Font(name="Calibri", size=10, bold=True, color="047857")
    font_warn = Font(name="Calibri", size=10, bold=True, color="B91C1C")
    font_info = Font(name="Calibri", size=10, bold=True, color="1D4ED8")
    font_docs_cnt = Font(name="Calibri", size=10, bold=True, color="5B21B6")
    font_muted = Font(name="Calibri", size=10, color="94A3B8")

    # Data Rows (Row 6+)
    for row_offset, (idx, bank_status_label, verified, doc_cnt, row_values) in enumerate(prepared_rows):
        row_num = 6 + row_offset
        row_bg = fill_white if idx % 2 != 0 else fill_zebra

        max_lines = 1
        for col_idx, val in enumerate(row_values, start=1):
            if columns[col_idx - 1][2].wrap_text:
                max_lines = max(max_lines, _estimate_lines(val, columns[col_idx - 1][1]))
        ws.row_dimensions[row_num].height = min(405.0, max(24.0, max_lines * 14.5 + 8.0))

        for col_idx, val in enumerate(row_values, start=1):
            c = ws.cell(row=row_num, column=col_idx, value=val)
            c.alignment = columns[col_idx - 1][2]
            c.border = Border(
                left=thin_side,
                right=group_sep_side if col_idx in group_end_cols else thin_side,
                top=thin_side,
                bottom=row_bottom_side,
            )
            c.fill = row_bg
            c.font = font_bold if col_idx in (2, 3) else font_default

            if col_idx == 12:
                if bank_status_label in ("Complete", "Updated"):
                    c.fill = fill_ok
                    c.font = font_ok
                elif bank_status_label in ("Requested", "Received"):
                    c.fill = fill_info
                    c.font = font_info
                else:
                    c.fill = fill_warn
                    c.font = font_warn
            elif col_idx == 20:
                c.fill = fill_ok if verified else fill_warn
                c.font = font_ok if verified else font_warn
            elif col_idx == 22 and isinstance(val, date):
                c.number_format = "DD-MMM-YYYY"
            elif col_idx == 23:
                if doc_cnt > 0:
                    c.fill = fill_docs_pill
                    c.font = font_docs_cnt
                else:
                    c.font = font_muted
            elif col_idx == 24 and doc_cnt == 0:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = font_muted

    ws.freeze_panes = "A6"
    ws.auto_filter.ref = f"A5:{get_column_letter(total_cols)}{max(5, len(pairs) + 5)}"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/all/export")
def export_all_vendors(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
) -> StreamingResponse:
    """Exports every vendor matching the All Vendors search filter to Excel (with document file names only)."""
    masters = _all_vendors_query(db, search).all()
    vendor_codes = {m.vendor_code for m in masters}
    tracker_entries = {
        e.vendor_code: e
        for e in db.query(VendorTrackerEntry).filter(VendorTrackerEntry.vendor_code.in_(vendor_codes)).all()
    } if vendor_codes else {}
    pairs = [(m.vendor_code, m, tracker_entries.get(m.vendor_code)) for m in masters]
    return _build_vendor_tracker_export_response(
        db,
        pairs=pairs,
        sheet_title="All Vendors",
        banner_title="ALL VENDORS — MASTER DETAILS, BANK STATUS & DOCUMENTS",
        filename="All_Vendors_Details.xlsx",
        search=search,
    )


def _anms_vendors_query(db: Session, search: str | None):
    query = db.query(VendorMasterEntry).filter(
        (VendorMasterEntry.vendor_code.ilike("%ANMS%"))
        | (VendorMasterEntry.vendor_code.ilike("%AMNS%"))
        | (VendorMasterEntry.vendor_name.ilike("%ANMS%"))
        | (VendorMasterEntry.vendor_name.ilike("%AMNS%"))
    )
    if search and search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.filter(
            (VendorMasterEntry.vendor_code.ilike(pattern, escape="\\"))
            | (VendorMasterEntry.vendor_name.ilike(pattern, escape="\\"))
        )
    return query.order_by(VendorMasterEntry.vendor_name.asc())


@router.get("/anms", response_model=PaginatedResult[VendorTrackerEntryOut])
def list_anms_vendors(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=1000),
) -> PaginatedResult[VendorTrackerEntryOut]:
    """Every vendor in the SmartPAL master matching ANMS / AMNS in vendor_name or vendor_code,
    LEFT-joined to its vendor_tracker_entries row if one exists — the "ANMS Vendor" tab."""
    query = _anms_vendors_query(db, search)

    total = query.count()
    masters = query.offset((page - 1) * page_size).limit(page_size).all()
    vendor_codes = {m.vendor_code for m in masters}

    tracker_entries = {
        e.vendor_code: e
        for e in db.query(VendorTrackerEntry).filter(VendorTrackerEntry.vendor_code.in_(vendor_codes)).all()
    } if vendor_codes else {}
    bank_reps = _bank_rep_map(db, vendor_codes)
    attachments_map = _attachments_map(db, vendor_codes, tracker_entries)

    items = []
    for m in masters:
        rep, count = bank_reps.get(m.vendor_code, (None, 0))
        atts = attachments_map.get(m.vendor_code, [])
        items.append(_to_out(tracker_entries.get(m.vendor_code), m, rep, count, db, attachments=atts))
    return PaginatedResult[VendorTrackerEntryOut](items=items, total=total, page=page, page_size=page_size)


@router.get("/anms/export")
def export_anms_vendors(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
) -> StreamingResponse:
    """Exports AMNS/ANMS fleet vendors matching the current search filter using the shared
    modern two-tier Vendor Management Excel layout (with Full Documents listing file names only)."""
    masters = _anms_vendors_query(db, search).all()
    vendor_codes = {m.vendor_code for m in masters}
    tracker_entries = {
        e.vendor_code: e
        for e in db.query(VendorTrackerEntry).filter(VendorTrackerEntry.vendor_code.in_(vendor_codes)).all()
    } if vendor_codes else {}
    pairs = [(m.vendor_code, m, tracker_entries.get(m.vendor_code)) for m in masters]
    return _build_vendor_tracker_export_response(
        db,
        pairs=pairs,
        sheet_title="ANMS Vendors",
        banner_title="ANMS VENDORS — MASTER DETAILS, BANK STATUS & DOCUMENTS",
        filename="ANMS_Vendors_Details.xlsx",
        search=search,
    )


def _normalize_vendor_name(name: str | None) -> str:
    return (name or "").strip().casefold()


def _vendor_contact_number(master: VendorMasterEntry) -> str | None:
    """Best available contact number for the Active/Inactive Vendors tab's Contact column —
    phone_1, falling back to phone_2, then to the first Vendor Contacts sub-grid entry with a
    mobile or tel on file (see detail_scraper.py's _scrape_contacts for those exact keys). All of
    phone_1/phone_2/contacts are detail-scrape-only columns (null/empty until a vendor is actually
    added to the tracker and its on-demand detail scrape runs), so this is often None for a vendor
    that's only ever appeared in the nightly list scrape."""
    if master.phone_1:
        return master.phone_1
    if master.phone_2:
        return master.phone_2
    for contact in master.contacts or []:
        number = contact.get("mobile") or contact.get("tel")
        if number:
            return number
    return None


def _compute_vendor_activity(
    db: Session,
    search: str | None,
    status_filter: str | None,
    sort_by: str,
    sort_dir: str,
) -> list[VendorActivityOut]:
    """Shared by the paginated list endpoint and the unpaginated Excel export — every vendor in
    the SmartPAL master, with PO-placement activity computed live from po_entries (see
    VendorActivityOut's own docstring on the name-matching caveat: po_entries has no reliable
    vendor_code to join against), filtered and sorted but NOT yet paginated.

    Computed in Python rather than SQL-side filtering/sorting — at this scale (~1,100 vendors, a
    few thousand PO rows) a single pass over both tables is simpler and plenty fast, and keeps the
    is_active/total_pos/latest_po/vessel_breakdown fields (none of which are real columns)
    available to filter and sort on uniformly."""
    po_rows = (
        db.query(PoEntry.vendor, PoEntry.po_no, PoEntry.created_date, PoEntry.vessel_name)
        .filter(PoEntry.vendor.isnot(None))
        .all()
    )

    # normalized vendor name -> aggregate state
    activity: dict[str, dict] = {}
    for vendor, po_no, created_date, vessel_name in po_rows:
        key = _normalize_vendor_name(vendor)
        if not key:
            continue
        state = activity.setdefault(key, {"total_pos": 0, "latest_po_no": None, "latest_po_date": None, "vessel_counts": {}})
        state["total_pos"] += 1
        if vessel_name:
            state["vessel_counts"][vessel_name] = state["vessel_counts"].get(vessel_name, 0) + 1
        # Latest PO = most recent created_date seen; a null created_date never overrides an
        # already-found real date, but can still win if nothing else has a date at all.
        if state["latest_po_date"] is None or (created_date is not None and created_date > state["latest_po_date"]):
            state["latest_po_date"] = created_date
            state["latest_po_no"] = po_no

    masters_query = db.query(VendorMasterEntry)
    if search and search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        masters_query = masters_query.filter(
            (VendorMasterEntry.vendor_code.ilike(pattern, escape="\\"))
            | (VendorMasterEntry.vendor_name.ilike(pattern, escape="\\"))
        )

    items: list[VendorActivityOut] = []
    for m in masters_query.all():
        state = activity.get(_normalize_vendor_name(m.vendor_name))
        is_active = state is not None and state["total_pos"] > 0
        vessel_breakdown = (
            sorted(
                [VendorVesselBreakdownOut(vessel_name=v, po_count=c) for v, c in state["vessel_counts"].items()],
                key=lambda vb: vb.po_count,
                reverse=True,
            )
            if state
            else []
        )
        items.append(
            VendorActivityOut(
                vendor_code=m.vendor_code,
                vendor_name=m.vendor_name,
                vendor_type=m.vendor_type,
                email=m.email,
                contact_number=_vendor_contact_number(m),
                city=m.city,
                country=m.country,
                currency=m.currency,
                is_active=is_active,
                total_pos=state["total_pos"] if state else 0,
                latest_po_no=state["latest_po_no"] if state else None,
                latest_po_date=state["latest_po_date"] if state else None,
                vessel_breakdown=vessel_breakdown,
            )
        )

    if status_filter == "active":
        items = [i for i in items if i.is_active]
    elif status_filter == "inactive":
        items = [i for i in items if not i.is_active]

    reverse = sort_dir == "desc"
    if sort_by == "vendor_name":
        items.sort(key=lambda i: (i.vendor_name or "").lower(), reverse=reverse)
    elif sort_by == "latest_po_date":
        items.sort(key=lambda i: i.latest_po_date or date.min, reverse=reverse)
    else:
        items.sort(key=lambda i: i.total_pos, reverse=reverse)

    return items


@router.get("/activity", response_model=PaginatedResult[VendorActivityOut])
def get_vendor_activity(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status", pattern="^(active|inactive)$"),
    sort_by: str = Query(default="total_pos", pattern="^(vendor_name|total_pos|latest_po_date)$"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=1000),
) -> PaginatedResult[VendorActivityOut]:
    items = _compute_vendor_activity(db, search, status_filter, sort_by, sort_dir)
    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start : start + page_size]
    return PaginatedResult[VendorActivityOut](items=page_items, total=total, page=page, page_size=page_size)


@router.get("/activity/export")
def export_vendor_activity(
    db: Session = Depends(get_db),
    search: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status", pattern="^(active|inactive)$"),
    sort_by: str = Query(default="total_pos", pattern="^(vendor_name|total_pos|latest_po_date)$"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
) -> StreamingResponse:
    """Exports every vendor matching the current Active/Inactive Vendors filters/sort using the
    modern two-tier colored Excel layout and clean numbered Vessel-wise Breakup."""
    items = _compute_vendor_activity(db, search, status_filter, sort_by, sort_dir)

    workbook = Workbook()
    ws = workbook.active
    ws.title = "Active-Inactive Vendors"
    ws.views.sheetView[0].showGridLines = True

    columns: list[tuple[str, float, Alignment, str, str]] = [
        ("S.No", 8, Alignment(horizontal="center", vertical="center"), "F8FAFC", "334155"),
        ("Vendor Code", 18, Alignment(horizontal="center", vertical="center"), "F8FAFC", "334155"),
        ("Vendor Name", 40, Alignment(horizontal="left", vertical="center", wrap_text=True), "F8FAFC", "334155"),
        ("Vendor Type", 15, Alignment(horizontal="center", vertical="center"), "F8FAFC", "334155"),
        ("Email", 34, Alignment(horizontal="left", vertical="center", wrap_text=True), "EFF6FF", "1E3A8A"),
        ("Contact", 19, Alignment(horizontal="left", vertical="center"), "EFF6FF", "1E3A8A"),
        ("City", 17, Alignment(horizontal="left", vertical="center", wrap_text=True), "EFF6FF", "1E3A8A"),
        ("Country", 17, Alignment(horizontal="left", vertical="center"), "EFF6FF", "1E3A8A"),
        ("Currency", 12, Alignment(horizontal="center", vertical="center"), "EFF6FF", "1E3A8A"),
        ("Status", 14, Alignment(horizontal="center", vertical="center"), "ECFDF5", "047857"),
        ("Total POs", 13, Alignment(horizontal="center", vertical="center"), "ECFDF5", "047857"),
        ("Latest PO No", 22, Alignment(horizontal="center", vertical="center"), "ECFDF5", "047857"),
        ("Latest PO Date", 16, Alignment(horizontal="center", vertical="center"), "ECFDF5", "047857"),
        ("Vessels", 11, Alignment(horizontal="center", vertical="center"), "F5F3FF", "5B21B6"),
        ("Vessel-wise Breakup", 46, Alignment(horizontal="left", vertical="center", wrap_text=True), "F5F3FF", "5B21B6"),
    ]
    total_cols = len(columns)

    thin_side = Side(style="thin", color="E2E8F0")
    group_sep_side = Side(style="thin", color="CBD5E1")
    row_bottom_side = Side(style="thin", color="CBD5E1")

    for col_idx, (_title, width, _al, _sub_bg, _sub_fg) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    active_count = sum(1 for i in items if i.is_active)
    inactive_count = len(items) - active_count
    total_po_sum = sum(i.total_pos for i in items)

    # Row 1: Title Banner
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    ws.row_dimensions[1].height = 34
    ws.cell(row=1, column=1, value="ACTIVE / INACTIVE VENDORS — PO ACTIVITY & VESSEL BREAKUP")
    for c in range(1, total_cols + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = PatternFill("solid", fgColor="0F4C81")
        cell.font = Font(name="Calibri", size=13.5, bold=True, color="FFFFFFFF")
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)

    # Row 2: Telemetry Strip
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    ws.row_dimensions[2].height = 20
    filter_parts = []
    if status_filter:
        filter_parts.append(f"Status: {status_filter.title()}")
    if search and search.strip():
        filter_parts.append(f"Search: '{search.strip()}'")
    f_note = f"   |   {' · '.join(filter_parts)}" if filter_parts else ""
    subtitle = (
        f"Generated {datetime.now().strftime('%d %b %Y %H:%M')}   |   Total Vendors: {len(items)}   |   "
        f"Active: {active_count}   |   Inactive: {inactive_count}   |   Total POs: {total_po_sum}{f_note}"
    )
    ws.cell(row=2, column=1, value=subtitle)
    for c in range(1, total_cols + 1):
        cell = ws.cell(row=2, column=c)
        cell.fill = PatternFill("solid", fgColor="F1F5F9")
        cell.font = Font(name="Calibri", size=9.5, italic=True, color="FF475569")
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        cell.border = Border(bottom=group_sep_side)

    ws.row_dimensions[3].height = 6

    # Row 4: Colored Group Headers
    ws.row_dimensions[4].height = 24
    groups = [
        (1, 4, "IDENTITY", "1E293B", "475569"),
        (5, 9, "CONTACT & LOCATION", "1E3A8A", "2563EB"),
        (10, 13, "PO ACTIVITY SUMMARY", "047857", "10B981"),
        (14, 15, "VESSEL-WISE BREAKUP", "5B21B6", "7C3AED"),
    ]
    for g_start, g_end, g_label, g_bg, g_accent in groups:
        ws.merge_cells(start_row=4, start_column=g_start, end_row=4, end_column=g_end)
        ws.cell(row=4, column=g_start, value=g_label)
        accent_side = Side(style="medium", color=g_accent)
        for c in range(g_start, g_end + 1):
            cell = ws.cell(row=4, column=c)
            cell.fill = PatternFill("solid", fgColor=g_bg)
            cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = Border(
                top=accent_side,
                bottom=accent_side,
                right=Side(style="thin", color="FFFFFF") if c == g_end else Side(style=None),
            )

    # Row 5: Pastel Sub-Headers
    ws.row_dimensions[5].height = 22
    group_end_cols = {4, 9, 13, 15}
    sub_accents = {
        **{c: "334155" for c in range(1, 5)},
        **{c: "2563EB" for c in range(5, 10)},
        **{c: "10B981" for c in range(10, 14)},
        **{c: "7C3AED" for c in range(14, 16)},
    }
    for col_idx, (col_title, _width, _al, sub_bg, sub_fg) in enumerate(columns, start=1):
        c = ws.cell(row=5, column=col_idx, value=col_title)
        c.fill = PatternFill("solid", fgColor=sub_bg)
        c.font = Font(name="Calibri", size=9.5, bold=True, color=f"FF{sub_fg}")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(
            bottom=Side(style="medium", color=sub_accents[col_idx]),
            left=thin_side,
            right=group_sep_side if col_idx in group_end_cols else thin_side,
        )

    fill_white = PatternFill("solid", fgColor="FFFFFF")
    fill_zebra = PatternFill("solid", fgColor="F8FAFC")
    fill_active = PatternFill("solid", fgColor="ECFDF5")
    fill_inactive = PatternFill("solid", fgColor="F1F5F9")
    fill_vessel_pill = PatternFill("solid", fgColor="F5F3FF")

    font_default = Font(name="Calibri", size=10, color="0F172A")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_active = Font(name="Calibri", size=10, bold=True, color="047857")
    font_inactive = Font(name="Calibri", size=10, bold=True, color="64748B")
    font_po = Font(name="Calibri", size=10, bold=True, color="1D4ED8")
    font_vessel_cnt = Font(name="Calibri", size=10, bold=True, color="5B21B6")
    font_muted = Font(name="Calibri", size=10, color="94A3B8")

    for idx, item in enumerate(items, start=1):
        row_num = 5 + idx
        row_bg = fill_white if idx % 2 != 0 else fill_zebra
        latest_po_date = (
            item.latest_po_date.replace(tzinfo=None)
            if isinstance(item.latest_po_date, datetime)
            else item.latest_po_date
        )
        if item.vessel_breakdown:
            vessel_breakup = "\n".join(
                f"{vi}. {_clean_inline(vb.vessel_name)} ({vb.po_count})"
                for vi, vb in enumerate(item.vessel_breakdown, start=1)
            )
        else:
            vessel_breakup = "—"

        row_values = [
            idx,
            _clean_inline(item.vendor_code),
            _clean_inline(item.vendor_name) or _clean_inline(item.vendor_code),
            _clean_inline(item.vendor_type),
            _clean_inline(item.email),
            _clean_inline(item.contact_number),
            _clean_inline(item.city),
            _clean_inline(item.country),
            _clean_inline(item.currency),
            "Active" if item.is_active else "Inactive",
            item.total_pos,
            _clean_inline(item.latest_po_no),
            latest_po_date,
            len(item.vessel_breakdown),
            vessel_breakup,
        ]

        max_lines = 1
        for col_idx, val in enumerate(row_values, start=1):
            if columns[col_idx - 1][2].wrap_text:
                max_lines = max(max_lines, _estimate_lines(val, columns[col_idx - 1][1]))
        ws.row_dimensions[row_num].height = min(405.0, max(24.0, max_lines * 14.5 + 8.0))

        for col_idx, val in enumerate(row_values, start=1):
            c = ws.cell(row=row_num, column=col_idx, value=val)
            c.alignment = columns[col_idx - 1][2]
            c.border = Border(
                left=thin_side,
                right=group_sep_side if col_idx in group_end_cols else thin_side,
                top=thin_side,
                bottom=row_bottom_side,
            )
            c.fill = row_bg
            c.font = font_bold if col_idx in (2, 3) else font_default

            if col_idx == 10:
                c.fill = fill_active if item.is_active else fill_inactive
                c.font = font_active if item.is_active else font_inactive
            elif col_idx == 11:
                c.font = font_po if item.total_pos > 0 else font_muted
                c.number_format = "#,##0"
            elif col_idx == 13 and isinstance(val, (date, datetime)):
                c.number_format = "DD-MMM-YYYY"
            elif col_idx == 14:
                if item.vessel_breakdown:
                    c.fill = fill_vessel_pill
                    c.font = font_vessel_cnt
                else:
                    c.font = font_muted
            elif col_idx == 15 and not item.vessel_breakdown:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = font_muted

    ws.freeze_panes = "A6"
    ws.auto_filter.ref = f"A5:{get_column_letter(total_cols)}{max(5, len(items) + 5)}"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=Active_Inactive_Vendors.xlsx"},
    )


@router.post("/by-vendor-code/{vendor_code}/ensure-tracking", response_model=VendorTrackerEntryOut)
def ensure_vendor_tracking(
    vendor_code: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> VendorTrackerEntryOut:
    """Get-or-create the vendor_tracker_entries row for vendor_code, WITHOUT changing is_dd_vendor
    — called by every row action on an id-less "All Vendors" tab row before the actual action, so
    it has a real id to act on. Defaults is_dd_vendor=False; only "+ Add DD Vendor" (create_
    vendor_tracker_entry, below) ever sets it True."""
    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == vendor_code).first()
    if not master:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor not found in SmartPAL vendor master")

    entry, was_created = _get_or_create_tracker_entry(db, vendor_code, current_user)
    if was_created:
        # See refresh_vendor_tracker_entry below for why this is cleared before scheduling.
        master.detail_scraped_at = None
        db.commit()
        background_tasks.add_task(scrape_vendor_detail, vendor_code)

    bank_row, bank_count = _bank_rep_row(db, vendor_code)
    return _to_out(entry, master, bank_row, bank_count, db)


def _latest_bulk_scrape_run(db: Session) -> VendorDetailBulkScrapeRun | None:
    return db.query(VendorDetailBulkScrapeRun).order_by(VendorDetailBulkScrapeRun.started_at.desc()).first()


def _bulk_scrape_run_out(db: Session, run: VendorDetailBulkScrapeRun) -> VendorDetailBulkScrapeRunOut:
    return VendorDetailBulkScrapeRunOut(
        id=run.id,
        status=run.status,
        mode=run.mode,
        total=run.total,
        completed=run.completed,
        succeeded=run.succeeded,
        failed=run.failed,
        current_vendor_code=run.current_vendor_code,
        started_at=run.started_at,
        started_by_name=_actor_name(db, run.started_by),
        finished_at=run.finished_at,
    )


@router.get("/all/bulk-refresh/status", response_model=VendorDetailBulkScrapeRunOut | None)
def get_bulk_scrape_status(db: Session = Depends(get_db)) -> VendorDetailBulkScrapeRunOut | None:
    """Most recent "Scrape All Vendor Details" run (All Vendors tab), or None if one's never been
    started — polled by the frontend while a run is in progress."""
    run = _latest_bulk_scrape_run(db)
    return _bulk_scrape_run_out(db, run) if run else None


@router.post("/all/bulk-refresh", response_model=VendorDetailBulkScrapeRunOut)
def start_bulk_scrape(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
    force: bool = Query(
        default=False,
        description="If true, re-scrapes every vendor, including ones already detail-scraped before "
        "(not just never-scraped ones) — for picking up SmartPAL changes made after a vendor's first scrape.",
    ),
) -> VendorDetailBulkScrapeRunOut:
    """Starts a background job detail-scraping vendors (see run_bulk_detail_scrape) — one at a
    time, realistically 1-3+ hours for "gaps" mode on the fleet's first run, and considerably
    longer for "force" mode since it re-scrapes everyone rather than just the gaps. 409s if one's
    already running rather than letting two pile up (SmartPAL only tolerates one logged-in session
    at a time for this scraper)."""
    existing = _latest_bulk_scrape_run(db)
    if existing and existing.status == "running":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A bulk scrape is already running.")

    query = db.query(VendorMasterEntry)
    if not force:
        query = query.filter(VendorMasterEntry.detail_scraped_at.is_(None))
    total = query.count()
    run = VendorDetailBulkScrapeRun(
        status="completed" if total == 0 else "running",
        mode="force" if force else "gaps",
        total=total,
        started_by=current_user.id,
        finished_at=datetime.now() if total == 0 else None,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    if total > 0:
        background_tasks.add_task(run_bulk_detail_scrape, run.id, force)

    return _bulk_scrape_run_out(db, run)


@router.get("/vendor-options", response_model=list[VendorMasterLookupResult])
def list_vendor_options(db: Session = Depends(get_db)) -> list[VendorMasterLookupResult]:
    """Full vendor-master list for the "Add DD Vendor" picker — fetched once and filtered
    client-side (see frontend/src/components/vendormanagement/VendorManagementPage.tsx), since
    ~1,098 short rows is trivial to substring-filter in the browser and SearchableSelect has no
    live-backend-search support today."""
    rows = db.query(VendorMasterEntry).order_by(VendorMasterEntry.vendor_name.asc()).all()
    return [
        VendorMasterLookupResult(
            vendor_code=r.vendor_code, vendor_name=r.vendor_name, vendor_type=r.vendor_type,
            email=r.email, currency=r.currency, city=r.city, country=r.country, state=r.state,
        )
        for r in rows
    ]


@router.get("/{entry_id}/detail", response_model=VendorTrackerEntryDetailOut)
def get_vendor_tracker_entry_detail(entry_id: uuid.UUID, db: Session = Depends(get_db)) -> VendorTrackerEntryDetailOut:
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    bank_rows = db.query(VendorBankDetail).filter(VendorBankDetail.vendor_code == entry.vendor_code).all()
    return VendorTrackerEntryDetailOut(
        contacts=(master.contacts if master else []) or [],
        bank_details=[VendorBankDetailOut.model_validate(r) for r in bank_rows],
    )


@router.post("", response_model=VendorTrackerEntryOut, status_code=status.HTTP_201_CREATED)
def create_vendor_tracker_entry(
    payload: VendorTrackerEntryCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> VendorTrackerEntryOut:
    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == payload.vendor_code).first()
    if not master:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor not found in SmartPAL vendor master")

    # Idempotent "+ Add DD Vendor": a row may already exist with is_dd_vendor=False (lazily created
    # by an action taken on this vendor from the All Vendors tab, see ensure_vendor_tracking above)
    # — promote it instead of 409ing, since from the user's perspective they're just now
    # classifying an already-tracked vendor as DD, not creating a duplicate.
    entry, was_created = _get_or_create_tracker_entry(db, payload.vendor_code, current_user)
    if not entry.is_dd_vendor:
        entry.is_dd_vendor = True
        entry.updated_by = current_user.id
        db.commit()
        db.refresh(entry)

    if was_created:
        # See refresh_vendor_tracker_entry below for why this is cleared before scheduling.
        master.detail_scraped_at = None
        db.commit()
        background_tasks.add_task(scrape_vendor_detail, payload.vendor_code)

    bank_row, bank_count = _bank_rep_row(db, payload.vendor_code)
    return _to_out(entry, master, bank_row, bank_count, db)


@router.post("/{entry_id}/refresh", response_model=VendorTrackerEntryOut)
def refresh_vendor_tracker_entry(
    entry_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> VendorTrackerEntryOut:
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    # Clear BEFORE scheduling the background scrape (not after it finishes) — detail_scrape_pending
    # is computed as `not master.detail_scraped_at`, so clearing it here is what makes the
    # response below (and the frontend's refetchInterval polling, which only re-engages while any
    # row is pending) immediately reflect "refreshing" instead of silently showing stale data until
    # a manual page reload. Fixed 2026-11-04 — see plan.
    if master:
        master.detail_scraped_at = None
        db.commit()

    background_tasks.add_task(scrape_vendor_detail, entry.vendor_code)

    bank_row, bank_count = _bank_rep_row(db, entry.vendor_code)
    return _to_out(entry, master, bank_row, bank_count, db)


@router.get("/{entry_id}/bank-request-preview", response_model=VendorBankRequestPreview)
def get_bank_request_preview(entry_id: uuid.UUID, db: Session = Depends(get_db)) -> VendorBankRequestPreview:
    """Drafted subject/body for the "Send Bank Details Request" preview modal — the user can edit
    both before actually sending (see send_bank_request)."""
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    if not master or not master.email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This vendor has no email address on file in SmartPAL.",
        )

    bank_row, _ = _bank_rep_row(db, entry.vendor_code)
    _, pal_missing, _pal_labels = _pal_bank_completeness(bank_row)
    subject, body = bank_details_request_email(vendor_name=master.vendor_name or entry.vendor_code, missing_fields=pal_missing)
    return VendorBankRequestPreview(to_email=master.email, cc_emails=[*ALWAYS_CC, VENDOR_MANAGEMENT_DEFAULT_CC], subject=subject, body=body)


@router.post("/{entry_id}/send-bank-request", response_model=VendorTrackerEntryOut)
def send_bank_request(
    entry_id: uuid.UUID,
    payload: VendorBankRequestSend,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> VendorTrackerEntryOut:
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    if not master:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This vendor was not found in SmartPAL.")

    err = validate_recipient_emails(payload.to + payload.cc)
    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

    from_mailbox = payload.from_mailbox.strip().lower()
    sender_name = BANK_REQUEST_SENDERS.get(from_mailbox)
    if not sender_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown sender mailbox.")

    try:
        send_mail(payload.to, payload.subject, payload.body, from_mailbox=from_mailbox, cc_emails=payload.cc)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Failed to send email: {e}") from e

    if entry.bank_details_status == BankDetailsStatus.MISSING.value:
        entry.bank_details_status = BankDetailsStatus.REQUESTED.value
    entry.bank_request_sent_at = datetime.now()
    entry.bank_request_sent_by = current_user.id
    entry.updated_by = current_user.id

    write_audit_log(
        db,
        entity_type=AuditEntityType.VENDOR_TRACKER_ENTRY,
        entity_id=entry.id,
        action=AuditAction.SENT_BANK_REQUEST,
        changed_by=current_user.id,
        summary=f"{current_user.full_name} sent a bank details request to {master.vendor_name or entry.vendor_code} ({', '.join(payload.to)}) from {sender_name}",
    )
    db.commit()
    db.refresh(entry)

    bank_row, bank_count = _bank_rep_row(db, entry.vendor_code)
    return _to_out(entry, master, bank_row, bank_count, db)


@router.get("/{entry_id}/verification-reminder-preview", response_model=VendorVerificationReminderPreview)
def get_verification_reminder_preview(entry_id: uuid.UUID, db: Session = Depends(get_db)) -> VendorVerificationReminderPreview:
    """Drafted subject/body for the "Send Verification Reminder" preview modal. Only meaningful
    once SmartPAL's bank row is complete — matches the frontend's disabled-button gate, enforced
    again here since this is also where the recipient/body actually get built."""
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    bank_row, _ = _bank_rep_row(db, entry.vendor_code)
    pal_complete, pal_missing, _pal_labels = _pal_bank_completeness(bank_row)
    if not pal_complete:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"All mandatory bank fields must be present in SmartPAL first (missing: {', '.join(pal_missing)}).",
        )

    subject, body = verification_reminder_email(
        vendor_name=master.vendor_name if master else entry.vendor_code,
        bank_row=bank_row,
        vendor_email=master.email if master else None,
        vendor_phone=master.phone_1 if master else None,
        vendor_address=master.address if master else None,
    )
    return VendorVerificationReminderPreview(
        to_email=VERIFICATION_REMINDER_DEFAULT_TO, cc_emails=[VENDOR_MANAGEMENT_DEFAULT_CC], subject=subject, body=body
    )


@router.post("/{entry_id}/send-verification-reminder", response_model=VendorTrackerEntryOut)
def send_verification_reminder(
    entry_id: uuid.UUID,
    payload: VendorVerificationReminderSend,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> VendorTrackerEntryOut:
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    bank_row, _ = _bank_rep_row(db, entry.vendor_code)
    pal_complete, pal_missing, _pal_labels = _pal_bank_completeness(bank_row)
    if not pal_complete:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"All mandatory bank fields must be present in SmartPAL first (missing: {', '.join(pal_missing)}).",
        )

    err = validate_recipient_emails(payload.to + payload.cc)
    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)

    try:
        # Sends "as" the logged-in user, not a fixed shared mailbox — confirmed 2026-11-05: unlike
        # send_bank_request (which deliberately offers a fixed choice of 2 authorized senders), the
        # verification reminder should read as coming from whoever on the Purchase team actually
        # reviewed and sent it, not always DEFAULT_FROM_MAILBOX (sunilkumar.s@ozellar.com). Mail.Send
        # is an application permission, so sending "as" any real tenant mailbox works the same way
        # the PI reminder senders already do for a vessel's assigned TA.
        send_mail(payload.to, payload.subject, payload.body, from_mailbox=current_user.email, cc_emails=payload.cc)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Failed to send email: {e}") from e

    write_audit_log(
        db,
        entity_type=AuditEntityType.VENDOR_TRACKER_ENTRY,
        entity_id=entry.id,
        action=AuditAction.SENT_VERIFICATION_REMINDER,
        changed_by=current_user.id,
        summary=f"{current_user.full_name} sent a bank verification reminder for {master.vendor_name if master else entry.vendor_code} to {', '.join(payload.to)}",
    )
    db.commit()
    db.refresh(entry)

    bank_count = _bank_rep_row(db, entry.vendor_code)[1]
    return _to_out(entry, master, bank_row, bank_count, db)


@router.post("/{entry_id}/mark-bank-received", response_model=VendorTrackerEntryOut)
def mark_bank_received(
    entry_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> VendorTrackerEntryOut:
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    entry.bank_details_status = BankDetailsStatus.RECEIVED.value
    entry.bank_details_received_at = datetime.now()
    entry.bank_details_received_by = current_user.id
    entry.updated_by = current_user.id
    db.commit()
    db.refresh(entry)

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    bank_row, bank_count = _bank_rep_row(db, entry.vendor_code)
    return _to_out(entry, master, bank_row, bank_count, db)


@router.post("/{entry_id}/mark-verification-completed", response_model=VendorTrackerEntryOut)
def mark_verification_completed(
    entry_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(_writers),
) -> VendorTrackerEntryOut:
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")

    # Gated on SmartPAL's OWN bank row having all 6 mandatory fields — not on our manually-keyed
    # Verified Bank Fields — per the Bank Verification column's design: it's confirming what's on
    # file in PAL, so it can't be enabled until PAL itself is complete.
    bank_row, _ = _bank_rep_row(db, entry.vendor_code)
    pal_complete, pal_missing, _pal_labels = _pal_bank_completeness(bank_row)
    if not pal_complete:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"All mandatory bank fields must be present in SmartPAL first (missing: {', '.join(pal_missing)}).",
        )

    # Mandatory supporting attachment (confirmed 2026-11-04) — the frontend's
    # VendorVerificationCompleteModal requires picking a file before it will even call this
    # endpoint, but this check is the real enforcement: it holds even if something else ever calls
    # this endpoint directly.
    attachment_count = (
        db.query(VendorBankAttachment).filter(VendorBankAttachment.vendor_tracker_entry_id == entry.id).count()
    )
    if attachment_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload a bank attachment before marking verification complete.",
        )

    entry.bank_verification_completed = True
    entry.bank_verification_completed_at = datetime.now()
    entry.bank_verification_completed_by = current_user.id
    entry.updated_by = current_user.id
    db.commit()
    db.refresh(entry)

    master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == entry.vendor_code).first()
    bank_row, bank_count = _bank_rep_row(db, entry.vendor_code)
    return _to_out(entry, master, bank_row, bank_count, db)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_vendor_tracker_entry(
    entry_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: User = Depends(_writers),
) -> None:
    entry = db.get(VendorTrackerEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor tracker entry not found")
    db.delete(entry)
    db.commit()
