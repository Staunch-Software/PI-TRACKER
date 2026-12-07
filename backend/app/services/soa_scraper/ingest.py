# ===========================================================================
# backend/app/services/soa_scraper/ingest.py
#
# Main SOA/invoice-mail ingestion pipeline: poll the configured mailboxes via Microsoft Graph
# (ms_graph_client.py), extract structured line items deterministically (table_extraction.py +
# line_item_extractor.py — no LLM), and persist. Run as a standalone script (see __main__),
# scheduled via pi_tracker_soa_ingest.timer (see deploy/).
#
# Versioning: when a new SOA arrives from a vendor (identified by sender_domain — see
# soa_document.py docstring) that already has a current SOA, the previous one is soft-deleted
# (is_current = False) rather than replaced/deleted, before the new one is inserted as current.
# ===========================================================================
import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.invoice_mail_entry import InvoiceMailEntry
from app.models.soa_document import SoaDocument
from app.models.soa_line_item import SoaLineItem
from app.models.soa_vendor_domain_alias import SoaVendorDomainAlias
from app.models.vessel import Vessel
from app.services.pir_vessel_matcher import normalize_vessel_name
from app.services.soa_scraper.document_text import extract_original_external_sender
from app.services.soa_scraper.line_item_extractor import ExtractedLineItem, extract_line_items
from app.services.soa_scraper.ms_graph_client import GraphMessage, MsGraphClient
from app.services.soa_scraper.normalize import extract_domain, normalize_invoice_number, parse_iso_date
from app.services.soa_scraper.subject_filter import looks_like_invoice_subject, looks_like_soa_subject
from app.services.soa_scraper.table_extraction import Table, extract_all_tables

log = logging.getLogger(__name__)


def create_or_supersede_soa_document(
    db: Session,
    *,
    vessel_cache: dict[str, str],
    tables: list[Table],
    items: list[ExtractedLineItem],
    sender_email: str,
    sender_name: str | None,
    sender_domain: str,
    canonical_domain: str,
    vendor_name_raw: str | None,
    subject: str | None,
    received_at: datetime,
    mailbox: str,
    has_attachment: bool,
    graph_message_id: str | None = None,
    internet_message_id: str | None = None,
) -> SoaDocument:
    """Shared by the scheduled mail poll (ingest_soa_mailbox below) and the manual-upload endpoint
    (api/routes/soa_entries.py) — both need the identical supersede-then-insert-document-and-
    line-items sequence so a manually-uploaded SOA ends up indistinguishable from one the poller
    fetched itself. graph_message_id/internet_message_id are NOT NULL+unique on SoaDocument but
    have no real Graph message behind a manual upload, so a fresh uuid4 is generated for each when
    omitted."""
    # Soft-delete the vendor's previous current SOA, keyed on canonical_domain — not raw
    # sender_domain — so an aliased vendor (see SoaVendorDomainAlias docstring) correctly
    # supersedes across its different sending domains instead of appearing as two vendors.
    db.execute(
        SoaDocument.__table__.update()
        .where(SoaDocument.canonical_domain == canonical_domain, SoaDocument.is_current.is_(True))
        .values(is_current=False)
    )

    doc = SoaDocument(
        graph_message_id=graph_message_id or str(uuid.uuid4()),
        internet_message_id=internet_message_id or str(uuid.uuid4()),
        mailbox=mailbox,
        sender_email=sender_email,
        sender_name=sender_name,
        sender_domain=sender_domain,
        canonical_domain=canonical_domain,
        vendor_name_raw=vendor_name_raw,
        subject=subject,
        received_at=received_at,
        is_current=True,
        has_attachment=has_attachment,
        raw_tables_json=[
            {"rows": t.rows, "context_text": t.context_text, "source": t.source} for t in tables
        ],
    )
    db.add(doc)
    db.flush()  # populate doc.id for the line items below

    for item in items:
        vessel_id = _resolve_vessel_id(db, item.vessel_name, vessel_cache)
        db.add(
            SoaLineItem(
                soa_document_id=doc.id,
                invoice_number=item.invoice_number,
                invoice_number_normalized=normalize_invoice_number(item.invoice_number),
                invoice_date=parse_iso_date(item.invoice_date),
                amount=item.amount,
                remaining_amount=item.remaining_amount,
                currency=item.currency,
                vessel_name_raw=item.vessel_name,
                vessel_id=vessel_id,
                raw_json={
                    "invoice_number": item.invoice_number,
                    "invoice_date": item.invoice_date,
                    "amount": item.amount,
                    "remaining_amount": item.remaining_amount,
                    "currency": item.currency,
                    "vessel_name": item.vessel_name,
                    "unparsed": item.invoice_number.startswith("UNPARSED-"),
                },
            )
        )

    return doc


def _resolve_vessel_id(db: Session, vessel_name: str | None, vessel_cache: dict[str, str]) -> str | None:
    if not vessel_name:
        return None
    normalized = normalize_vessel_name(vessel_name)
    return vessel_cache.get(normalized)


def _load_vessel_cache(db: Session) -> dict[str, str]:
    rows = db.execute(select(Vessel.id, Vessel.name)).all()
    return {normalize_vessel_name(name): str(vessel_id) for vessel_id, name in rows}


def _load_domain_alias_cache(db: Session) -> dict[str, str]:
    rows = db.execute(select(SoaVendorDomainAlias.alias_domain, SoaVendorDomainAlias.canonical_domain)).all()
    return dict(rows)


def _resolve_canonical_domain(sender_domain: str, alias_cache: dict[str, str]) -> str:
    """See SoaVendorDomainAlias / SoaDocument.canonical_domain docstrings — resolves a raw sender
    domain to the vendor identity actually used for supersession, defaulting to itself when no
    alias is on file."""
    return alias_cache.get(sender_domain, sender_domain)


def ingest_soa_mailbox(
    db: Session,
    client: MsGraphClient,
    mailbox: str,
    vessel_cache: dict[str, str],
    alias_cache: dict[str, str],
    top: int = 25,
) -> int:
    """Returns count of newly-ingested SOA documents."""
    raw_messages = client.list_recent_messages(mailbox, top=top)
    existing_ids = {
        row[0]
        for row in db.execute(
            select(SoaDocument.graph_message_id).where(
                SoaDocument.graph_message_id.in_([m["id"] for m in raw_messages])
            )
        ).all()
    }
    # Cross-mailbox dedupe key (see SoaDocument.internet_message_id docstring) — checked against
    # the actual Message-ID, not the per-mailbox graph_message_id, so a CC'd SOA email already
    # extracted via one of the other 3 SOA mailboxes is skipped here BEFORE running extraction
    # again. Grown as new documents are created below so duplicates within this same batch/run
    # (not just ones already committed from a prior run) are also caught.
    seen_internet_ids = {
        row[0]
        for row in db.execute(
            select(SoaDocument.internet_message_id).where(
                SoaDocument.internet_message_id.in_(
                    [m["internetMessageId"] for m in raw_messages if m.get("internetMessageId")]
                )
            )
        ).all()
    }

    new_count = 0
    for raw in raw_messages:
        if raw["id"] in existing_ids:
            continue

        subject = raw.get("subject") or ""
        if not looks_like_soa_subject(subject):
            log.debug("Skipping message %s — subject doesn't look like an SOA: %r", raw["id"], subject)
            continue

        internet_message_id = raw.get("internetMessageId") or raw["id"]
        if internet_message_id in seen_internet_ids:
            log.info(
                "Skipping message %s — same email already ingested via another mailbox (internetMessageId=%s)",
                raw["id"], internet_message_id,
            )
            continue

        try:
            message: GraphMessage = client.get_message(mailbox, raw)
        except Exception:
            # A message can 404 here even though it was just listed above — deleted/moved
            # between the list call and this fetch (confirmed live during a historical backfill
            # scanning deep into a mailbox's history, far more likely to hit a since-removed
            # message than the regular small poll). Skip it rather than aborting every remaining
            # (older) message in this mailbox's batch.
            log.exception("Failed to fetch message %s from %s — skipping", raw["id"], mailbox)
            continue
        sender_domain = extract_domain(message.sender_email)
        if not sender_domain:
            log.warning("Skipping message %s — no sender email/domain", message.id)
            continue

        vendor_email, vendor_name, vendor_domain = message.sender_email, message.sender_name, sender_domain
        if sender_domain in settings.internal_email_domains:
            # An internal Ozellar staff member replying/forwarding an existing vendor thread,
            # not the vendor themselves — see extract_original_external_sender docstring.
            original = extract_original_external_sender(message.body_html, settings.internal_email_domains)
            if original:
                vendor_name, vendor_email = original
                vendor_domain = extract_domain(vendor_email)
                log.info(
                    "Internal sender %s on message %s — using quoted original sender %s <%s> as vendor identity",
                    message.sender_email, message.id, vendor_name, vendor_email,
                )
            else:
                log.warning(
                    "Internal sender %s on message %s and no quoted external 'From:' found — "
                    "keeping internal sender as vendor identity (likely wrong, needs manual review)",
                    message.sender_email, message.id,
                )
        canonical_domain = _resolve_canonical_domain(vendor_domain, alias_cache)

        try:
            tables = extract_all_tables(message.body_html, message.attachments)
            items = extract_line_items(tables, list(vessel_cache.keys()), canonical_domain=canonical_domain)
        except Exception:
            log.exception("Extraction failed for message %s from %s — skipping", message.id, message.sender_email)
            continue

        if not items:
            # No table with a recognizable header — deterministic parsing couldn't make sense of
            # this vendor's layout (see line_item_extractor.py module docstring on this
            # trade-off). Still create the document with one placeholder line item rather than
            # silently dropping a message that passed the SOA subject filter, so it surfaces in
            # the "Needs Triage" tab for manual follow-up instead of vanishing entirely.
            log.warning(
                "No line items extracted from %s (%s) — creating placeholder for manual review",
                message.id, message.subject,
            )
            items = [
                ExtractedLineItem(
                    invoice_number=f"UNPARSED-{(message.subject or message.id)[:60]}",
                    invoice_date=None,
                    amount=None,
                    remaining_amount=None,
                    currency=None,
                    vessel_name=None,
                )
            ]

        doc = create_or_supersede_soa_document(
            db,
            vessel_cache=vessel_cache,
            tables=tables,
            items=items,
            sender_email=message.sender_email,
            sender_name=message.sender_name,
            sender_domain=sender_domain,
            canonical_domain=canonical_domain,
            vendor_name_raw=vendor_name,
            subject=message.subject,
            received_at=message.received_at,
            mailbox=mailbox,
            has_attachment=message.has_attachments,
            graph_message_id=message.id,
            internet_message_id=internet_message_id,
        )
        seen_internet_ids.add(internet_message_id)

        db.commit()
        new_count += 1
        log.info("Ingested SOA from %s (%s): %d line item(s)", message.sender_email, message.subject, len(items))

    return new_count


def ingest_invoice_mailbox(db: Session, client: MsGraphClient, mailbox: str, vessel_cache: dict[str, str], top: int = 25) -> int:
    raw_messages = client.list_recent_messages(mailbox, top=top)
    existing_ids = {
        row[0]
        for row in db.execute(
            select(InvoiceMailEntry.graph_message_id).where(
                InvoiceMailEntry.graph_message_id.in_([m["id"] for m in raw_messages])
            )
        ).all()
    }

    new_count = 0
    for raw in raw_messages:
        if raw["id"] in existing_ids:
            continue

        subject = raw.get("subject") or ""
        if not looks_like_invoice_subject(subject):
            log.debug("Skipping message %s — subject doesn't look like an invoice: %r", raw["id"], subject)
            continue

        try:
            message: GraphMessage = client.get_message(mailbox, raw)
        except Exception:
            # See ingest_soa_mailbox's identical try/except for why this can 404 even though the
            # message was just listed above.
            log.exception("Failed to fetch message %s from %s — skipping", raw["id"], mailbox)
            continue
        sender_domain = extract_domain(message.sender_email)

        try:
            tables = extract_all_tables(message.body_html, message.attachments)
            items = extract_line_items(tables, list(vessel_cache.keys()))
        except Exception:
            log.exception("Extraction failed for invoice message %s from %s — skipping", message.id, message.sender_email)
            continue

        for item in items:
            vessel_id = _resolve_vessel_id(db, item.vessel_name, vessel_cache)
            db.add(
                InvoiceMailEntry(
                    graph_message_id=message.id,
                    sender_email=message.sender_email,
                    subject=message.subject,
                    received_at=message.received_at,
                    invoice_number=item.invoice_number,
                    invoice_number_normalized=normalize_invoice_number(item.invoice_number),
                    invoice_date=parse_iso_date(item.invoice_date),
                    amount=item.amount,
                    currency=item.currency,
                    vendor_name_raw=message.sender_name,
                    vessel_name_raw=item.vessel_name,
                    vessel_id=vessel_id,
                    raw_json={
                        "invoice_number": item.invoice_number,
                        "invoice_date": item.invoice_date,
                        "amount": item.amount,
                        "currency": item.currency,
                        "vessel_name": item.vessel_name,
                    },
                )
            )

        if items:
            db.commit()
            new_count += 1
            log.info("Ingested invoice mail from %s (%s): %d line item(s)", message.sender_email, message.subject, len(items))

    return new_count


def run_ingestion() -> None:
    client = MsGraphClient()
    db = SessionLocal()
    try:
        vessel_cache = _load_vessel_cache(db)
        alias_cache = _load_domain_alias_cache(db)

        for mailbox in settings.soa_mailboxes:
            log.info("Polling SOA mailbox: %s (top=%d)", mailbox, settings.soa_poll_top)
            try:
                ingest_soa_mailbox(db, client, mailbox, vessel_cache, alias_cache, top=settings.soa_poll_top)
            except Exception:
                log.exception("Failed polling SOA mailbox %s", mailbox)

        log.info("Polling invoice mailbox: %s", settings.invoice_mailbox)
        try:
            ingest_invoice_mailbox(db, client, settings.invoice_mailbox, vessel_cache)
        except Exception:
            log.exception("Failed polling invoice mailbox %s", settings.invoice_mailbox)

        from app.services.soa_scraper.matching import rematch_all_current_line_items

        log.info("Running SOA match pass...")
        rematch_all_current_line_items(db)
    finally:
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    run_ingestion()
