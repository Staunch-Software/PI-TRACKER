"""Links SmartPAL PMT payment vouchers to invoices via the voucher's free-text narration, and
derives each invoice's paid_at.

Narration examples (Accounts > Transaction List, PMT type):
    "2026-2977, DHV MARINE GmbH"
    "HMT265811,Headway Technology Group (Qingdao) Co., Ltd."
    "INV-2026-020 SARASWATI,INV-2026-021 SARASWATI SEP,Meta weave Consulting Limited Liability Partnership"
i.e. comma-separated vendor invoice numbers (sometimes followed by a vessel/period word) and the
vendor name last. Matching is deliberately conservative: an invoice number is linked only when its
normalized form equals a narration token (or that token's first word); if several invoices share
that number, the one whose vendor name appears in the narration wins, otherwise it stays unmatched.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.soa_scraper.normalize import normalize_invoice_number


def _alnum(s: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", s or "").upper()


def narration_tokens(narration: str | None) -> set[str]:
    """Normalized candidate invoice numbers found in a narration. Only tokens containing a digit
    are considered (vendor names almost never do), each contributing its whole normalized text and
    its first whitespace-separated word."""
    out: set[str] = set()
    for part in (narration or "").split(","):
        part = part.strip()
        if not part or not re.search(r"\d", part):
            continue
        out.add(normalize_invoice_number(part))
        first = part.split()[0]
        if re.search(r"\d", first):
            out.add(normalize_invoice_number(first))
    out.discard("")
    return out


@dataclass(frozen=True)
class InvoiceKey:
    smartpal_invoice_id: int
    vendor_name: str | None


def match_narration(narration: str | None, index: dict[str, list[InvoiceKey]]) -> list[int]:
    """`index` maps normalized vendor-invoice-number -> invoices carrying it. Returns the matched
    smartpal_invoice_ids (deduplicated, order not significant)."""
    haystack = _alnum(narration)
    matched: set[int] = set()
    for tok in narration_tokens(narration):
        cands = index.get(tok) or []
        if len(cands) == 1:
            matched.add(cands[0].smartpal_invoice_id)
        elif len(cands) > 1:
            by_vendor = [c for c in cands if c.vendor_name and _alnum(c.vendor_name) and _alnum(c.vendor_name) in haystack]
            if len(by_vendor) == 1:
                matched.add(by_vendor[0].smartpal_invoice_id)
    return sorted(matched)


def build_invoice_index(db: Session) -> dict[str, list[InvoiceKey]]:
    rows = db.execute(
        text("SELECT smartpal_invoice_id, vendor_invoice_no, vendor_name FROM smartpal_invoice_entries WHERE vendor_invoice_no IS NOT NULL")
    ).all()
    index: dict[str, list[InvoiceKey]] = defaultdict(list)
    for inv_id, vin, vname in rows:
        key = normalize_invoice_number(vin)
        if key:
            index[key].append(InvoiceKey(inv_id, vname))
    return index


def relink_payments(db: Session) -> dict:
    """Rebuilds payment_invoice_links from every stored voucher's narration, then recomputes
    smartpal_invoice_entries.paid_at (latest trans_date among linked, non-reversed vouchers; NULL
    when none). Idempotent — safe to run after every payment scrape or invoice scrape."""
    index = build_invoice_index(db)
    payments = db.execute(text("SELECT id, narration, reverse_date FROM smartpal_payments")).all()

    db.execute(text("DELETE FROM payment_invoice_links"))
    linked = unmatched = 0
    for pid, narration, _reverse in payments:
        ids = match_narration(narration, index)
        if not ids:
            unmatched += 1
            continue
        linked += 1
        for inv_id in ids:
            db.execute(
                text("INSERT INTO payment_invoice_links (payment_id, smartpal_invoice_id) VALUES (:p, :i) ON CONFLICT DO NOTHING"),
                {"p": pid, "i": inv_id},
            )

    db.execute(text("UPDATE smartpal_invoice_entries SET paid_at = NULL WHERE paid_at IS NOT NULL"))
    db.execute(
        text(
            """
            UPDATE smartpal_invoice_entries i SET paid_at = s.d
            FROM (
                SELECT l.smartpal_invoice_id AS id, MAX(p.trans_date) AS d
                FROM payment_invoice_links l
                JOIN smartpal_payments p ON p.id = l.payment_id
                WHERE p.reverse_date IS NULL AND p.trans_date IS NOT NULL
                GROUP BY l.smartpal_invoice_id
            ) s
            WHERE i.smartpal_invoice_id = s.id
            """
        )
    )
    db.commit()
    return {"vouchers": len(payments), "linked_vouchers": linked, "unmatched_vouchers": unmatched}
