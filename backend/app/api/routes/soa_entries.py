import email
import io
import re
from email import policy as email_policy
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import escape as html_escape

import openpyxl
from openpyxl.styles import Alignment, Font
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.deps import require_module_access, require_roles
from app.core.enums import UserRole
from app.db.session import get_db
from app.models.invoice_mail_entry import InvoiceMailEntry
from app.models.local_invoice_entry import LocalInvoiceEntry
from app.models.pir_entry import PirEntry
from app.models.smartpal_invoice_entry import SmartpalInvoiceEntry
from app.models.user import User
from app.models.vessel import Vessel
from app.schemas.common import PaginatedResult
from app.schemas.soa_entry import (
    PaymentStatusCheckResult,
    SoaKpisOut,
    SoaLineItemOut,
    SoaManualUploadResult,
    SoaRematchResult,
    SoaVendorMailPreview,
    SoaVendorMailSendRequest,
    SoaVendorMailSendResult,
)
from app.services import vessel_owners
from app.services.pi_reminder_mailer import send_mail, validate_recipient_emails
from app.services.pir_vessel_matcher import normalize_vessel_name
from app.services.soa_scraper.ingest import create_or_supersede_soa_document
from app.services.soa_scraper.line_item_extractor import ExtractedLineItem, extract_line_items
from app.services.soa_scraper.matching import build_match_sources, match_invoice, rematch_all_current_line_items
from app.services.soa_scraper.normalize import normalize_invoice_number
from app.services.soa_scraper.table_extraction import extract_all_tables, pdf_tables, xlsx_tables
from app.services.vendor_mapping_importer import normalize_vendor_name

router = APIRouter(prefix="/soa-entries", tags=["soa-entries"])

# Only CURRENT soa_documents ever feed this view — a superseded SOA's line items exist purely
# for audit history (see SoaDocument docstring) and are never shown/matched going forward.
_BASE_QUERY = """
    FROM soa_line_items sli
    JOIN soa_documents sd ON sd.id = sli.soa_document_id AND sd.is_current = TRUE
    LEFT JOIN vessels v ON v.id = sli.vessel_id
"""

_SORTABLE_COLUMNS = {
    "invoiceNumber": "sli.invoice_number",
    "invoiceDate": "sli.invoice_date",
    "amount": "sli.amount",
    "vendorName": "sd.vendor_name_raw",
    "vesselName": "COALESCE(v.name, sli.vessel_name_raw)",
    "matchSource": "sli.match_source",
    "soaReceivedAt": "sd.received_at",
}


def _fill_vessel_from_match(out: list[dict], db: Session) -> None:
    """Fills vessel_name on rows whose SOA never named a vessel of its own (vessel_id and
    vessel_name_raw both blank — confirmed live, e.g. Vina's export has no vessel column at all)
    but DID find a match, from that matched entry's own vessel field — the invoice is tied to a
    real vessel there even though the vendor's own SOA line didn't say which one. Never overwrites
    a vessel the SOA itself named; purely fills in rows that would otherwise show "—"."""
    unknown_rows = [
        row for row in out
        if not row.get("vessel_name") and not row.get("vessel_name_raw")
        and row.get("match_source") != "NONE" and row.get("matched_entry_id")
    ]
    if not unknown_rows:
        return

    vessel_id_to_name = {v_id: name for v_id, name in db.execute(select(Vessel.id, Vessel.name)).all()}

    ids_by_source: dict[str, set] = {}
    for row in unknown_rows:
        ids_by_source.setdefault(row["match_source"], set()).add(row["matched_entry_id"])

    fallback_name_by_id: dict[tuple[str, object], str | None] = {}

    if ids_by_source.get("SMARTPAL"):
        for entry in db.execute(
            select(SmartpalInvoiceEntry).where(SmartpalInvoiceEntry.id.in_(ids_by_source["SMARTPAL"]))
        ).scalars():
            fallback_name_by_id[("SMARTPAL", entry.id)] = entry.vessel_name

    if ids_by_source.get("PIR"):
        for entry in db.execute(select(PirEntry).where(PirEntry.id.in_(ids_by_source["PIR"]))).scalars():
            name = vessel_id_to_name.get(entry.assigned_vessel_id) if entry.assigned_vessel_id else None
            fallback_name_by_id[("PIR", entry.id)] = name or entry.vessel_name

    if ids_by_source.get("INVOICE_MAIL"):
        for entry in db.execute(
            select(InvoiceMailEntry).where(InvoiceMailEntry.id.in_(ids_by_source["INVOICE_MAIL"]))
        ).scalars():
            name = vessel_id_to_name.get(entry.vessel_id) if entry.vessel_id else None
            fallback_name_by_id[("INVOICE_MAIL", entry.id)] = name or entry.vessel_name_raw

    if ids_by_source.get("LOCAL_INVOICE"):
        for entry in db.execute(
            select(LocalInvoiceEntry).where(LocalInvoiceEntry.id.in_(ids_by_source["LOCAL_INVOICE"]))
        ).scalars():
            name = vessel_id_to_name.get(entry.vessel_id) if entry.vessel_id else None
            fallback_name_by_id[("LOCAL_INVOICE", entry.id)] = name or entry.vessel_name

    for row in unknown_rows:
        fallback_name = fallback_name_by_id.get((row["match_source"], row["matched_entry_id"]))
        if fallback_name:
            row["vessel_name"] = fallback_name


def _attach_action_details(rows: list, db: Session) -> list[dict]:
    """Enriches each SOA line item row with who needs to act next right now (or who disputed it),
    reusing the exact TSI/TA ownership rules api/routes/pending_items.py applies to its Invoice
    stage (see app/services/vessel_owners.py) so the SOA vendor detail modal never disagrees with
    Pending Items about whose turn it is. A PIR match always goes to Preeti, who clears every PIR
    regardless of vessel (confirmed with the user — not a per-vessel TSI/TA handoff like SmartPAL).
    An INVOICE_MAIL/NONE match, or a vessel with no known TSI/TA in-charge, leaves these fields
    null."""
    out = [dict(row) for row in rows]
    _fill_vessel_from_match(out, db)

    smartpal_ids = {
        row["matched_entry_id"] for row in out if row["match_source"] == "SMARTPAL" and row["matched_entry_id"]
    }
    entries_by_id: dict = {}
    if smartpal_ids:
        for entry in db.execute(select(SmartpalInvoiceEntry).where(SmartpalInvoiceEntry.id.in_(smartpal_ids))).scalars():
            entries_by_id[entry.id] = entry

    owners_map = vessel_owners.load_vessel_owners(db)

    for row in out:
        row["action_owner_role"] = None
        row["action_owner_name"] = None
        row["disputed_by"] = None
        row["disputed_at"] = None
        row["disputed_remarks"] = None

        if row["match_source"] == "PIR":
            row["action_owner_role"] = "PIR"
            row["action_owner_name"] = "Preeti"
            continue

        entry = entries_by_id.get(row["matched_entry_id"]) if row["match_source"] == "SMARTPAL" else None
        if entry is None:
            continue

        vessel_name = row["vessel_name"] or row["vessel_name_raw"]
        status = (entry.status or "").strip()

        if status == "Disputed":
            row["action_owner_role"] = "DISPUTED"
            row["disputed_by"] = entry.disputed_by
            row["disputed_at"] = entry.disputed_at
            row["disputed_remarks"] = entry.disputed_remarks
        elif status.lower().startswith("pending"):
            owner_role, owner_name = vessel_owners.owner_from_map(owners_map, vessel_name, "TA")
            if owner_name:
                row["action_owner_role"] = owner_role
                row["action_owner_name"] = owner_name
        elif status == "Finally Approved":
            row["action_owner_role"] = "COMPLETED"
        elif status == "Approved":
            # Same AMNS last-actioned-by check as pending_items.py's Invoice stage — an "Approved"
            # AMNS invoice isn't necessarily with the vessel's TSI yet (see
            # SmartpalInvoiceEntry.last_actioned_by docstring).
            vessel_upper = (vessel_name or "").strip().upper()
            if vessel_upper in vessel_owners.AMNS_VESSEL_NAMES_UPPER:
                info = owners_map.get(vessel_upper)
                if info and info.tsi_name and vessel_owners.matches_actor(info.ta_name, info.ta_email, entry.last_actioned_by):
                    row["action_owner_role"] = "TSI"
                    row["action_owner_name"] = info.tsi_name
                else:
                    row["action_owner_role"] = "AMNS_INTERNAL"
            else:
                owner_role, owner_name = vessel_owners.owner_from_map(owners_map, vessel_name, "TSI")
                if owner_name:
                    row["action_owner_role"] = owner_role
                    row["action_owner_name"] = owner_name
        # else: Rejected/Cancelled/other SmartPAL status — no actionable owner, leave null.

    return out


def _build_where_clause(search: str | None, match_source: str | None, vessel_id: str | None) -> tuple[str, dict]:
    where_clauses = []
    params: dict = {}

    if search:
        where_clauses.append(
            "(sli.invoice_number ILIKE :search OR sd.vendor_name_raw ILIKE :search "
            "OR sli.vessel_name_raw ILIKE :search OR v.name ILIKE :search)"
        )
        params["search"] = f"%{search}%"
    if match_source and match_source != "ALL":
        where_clauses.append("sli.match_source = :match_source")
        params["match_source"] = match_source
    if vessel_id:
        where_clauses.append("sli.vessel_id = :vessel_id")
        params["vessel_id"] = vessel_id

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    return where_sql, params


@router.get("", response_model=PaginatedResult[SoaLineItemOut])
def list_soa_entries(
    db: Session = Depends(get_db),
    _: User = Depends(require_module_access("soa")),
    search: str | None = Query(default=None),
    match_source: str | None = Query(default=None, description="SMARTPAL | PIR | INVOICE_MAIL | LOCAL_INVOICE | NONE | ALL"),
    vessel_id: str | None = Query(default=None),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    # Upper bound matches PIRPage's FETCH_ALL_PAGE_SIZE convention — no per-row UI pagination on
    # this page yet, so the frontend fetches everything matching the current filter in one call.
    page_size: int = Query(default=50, ge=1, le=5000),
) -> dict:
    where_sql, params = _build_where_clause(search, match_source, vessel_id)

    total = db.execute(text(f"SELECT count(*) {_BASE_QUERY} {where_sql}"), params).scalar_one()

    if sort_by and sort_by in _SORTABLE_COLUMNS:
        order_sql = f"ORDER BY {_SORTABLE_COLUMNS[sort_by]} {sort_dir.upper()} NULLS LAST, sd.received_at DESC"
    else:
        order_sql = "ORDER BY sd.received_at DESC, sli.invoice_number"

    params["limit"] = page_size
    params["offset"] = (page - 1) * page_size
    rows = db.execute(
        text(
            f"""
            SELECT sli.*, v.name AS vessel_name,
                   sd.vendor_name_raw, sd.sender_email, sd.sender_domain, sd.canonical_domain, sd.has_attachment,
                   sd.subject AS soa_subject, sd.received_at AS soa_received_at
            {_BASE_QUERY} {where_sql} {order_sql} LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).mappings().all()

    return {"items": _attach_action_details(rows, db), "total": total, "page": page, "page_size": page_size}


@router.get("/kpis", response_model=SoaKpisOut)
def get_soa_kpis(db: Session = Depends(get_db), _: User = Depends(require_module_access("soa"))) -> dict:
    rows = db.execute(
        text(
            f"""
            SELECT sli.match_source, sli.remaining_amount, sli.amount, sli.currency, sd.canonical_domain
            {_BASE_QUERY}
            """
        )
    ).all()

    source_counts = Counter(row.match_source for row in rows)
    outstanding_by_currency: dict[str, Decimal] = {}
    vendors: set[str] = set()

    for row in rows:
        vendors.add(row.canonical_domain)
        amount = row.remaining_amount if row.remaining_amount is not None else row.amount
        if amount is not None:
            currency = row.currency or "—"
            outstanding_by_currency[currency] = outstanding_by_currency.get(currency, Decimal(0)) + amount

    return {
        "total_line_items": len(rows),
        "total_vendors": len(vendors),
        "by_match_source": {
            "smartpal": source_counts.get("SMARTPAL", 0),
            "pir": source_counts.get("PIR", 0),
            "invoice_mail": source_counts.get("INVOICE_MAIL", 0),
            "local_invoice": source_counts.get("LOCAL_INVOICE", 0),
            "none_": source_counts.get("NONE", 0),
        },
        "needs_triage_count": source_counts.get("NONE", 0),
        "total_outstanding_by_currency": outstanding_by_currency,
    }


@router.post("/rematch", response_model=SoaRematchResult)
def rematch_soa_entries(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN, UserRole.EDITOR)),
    __: User = Depends(require_module_access("soa")),
) -> dict:
    """Re-runs matching against the current state of smartpal_invoice_entries/pir_entries/
    invoice_mail_entries without waiting for the next mail poll — a line item's match can change
    even when no new SOA has arrived (e.g. an invoice moves from Pending to Finally Approved in
    SmartPAL). Not audit-logged: this recomputes derived fields, it isn't a user editing a
    specific record (same stance as pi_entries' days_since_payment auto-refresh)."""
    count = rematch_all_current_line_items(db)
    return {"matched_count": count}


def _parse_eml(data: bytes) -> tuple[str, list[dict]]:
    """Parses a raw .eml file (an email saved from Outlook/Gmail as "Save As > .eml", or dragged
    straight out of a mail client) into the same (body_html, attachments) shape extract_all_tables
    already expects from a live Graph fetch — most vendor SOAs live in the email BODY itself, not
    an attachment (confirmed live across this module's own vendor audits), so this covers the
    common case the PDF/Excel-only upload path above can't: a user who downloaded the one mail the
    poller missed/misparsed and wants to feed it through the exact same table extraction by hand."""
    msg = email.message_from_bytes(data, policy=email_policy.default)

    body_html = ""
    html_part = msg.get_body(preferencelist=("html",))
    if html_part is not None:
        body_html = html_part.get_content()

    attachments: list[dict] = []
    for part in msg.iter_attachments():
        try:
            content = part.get_content()
        except Exception:
            continue
        if isinstance(content, str):
            content = content.encode("utf-8", errors="ignore")
        elif not isinstance(content, (bytes, bytearray)):
            continue
        attachments.append(
            {
                "name": part.get_filename() or "",
                "content_type": part.get_content_type(),
                "bytes": bytes(content),
            }
        )

    return body_html, attachments


@router.post("/manual-upload", response_model=SoaManualUploadResult)
async def manual_upload_soa(
    file: UploadFile,
    vendor_name: str = Form(...),
    canonical_domain: str = Form(..., description="Vendor identity key — pick an existing vendor's canonicalDomain, or a short lowercase slug for a brand-new vendor"),
    received_at: str | None = Form(default=None, description="ISO datetime; defaults to now"),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN, UserRole.EDITOR)),
    __: User = Depends(require_module_access("soa")),
) -> dict:
    """Lets a user manually attach an SOA document (PDF/Excel) that the mail poller never fetched
    or failed to extract from — runs it through the exact same deterministic table-extraction +
    supersede-then-insert pipeline as ingest_soa_mailbox (see create_or_supersede_soa_document),
    so the result is indistinguishable from an auto-ingested SOA. canonical_domain identifies
    which vendor this supersedes — the frontend offers a picker over existing vendors' own
    canonicalDomain (so re-uploading for a known vendor correctly supersedes its current SOA)
    plus a free-text fallback for a brand-new vendor with no SOA on file yet."""
    filename = (file.filename or "").lower()
    content_type = file.content_type or ""
    if filename.endswith(".pdf") or content_type == "application/pdf":
        tables = pdf_tables(await file.read())
    elif filename.endswith((".xlsx", ".xlsm")) or "spreadsheetml" in content_type:
        tables = xlsx_tables(await file.read())
    elif filename.endswith(".eml") or content_type == "message/rfc822":
        body_html, eml_attachments = _parse_eml(await file.read())
        tables = extract_all_tables(body_html, eml_attachments)
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload a PDF, Excel (.xlsx/.xlsm), or .eml file",
        )

    # No early "no table found" rejection here — a vendor format with no drawn table gridlines at
    # all (a borderless, whitespace-aligned export — confirmed live: Hempel's SAP-style statement)
    # is the SAME "deterministic parsing couldn't make sense of this layout" case ingest_soa_mailbox
    # already handles by falling through to the UNPARSED-... placeholder below, not a dead-end
    # error with no record created at all.
    vessel_cache = {
        normalize_vessel_name(name): str(vessel_id)
        for vessel_id, name in db.execute(select(Vessel.id, Vessel.name)).all()
    }
    items = extract_line_items(tables, list(vessel_cache.keys()), canonical_domain=canonical_domain.strip().lower())
    unparsed = not items
    if unparsed:
        # Same "don't silently drop it" fallback as ingest_soa_mailbox — surfaces in the "Needs
        # Triage" tab instead of looking like the upload did nothing.
        items = [
            ExtractedLineItem(
                invoice_number=f"UNPARSED-{file.filename or 'manual-upload'}"[:60],
                invoice_date=None,
                amount=None,
                remaining_amount=None,
                currency=None,
                vessel_name=None,
            )
        ]

    canonical_domain = canonical_domain.strip().lower()
    if not canonical_domain:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please select or enter a vendor")

    parsed_received_at = datetime.now(timezone.utc)
    if received_at:
        try:
            parsed_received_at = datetime.fromisoformat(received_at)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid received_at date")

    doc = create_or_supersede_soa_document(
        db,
        vessel_cache=vessel_cache,
        tables=tables,
        items=items,
        sender_email=f"manual-upload@{canonical_domain}",
        sender_name=vendor_name,
        sender_domain=canonical_domain,
        canonical_domain=canonical_domain,
        vendor_name_raw=vendor_name,
        subject=f"Manually uploaded: {file.filename}",
        received_at=parsed_received_at,
        mailbox="manual-upload",
        has_attachment=True,
    )
    db.commit()
    rematch_all_current_line_items(db)

    return {"soa_document_id": doc.id, "line_item_count": len(items), "unparsed": unparsed}


# Expected header row of the daily SAP "Payment Status" export (an already-paid-invoices dump,
# NOT a vendor SOA) — a fixed, known schema (unlike a vendor's own SOA layout), so this reads it
# directly by column name rather than through the deterministic table/header-keyword extractor.
_PAYMENT_STATUS_REQUIRED_COLUMNS = {"doc_ref", "vendor_name", "doc_date", "doc_curr", "amount_doc_curr"}


def _parse_payment_status_workbook(data: bytes) -> list[dict]:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    ws = wb.worksheets[0]
    rows_iter = ws.iter_rows(values_only=True)
    header = [str(c).strip().lower() if c is not None else "" for c in next(rows_iter)]
    col_index = {name: i for i, name in enumerate(header) if name}

    missing = _PAYMENT_STATUS_REQUIRED_COLUMNS - col_index.keys()
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"This doesn't look like a Payment Status export — missing column(s): {', '.join(sorted(missing))}",
        )

    def cell(row: tuple, name: str):
        idx = col_index.get(name)
        return row[idx] if idx is not None and idx < len(row) else None

    parsed = []
    for row in rows_iter:
        if not any(row):
            continue
        doc_ref = cell(row, "doc_ref")
        if not doc_ref:
            continue
        doc_date = cell(row, "doc_date")
        parsed.append(
            {
                "doc_ref": str(doc_ref).strip(),
                "vendor_name": str(cell(row, "vendor_name") or "").strip() or None,
                "amount": cell(row, "amount_doc_curr"),
                "currency": str(cell(row, "doc_curr") or "").strip().upper() or None,
                "doc_date": doc_date.date() if hasattr(doc_date, "date") else doc_date,
            }
        )
    return parsed


def _as_decimal(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


@router.post("/payment-status-check", response_model=PaymentStatusCheckResult)
async def check_payment_status(
    file: UploadFile,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN, UserRole.EDITOR)),
    __: User = Depends(require_module_access("soa")),
) -> dict:
    """Cross-checks the daily SAP "Payment Status" export (invoices already paid, per Finance) —
    NOT a vendor SOA — against our own records (SmartPAL, PIR, invoice-mail, Local Invoice
    Approval, and PI Tracker), so a payment Finance made with nothing on our side surfaces for
    follow-up. doc_ref is used as the invoice number (confirmed with the user — not a SAP-internal
    id in this export's convention);
    when that doesn't match anything exactly, the same vendor+amount+date fallback match.py already
    uses for SOA line items applies here too. Purely a report: nothing is persisted."""
    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please upload an .xlsx file")

    parsed_rows = _parse_payment_status_workbook(await file.read())

    exact_sources, fallback_sources = build_match_sources(db, include_pi_entries=True)

    found_count = 0
    out_rows = []
    for row in parsed_rows:
        amount = _as_decimal(row["amount"])
        candidate_vendor_names = {normalize_vendor_name(row["vendor_name"])} if row["vendor_name"] else set()
        source, label, _entry = match_invoice(
            normalize_invoice_number(row["doc_ref"]),
            exact_sources,
            fallback_sources,
            candidate_vendor_names,
            amount,
            row["currency"],
            row["doc_date"],
        )
        found = source != "NONE"
        found_count += int(found)
        out_rows.append(
            {
                "doc_ref": row["doc_ref"],
                "vendor_name": row["vendor_name"],
                "amount": amount,
                "currency": row["currency"],
                "doc_date": row["doc_date"],
                "found": found,
                "match_source": source,
                "match_status_label": label,
            }
        )

    return {
        "rows": out_rows,
        "total_rows": len(out_rows),
        "found_count": found_count,
        "not_found_count": len(out_rows) - found_count,
    }


# --- Per-vendor download/email of the current SOA line items (SoaVendorDetailModal) -------------
#
# Same data SoaVendorDetailModal already renders for one vendor — offered here as a downloadable
# workbook and as an email a user can send to whoever needs to action it ("Please process the
# below..."), following the same preview-then-send pattern as Pending Items' summary email
# (preview-summary-email/send-summary-email in pending_items.py).


def _fetch_vendor_current_line_items(db: Session, canonical_domain: str) -> list:
    rows = db.execute(
        text(
            f"""
            SELECT sli.*, v.name AS vessel_name,
                   sd.vendor_name_raw, sd.sender_email, sd.sender_domain, sd.canonical_domain, sd.has_attachment,
                   sd.subject AS soa_subject, sd.received_at AS soa_received_at
            {_BASE_QUERY}
            WHERE sd.canonical_domain = :canonical_domain
            ORDER BY sli.invoice_number
            """
        ),
        {"canonical_domain": canonical_domain},
    ).mappings().all()
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No current SOA found for this vendor")
    return _attach_action_details(rows, db)


def _vendor_label(rows: list) -> str:
    return rows[0]["vendor_name_raw"] or rows[0]["canonical_domain"]


def _action_detail_text(row: dict) -> str:
    """Plain-text rendering of action_owner_role/_name/disputed_* for the Excel export and the
    mail body — mirrors what SoaVendorDetailModal shows in its own "Action / Dispute" column."""
    role = row.get("action_owner_role")
    if role == "DISPUTED":
        who = row.get("disputed_by") or "Unknown"
        remarks = row.get("disputed_remarks")
        return f"Disputed by {who}" + (f" — {remarks}" if remarks else "")
    if role in ("TSI", "TA"):
        name = row.get("action_owner_name") or "—"
        return f"Pending with {vessel_owners.ROLE_DISPLAY_NAMES[role]} ({name})"
    if role == "PIR":
        name = row.get("action_owner_name") or "—"
        return f"Pending with PIR ({name})"
    if role == "AMNS_INTERNAL":
        return "With AMNS internal approver"
    if role == "COMPLETED":
        return "Completed"
    return "—"


def _vendor_attachment_filename(vendor_label: str) -> str:
    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in vendor_label).strip() or "Vendor"
    return f"SOA_{safe.replace(' ', '_')}_{datetime.now().strftime('%Y%m%d')}.xlsx"


def _build_vendor_line_items_workbook(vendor_label: str, rows: list):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SOA Line Items"[:31]

    headers = ["Invoice No.", "Vessel", "Invoice Date", "Amount", "Remaining", "Currency", "Match Status", "Action / Dispute"]
    ws.append([f"SOA Line Items — {vendor_label}"])
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    ws.cell(row=1, column=1).font = Font(bold=True, size=13, color="1E3A5F")
    ws.append([])
    ws.append(headers)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = openpyxl.styles.PatternFill("solid", fgColor="1E3A5F")
        cell.alignment = Alignment(horizontal="center")

    for row in rows:
        match_status = row["match_status_label"] or row["match_source"]
        ws.append(
            [
                row["invoice_number"],
                row["vessel_name"] or row["vessel_name_raw"] or "—",
                row["invoice_date"].isoformat() if row["invoice_date"] else "—",
                float(row["amount"]) if row["amount"] is not None else None,
                float(row["remaining_amount"]) if row["remaining_amount"] is not None else None,
                row["currency"] or "—",
                match_status,
                _action_detail_text(row),
            ]
        )

    for col, width in zip("ABCDEFGH", [22, 20, 14, 14, 14, 10, 22, 32]):
        ws.column_dimensions[col].width = width

    return wb


def _default_vendor_mail_body(vendor_label: str) -> str:
    return (
        "Dear Team,\n\n"
        f"Please process the below Statement of Account line items for {vendor_label}."
    )


def _format_soa_custom_body_html(custom_body: str | None) -> str:
    if not custom_body or not custom_body.strip():
        return ""
    raw_paragraphs = re.split(r"\r?\n\s*\r?\n", custom_body.strip())
    paragraphs: list[str] = []
    for raw_para in raw_paragraphs:
        lines = [html_escape(line, quote=True) for line in raw_para.splitlines() if line.strip()]
        if lines:
            paragraphs.append("<br>".join(lines))
    return "\n".join(
        f'      <p style="margin:0 0 {12 if idx == len(paragraphs) - 1 else 10}px 0;">{p}</p>'
        for idx, p in enumerate(paragraphs)
    )


def _build_vendor_line_items_html(vendor_label: str, rows: list, custom_body: str | None = None) -> str:
    row_html = "".join(
        f"""
        <tr>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;font-weight:600;">{html_escape(str(r['invoice_number']))}</td>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;">{html_escape(str(r['vessel_name'] or r['vessel_name_raw'] or '—'))}</td>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;">{html_escape(r['invoice_date'].isoformat() if r['invoice_date'] else '—')}</td>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;text-align:right;">{html_escape(f"{r['amount']:,.2f}" if r['amount'] is not None else '—')}</td>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;text-align:right;">{html_escape(f"{r['remaining_amount']:,.2f}" if r['remaining_amount'] is not None else '—')}</td>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;">{html_escape(r['currency'] or '—')}</td>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;">{html_escape(str(r['match_status_label'] or r['match_source']))}</td>
          <td style="padding:8px 12px;border:1px solid #E2E8F0;">{html_escape(_action_detail_text(r))}</td>
        </tr>
        """
        for r in rows
    )

    if custom_body is None:
        intro_html = (
            "      <p>Dear Team,</p>\n"
            f"      <p>Please process the below Statement of Account line items for <strong>{html_escape(vendor_label)}</strong>.</p>"
        )
    else:
        intro_html = _format_soa_custom_body_html(custom_body)

    return f"""
    <div style="font-family:Arial,Helvetica,sans-serif;color:#1E293B;">
      <!-- SOA_BODY_START -->
{intro_html}
      <!-- SOA_BODY_END -->
      <table style="border-collapse:collapse;margin-top:12px;width:100%;">
        <thead>
          <tr style="background:#1E3A5F;color:#FFFFFF;">
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:left;">Invoice No.</th>
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:left;">Vessel</th>
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:left;">Invoice Date</th>
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:right;">Amount</th>
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:right;">Remaining</th>
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:left;">Currency</th>
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:left;">Match Status</th>
            <th style="padding:8px 12px;border:1px solid #1E3A5F;text-align:left;">Action / Dispute</th>
          </tr>
        </thead>
        <tbody>
          {row_html}
        </tbody>
      </table>
      <p style="margin-top:16px;color:#64748B;font-size:12px;">
        The full workbook is attached for reference. This is an automated export from the SOA Tracker.
      </p>
    </div>
    """


@router.get("/vendor/{canonical_domain}/export")
def export_vendor_line_items(
    canonical_domain: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_module_access("soa")),
):
    rows = _fetch_vendor_current_line_items(db, canonical_domain)
    vendor_label = _vendor_label(rows)
    wb = _build_vendor_line_items_workbook(vendor_label, rows)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = _vendor_attachment_filename(vendor_label)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/vendor/{canonical_domain}/mail-preview", response_model=SoaVendorMailPreview)
def preview_vendor_mail(
    canonical_domain: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_module_access("soa")),
) -> dict:
    rows = _fetch_vendor_current_line_items(db, canonical_domain)
    vendor_label = _vendor_label(rows)

    return {
        "vendor_label": vendor_label,
        "subject": f"SOA Line Items — {vendor_label}",
        "body": _default_vendor_mail_body(vendor_label),
        # Sends "as" the logged-in user (confirmed with the user 2026-12-03), not a shared
        # service mailbox — same pattern vendor_management.py's bank-request-reply send already
        # uses (current_user.email), relying on Mail.Send being an application permission that
        # lets this app send as any real mailbox in the tenant (see pi_reminder_mailer.py).
        "from_mailbox": current_user.email,
        "default_to_emails": [],
        "default_cc_emails": [],
        "attachment_filename": _vendor_attachment_filename(vendor_label),
        "items_count": len(rows),
        "html_body": _build_vendor_line_items_html(vendor_label, rows),
    }


@router.post("/vendor/{canonical_domain}/mail-send", response_model=SoaVendorMailSendResult)
def send_vendor_mail(
    canonical_domain: str,
    payload: SoaVendorMailSendRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.EDITOR)),
    __: User = Depends(require_module_access("soa")),
) -> dict:
    rows = _fetch_vendor_current_line_items(db, canonical_domain)
    vendor_label = _vendor_label(rows)

    recipients = sorted({e.strip() for e in payload.to_emails if e and e.strip()})
    cc_recipients = sorted({e.strip() for e in payload.cc_emails if e and e.strip()})
    if not recipients:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please provide at least one recipient.")

    error = validate_recipient_emails(recipients + cc_recipients)
    if error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error)

    wb = _build_vendor_line_items_workbook(vendor_label, rows)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    attachment_filename = _vendor_attachment_filename(vendor_label)
    subject = payload.subject.strip() or f"SOA Line Items — {vendor_label}"
    # Sends "as" the logged-in user, not a shared service mailbox — see mail-preview above.
    from_mailbox = current_user.email

    try:
        send_mail(
            to_emails=recipients,
            subject=subject,
            html_body=_build_vendor_line_items_html(vendor_label, rows, custom_body=payload.body),
            from_mailbox=from_mailbox,
            cc_emails=cc_recipients,
            attachments=[
                {
                    "name": attachment_filename,
                    "contentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "contentBytes": buf.getvalue(),
                }
            ],
        )
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Failed to send email: {e}") from e

    return {
        "sent": True,
        "recipients": recipients,
        "cc_recipients": cc_recipients,
        "subject": subject,
        "from_mailbox": from_mailbox,
        "attachment_filename": attachment_filename,
        "items_count": len(rows),
    }
