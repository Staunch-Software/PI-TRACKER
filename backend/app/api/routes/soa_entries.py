import io
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import openpyxl
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status

from app.api.deps import require_module_access, require_roles
from app.core.enums import UserRole
from app.db.session import get_db
from app.models.user import User
from app.models.vessel import Vessel
from app.schemas.common import PaginatedResult
from app.schemas.soa_entry import (
    PaymentStatusCheckResult,
    SoaKpisOut,
    SoaLineItemOut,
    SoaManualUploadResult,
    SoaRematchResult,
)
from app.services.pir_vessel_matcher import normalize_vessel_name
from app.services.soa_scraper.ingest import create_or_supersede_soa_document
from app.services.soa_scraper.line_item_extractor import ExtractedLineItem, extract_line_items
from app.services.soa_scraper.matching import build_match_sources, match_invoice, rematch_all_current_line_items
from app.services.soa_scraper.normalize import normalize_invoice_number
from app.services.soa_scraper.table_extraction import pdf_tables, xlsx_tables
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
    match_source: str | None = Query(default=None, description="SMARTPAL | PIR | INVOICE_MAIL | NONE | ALL"),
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

    return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size}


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
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload a PDF or Excel (.xlsx/.xlsm) file",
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
    items = extract_line_items(tables, list(vessel_cache.keys()))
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
    NOT a vendor SOA — against our own records (SmartPAL, PIR, invoice-mail, and PI Tracker), so a
    payment Finance made with nothing on our side surfaces for follow-up. doc_ref is used as the
    invoice number (confirmed with the user — not a SAP-internal id in this export's convention);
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
