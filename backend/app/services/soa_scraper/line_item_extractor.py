# ===========================================================================
# backend/app/services/soa_scraper/line_item_extractor.py
#
# Deterministic (header-keyword-driven) replacement for the old Ollama-based extraction
# (ollama_extractor.py, removed) — no LLM, no model storage on the VM. Works against the
# STRUCTURED tables table_extraction.py pulls out of the email body/attachments.
#
# Trade-off accepted per user: a vendor format with no recognizable header row (e.g. a layout
# that names columns in a way none of the keyword lists below catch, or buries line items in
# prose rather than a table at all) won't extract any line items here, where the old LLM step
# might have. See ingest.py's "UNPARSED-..." placeholder line item for how that's surfaced
# instead of silently dropping the document.
# ===========================================================================
import logging
import re
from dataclasses import dataclass
from datetime import date

from dateutil import parser as dateutil_parser

from app.services.pir_vessel_matcher import normalize_vessel_name
from app.services.soa_scraper.normalize import normalize_invoice_number
from app.services.soa_scraper.table_extraction import Table

log = logging.getLogger(__name__)

_HEADER_KEYWORDS: dict[str, list[str]] = {
    # "transaction#"/"txn" must be checked before a looser "reference" match can steal the slot:
    # a ledger-export vendor (confirmed live) has BOTH a "Transaction#" column (the real invoice
    # number) and a separate "Reference#" column (the PO number) — without recognizing
    # "Transaction#" at all, "Reference#" was the only invoice_number-shaped header found, so
    # every line item got the PO number stored as its invoice number instead. This relies on
    # Transaction# sitting to the LEFT of Reference# in that export (confirmed), since whichever
    # column is evaluated first (ascending column index) claims the field — see _detect_header.
    # "our ref" (Japan Marine (S) Pte Ltd / JMS Group's export — confirmed live 2026-12-01) is the
    # standard accounting-letterhead term for the SENDER's own reference, i.e. their invoice
    # number — never "your ref" (that's the customer's own reference, e.g. our PO number; adding
    # it here would risk stealing the invoice_number slot from a real "Invoice No" column that
    # happens to sit to its right, see _detect_header's left-to-right column_map comment).
    # "invoice #" (Station Satcom's export — confirmed live 2026-12-07) and "invoice / payment"
    # (the Liberian International Ship & Corporate Registry's periodic tonnage-fee statement —
    # confirmed live 2026-12-07, header literally "Invoice / Payment #") are both real but
    # differently-worded invoice-reference columns neither "invoice no" nor "reference" catches.
    # "bill #" (Hotel The Excellency's guest-bill reconciliation for AMNS crew stays — confirmed
    # live 2026-12-08 — its per-stay "Bill #" is the natural invoice-equivalent key) is distinct
    # from the existing "bill no" entry (that needs the word "no", this vendor uses "#"). "inv.
    # number" (LIBJENG's export — confirmed live 2026-12-09, header literally "Inv.Number" with no
    # space after the period and the full word "Number", not abbreviated to "no") is distinct from
    # the existing "inv.no"/"invoice number" entries — neither matches this exact spelling.
    "invoice_number": ["transaction#", "transaction no", "txn#", "txn no", "invoice no", "invoice number",
                        "inv no", "inv.no", "inv.number", "inv#", "invoice #", "invoice / payment",
                        "reference no", "reference", "ref no", "voucher no", "voucher", "bill no", "bill #",
                        "document no", "our ref"],
    "invoice_date": ["invoice date", "inv date", "bill date", "document date", "date"],
    # "total" (the same ledger export's "Total (FCY)" column — confirmed live) covers a vendor
    # that labels the original amount with no "amount"/"invoice amount" wording at all. "ammount"
    # (Bhagwan Engineering Works' own export — confirmed live 2026-12-01, a real double-M typo in
    # their own template) doesn't contain "amount" as a substring, so it needs its own entry.
    # "invoice price" (LIEF MARINE's export — confirmed live 2026-12-01) is that vendor's own label
    # for the line item's total value — specifically "invoice price", not the bare word "price"
    # alone, since a generic "price"/"unit price" column (e.g. a per-item cost breakdown) is NOT
    # the line's own amount and would be the wrong thing to match here.
    "amount": ["invoice amount", "gross amount", "total amount", "total", "amount", "ammount", "value", "debit",
               "invoice price"],
    # "remaining amount"/"remaining" must come before the bare "amount" keyword wins by accident
    # (checked in _FIELD_ORDER, not list order, but still: without this, a "Remaining Amount"
    # header only matches on the substring "amount" and collides with a real Amount column —
    # confirmed live on Den-Jet's export, which has both, and whose "Balance" column — matched
    # here too — is a running cumulative total, NOT the per-invoice remaining balance). "amt" (Ket
    # Marine's "Open_amt" — confirmed live) covers the common abbreviated spelling; an "open"/"due"
    # amount is by definition still outstanding, so it's treated as remaining_amount, not amount.
    "remaining_amount": ["remaining amount", "remaining", "balance", "outstanding", "o/s amount",
                          "os amount", "due amount", "net due", "unpaid", "amt"],
    "currency": ["currency", "curr"],
    "vessel": ["vessel", "ship", "vessel name"],
}

# Matched by exact cell equality (after strip/lower), never substring — for terse single-word
# headers that would false-positive as a substring of something unrelated (a bare "num" would
# also match inside "item number", "numeric code", etc; bare "invoice" would also match inside
# "invoice date"/"invoice amount", which must stay their own fields).
_EXACT_HEADER_KEYWORDS: dict[str, list[str]] = {
    # QuickBooks-style exports (Navarino — confirmed live) label the invoice/document number
    # column just "Num"; Ket Marine International's export (confirmed live) labels it just
    # "Invoice" with no "No."/"Number" suffix at all.
    "invoice_number": ["num", "invoice"],
    # Ket Marine International's export (confirmed live) abbreviates the currency column to
    # "Cur" — one letter short of the existing substring keyword "curr", so it needs its own
    # exact entry rather than widening "curr" to a substring risking false positives elsewhere.
    "currency": ["cur"],
    # Samsara/Merchant Shipping's crew-manning invoice summary (confirmed live 2026-12-07) labels
    # its amount column the bare acronym "FDA" — exact-match only (not a substring keyword) since
    # it's a 3-letter acronym with real risk of appearing inside an unrelated header elsewhere.
    "amount": ["fda"],
}

# Checked in this order — a header cell matching an earlier field "wins" so e.g. "invoice date"
# doesn't also get claimed by the bare "date" keyword meant as a last-resort fallback.
_FIELD_ORDER = ["invoice_number", "invoice_date", "remaining_amount", "amount", "currency", "vessel"]

_TOTALS_ROW_RE = re.compile(r"^\s*(grand\s+)?(sub[\s-]?)?total\b", re.IGNORECASE)

_KNOWN_CURRENCY_CODES = ["USD", "EUR", "INR", "SGD", "AED", "GBP", "JPY"]
_CURRENCY_RE = re.compile(r"\b(" + "|".join(_KNOWN_CURRENCY_CODES) + r")\b")

_VESSEL_CONTEXT_RE = re.compile(
    r"(?:(?:owners?\s+of\s+)?vessel|m[./]?v\.?)\s*[:\-]?\s*\"?([A-Z][A-Za-z0-9 .\-]{2,40})\"?",
    re.IGNORECASE,
)

_AMOUNT_CLEAN_RE = re.compile(r"[^\d.\-]")
_MIN_HEADER_COLUMNS_FOR_AMOUNT = {"amount", "remaining_amount"}


@dataclass
class ExtractedLineItem:
    invoice_number: str
    invoice_date: str | None
    amount: float | None
    remaining_amount: float | None
    currency: str | None
    vessel_name: str | None


def _match_field(header_cell: str) -> str | None:
    cell = header_cell.strip().lower()
    if not cell:
        return None
    for field_name in _FIELD_ORDER:
        if cell in _EXACT_HEADER_KEYWORDS.get(field_name, []):
            return field_name
    for field_name in _FIELD_ORDER:
        if any(kw in cell for kw in _HEADER_KEYWORDS[field_name]):
            return field_name
    return None


def _detect_header(rows: list[list[str]], max_header_rows: int = 20) -> tuple[int, dict[int, str]] | None:
    """Scans the first rows for the best-looking header row. Requires an invoice_number column
    AND at least one of amount/remaining_amount to accept a table as a line-item table — guards
    against matching an unrelated table (e.g. a bank-details block, a signature table). The
    window is wider than "a header is usually near the top" would suggest because real vendor
    SOA Excel exports (Den-Jet, Navarino — confirmed live) put several rows of company
    letterhead/branding ahead of the actual column headers."""
    best: tuple[int, dict[int, str]] | None = None
    for row_idx, row in enumerate(rows[:max_header_rows]):
        column_map: dict[int, str] = {}
        for col_idx, cell in enumerate(row):
            field_name = _match_field(cell)
            if field_name and field_name not in column_map.values():
                column_map[col_idx] = field_name
        fields_found = set(column_map.values())
        if "invoice_number" in fields_found and (fields_found & _MIN_HEADER_COLUMNS_FOR_AMOUNT):
            if best is None or len(column_map) > len(best[1]):
                best = (row_idx, column_map)
    return best


def _parse_amount(raw: str | None) -> float | None:
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    is_credit = bool(re.search(r"\bCR\b", raw, re.IGNORECASE))
    cleaned = _AMOUNT_CLEAN_RE.sub("", raw)
    if not cleaned or cleaned in ("-", "."):
        return None
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if negative or is_credit:
        value = -abs(value)
    return value


_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4})[-.](\d{2})[-.](\d{2})")


def _parse_date(raw: str | None) -> str | None:
    """Tries unambiguous ISO-shaped YYYY-MM-DD first, dash or dot-separated (with or without a
    trailing time-of-day — confirmed live: Navarino's QuickBooks export writes
    "2026-08-01 00:00:00"; LIEF MARINE's own export — confirmed live 2026-12-01 — writes
    "2026.03.12") — dateutil's dayfirst=True below would otherwise happily swap day/month on an
    already-unambiguous date whose year clearly comes first (confirmed: both "2026-07-10" and
    "2026.03.12" with dayfirst=True parse with day/month swapped, since dayfirst reorders
    whichever two components are left once the year is identified, not just DD/MM pairs that
    start the string). Falls back to dateutil for every other vendor format (DD/MM/YYYY,
    DD-Mon-YYYY, etc.), where dayfirst is the right default for this business."""
    if not raw or not raw.strip():
        return None
    raw = raw.strip()
    iso_match = _ISO_DATE_PREFIX_RE.match(raw)
    if iso_match:
        try:
            return date(*(int(g) for g in iso_match.groups())).isoformat()
        except ValueError:
            return None
    # Every real date format seen live has a separator (-, /, .) or a month name — a bare number
    # (e.g. "3,180", an amount the alignment-window fallback in _row_value pulled from an
    # unrelated column when the real date cell was blank — confirmed live 2026-12-08 on Hotel The
    # Excellency's export) has neither, and fuzzy=True below would otherwise still happily
    # hallucinate some date out of it rather than failing.
    if not re.search(r"[-/.]|[A-Za-z]{3}", raw):
        return None
    try:
        return dateutil_parser.parse(raw, dayfirst=True, fuzzy=True).date().isoformat()
    except (ValueError, OverflowError):
        return None


def _detect_currency(row: list[str]) -> str | None:
    for cell in row:
        match = _CURRENCY_RE.search(cell or "")
        if match:
            return match.group(1).upper()
    return None


_MIN_VESSEL_SUBSTRING_LEN = 4
# Only a short context (a sheet title, a one-line heading) is eligible for the bare-name fallback
# below — a long paragraph matching a vessel name as a substring is far more likely to be a
# coincidence, and returning the whole paragraph back as vessel_name_raw would be nonsense anyway.
_MAX_CONTEXT_LEN_FOR_BARE_NAME_FALLBACK = 60


def _find_vessel(text: str, vessel_lookup: dict[str, str]) -> str | None:
    """Only ever returns a name that's actually in our fleet (a value from vessel_lookup, keyed by
    normalized name) — never invents one from arbitrary free text, and always returns the DB's own
    canonical spelling rather than however the source text happened to write it. Covers
    'To Master/Owners of Vessel "X"' style context text (Den-Jet — confirmed live) as well as a
    short context that just IS the vessel name (e.g. a per-vessel worksheet titled "AMNS POLAR"
    with no "Vessel:" keyword at all), and a per-row vessel-column cell that embeds the same
    free-text phrasing around the name rather than naming it alone (e.g. "Master & Owners of AM
    UMANG" — Den-Jet, confirmed live — has no literal word "Vessel" at all, so it never matches
    the regex above and relies on the substring fallback below; returning the whole phrase there
    instead of just "AM UMANG" would be wrong)."""
    if not text:
        return None

    for match in _VESSEL_CONTEXT_RE.finditer(text):
        candidate = match.group(1).strip()
        key = normalize_vessel_name(candidate)
        if key in vessel_lookup:
            return vessel_lookup[key]

    stripped = text.strip()
    if stripped and len(stripped) <= _MAX_CONTEXT_LEN_FOR_BARE_NAME_FALLBACK:
        normalized_text = normalize_vessel_name(stripped)
        if len(normalized_text) >= _MIN_VESSEL_SUBSTRING_LEN:
            matches = [
                key for key in vessel_lookup
                if len(key) >= _MIN_VESSEL_SUBSTRING_LEN and (key in normalized_text or normalized_text in key)
            ]
            if len(matches) == 1:  # ambiguous (matches >1) is deliberately not guessed at
                return vessel_lookup[matches[0]]
    return None


# Some vendor exports (Den-Jet — confirmed live) anchor a merged header cell's text at a
# different column than the single data cell beneath it — "Inv No" sits at column 7 while the
# actual invoice numbers are at column 5, same for "Date"/"PO No", apparently because their
# accounting software writes a merged header's value somewhere other than the merge's top-left
# cell. A few genuinely single-column headers (Amount/Balance/Vessel Name) line up exactly, so
# this only kicks in as a fallback when the header's own column is blank in a given data row.
_COLUMN_ALIGNMENT_WINDOW = 3


def _row_value(row: list[str], col_idx: int, claimed: set[int], reserved: set[int] = frozenset()) -> str:
    """reserved holds every OTHER field's own header column index (see extract_line_items) — the
    alignment-window fallback below is only meant to recover a Den-Jet-style offset header
    (confirmed live: a merged header cell's text sits one or more columns right of its actual data
    column, which itself has no header of its own); it must never steal a column the header row
    already assigned to a DIFFERENT field (confirmed live 2026-12-08 on Hotel The Excellency's
    export: a blank "Date Paid" cell reached left into the populated "Food (Rs.)" column and
    manufactured a garbage invoice_date from a food-bill amount — that column has its own real
    meaning and was never misaligned)."""
    if col_idx < len(row) and row[col_idx].strip() and col_idx not in claimed:
        claimed.add(col_idx)
        return row[col_idx]
    for offset in range(1, _COLUMN_ALIGNMENT_WINDOW + 1):
        left = col_idx - offset
        if 0 <= left < len(row) and row[left].strip() and left not in claimed and left not in reserved:
            claimed.add(left)
            return row[left]
    return ""


def _looks_like_repeated_header(row: list[str], column_map: dict[int, str]) -> bool:
    """True when this data row, read through the SAME column positions as the real header,
    would itself qualify as a header by the exact criteria _detect_header uses (an
    invoice_number-shaped cell AND an amount/remaining_amount-shaped cell) — i.e. this is the
    header row repeating partway through a long export (a page-break artifact in some vendor
    Excel/PDF exports — confirmed live), not real data. Checking the same column positions (not
    scanning the whole row) avoids a real invoice number coincidentally containing a header
    keyword as a substring."""
    fields_found = {
        field_name
        for col_idx, field_name in column_map.items()
        if col_idx < len(row) and _match_field(row[col_idx])
    }
    return "invoice_number" in fields_found and bool(fields_found & _MIN_HEADER_COLUMNS_FOR_AMOUNT)


def _looks_like_blank_trailer_row(row: list[str], column_map: dict[int, str]) -> bool:
    """True when BOTH the invoice_number column's own cell AND every amount/remaining_amount
    column's own cell are blank at their directly-mapped positions — confirmed live 2026-12-01 on
    a vendor whose Excel export ends each customer's block with a row carrying only the Customer
    No/Name (everything else blank), which _row_value's column-alignment fallback (meant for
    Den-Jet's consistently-offset invoice-number column — see that function's docstring) would
    otherwise "fill in" by reaching further left into the Customer No cell, manufacturing a
    garbage line item with a real-looking invoice number but every other field null. Checked
    against the row's OWN direct column (never the fallback-resolved value) so a genuine
    Den-Jet-style row — where invoice_number is offset but amount lines up directly — is
    unaffected: that row still has a populated amount cell at its own position."""
    inv_col = next((c for c, f in column_map.items() if f == "invoice_number"), None)
    amount_cols = [c for c, f in column_map.items() if f in _MIN_HEADER_COLUMNS_FOR_AMOUNT]
    if inv_col is None or not amount_cols:
        return False
    inv_blank = inv_col >= len(row) or not row[inv_col].strip()
    amounts_blank = all(c >= len(row) or not row[c].strip() for c in amount_cols)
    return inv_blank and amounts_blank


def _section_currency(row: list[str], column_map: dict[int, str]) -> str | None:
    """Returns a currency code when this row is a currency-section-header row rather than a real
    line item — confirmed live 2026-12-01 on Japan Marine (S) Pte Ltd / JMS Group's export, which
    groups invoices by currency and announces each group with a row carrying ONLY a bare currency
    code ("EUR", "USD") in the invoice_number column, every other column blank. Without this, that
    code gets read as a garbage "invoice number" with every other field null (the row doesn't
    qualify as a _looks_like_blank_trailer_row, since its invoice_number column isn't blank)."""
    inv_col = next((c for c, f in column_map.items() if f == "invoice_number"), None)
    amount_cols = [c for c, f in column_map.items() if f in _MIN_HEADER_COLUMNS_FOR_AMOUNT]
    if inv_col is None or inv_col >= len(row):
        return None
    candidate = row[inv_col].strip().upper()
    if candidate not in _KNOWN_CURRENCY_CODES:
        return None
    if amount_cols and not all(c >= len(row) or not row[c].strip() for c in amount_cols):
        return None
    return candidate


_PURE_DIGIT_RE = re.compile(r"^\d{4,}$")


def _looks_like_merged_invoice_row(invoice_number: str) -> bool:
    """True when the invoice_number value is clearly TWO real, BARE-NUMERIC invoice numbers stuck
    together with a space, not one — confirmed live 2026-12-09 on a borderless-PDF vendor
    (LIBJENG) whose date column isn't in a position _merge_borderless_rows can anchor a new row
    on, so two consecutive physical data lines get merged into one logical row instead of two
    (e.g. "14002405 6000356843"). Rather than emit a line item with a nonsense invoice number and
    a blown-up/nulled amount, skip it — same as a totals row — so the document falls back to the
    UNPARSED placeholder and surfaces for manual triage instead of silently recording wrong data.
    Deliberately requires EVERY space-separated piece to be purely digits (no letters, no "/" or
    "-") — confirmed live the same day a DIFFERENT vendor (Merchant Shipping) genuinely puts two
    related PO/invoice refs in one cell as "GJGENIN260600132/ GJGENIN260600133", which must NOT be
    discarded; real invoice numbers almost always carry a letter prefix or separator, so requiring
    bare digits on every piece is what actually distinguishes the merge artifact."""
    parts = invoice_number.split()
    return len(parts) >= 2 and all(_PURE_DIGIT_RE.match(p) for p in parts)


def _delta_positional_row(row: list[str], vessel_lookup: dict[str, str]) -> ExtractedLineItem | None:
    """Delta Ship Management's (deltaship.co.jp) "OZELLAR UPDATED SOA" export — confirmed live
    2026-12-07 — has NO header row anywhere in the extracted table at all (every row is data from
    row 0), so _detect_header can never recognize it however the keyword lists are extended. Fixed
    column layout instead: col0 customer name (always "OZELLAR GLOBAL PTE. LTD.", unused), col1
    serial no (unused), col2 PO number (unused — ExtractedLineItem has no po_number field), col3
    invoice number, col4 date, col5 vessel name, col6 amount in INR (blank when col7 is used
    instead), col7 a foreign-currency amount (blank when col6 is used), col8 currency code
    (present only alongside col7 — confirmed INR has no currency cell of its own)."""
    if len(row) < 9:
        return None
    invoice_number = (row[3] or "").strip()
    if not invoice_number or _TOTALS_ROW_RE.match(invoice_number):
        return None

    inr_amount = _parse_amount(row[6])
    fx_amount = _parse_amount(row[7])
    amount = inr_amount if inr_amount is not None else fx_amount

    currency = (row[8] or "").strip().upper() or None
    if currency not in _KNOWN_CURRENCY_CODES:
        currency = None
    if not currency and inr_amount is not None:
        currency = "INR"

    vessel_cell = (row[5] or "").strip()
    return ExtractedLineItem(
        invoice_number=invoice_number,
        invoice_date=_parse_date(row[4]),
        amount=amount,
        remaining_amount=amount,
        currency=currency,
        vessel_name=_find_vessel(vessel_cell, vessel_lookup) if vessel_cell else None,
    )


_TRAILING_TOTAL_RE = re.compile(r"\bTotal\b", re.IGNORECASE)


def _daikai_positional_row(
    row: list[str], vessel_lookup: dict[str, str], context_text: str
) -> ExtractedLineItem | None:
    """DAIKAI's (daikai.com) agency SOA export — confirmed live 2026-12-14 — has NO header row
    anywhere in the extracted table (every row is data from row 0). Fixed column layout: col0
    entry/due date, col1 invoice number (e.g. "DIN2-00575328"), col2 PO reference (unused), col3
    vessel name, col4 amount — on the LAST data row of each per-vessel block, the amount cell
    additionally carries a trailing running-total fragment merged in by table extraction (e.g.
    "310,918 Total JPY 3,734,690"), so only the text before "Total" is this row's own amount; col5
    repeats col0's date (unused). Currency isn't a column at all — it's stated once in the
    table's own context_text ("Entries JPY") — so it's read from there instead of the row."""
    if len(row) < 5:
        return None
    invoice_number = (row[1] or "").strip()
    if not invoice_number or _TOTALS_ROW_RE.match(invoice_number):
        return None

    amount_raw = _TRAILING_TOTAL_RE.split((row[4] or "").strip())[0].strip()
    amount = _parse_amount(amount_raw)

    currency = None
    for code in _KNOWN_CURRENCY_CODES:
        if re.search(rf"\b{code}\b", context_text or ""):
            currency = code
            break

    vessel_cell = (row[3] or "").strip()
    return ExtractedLineItem(
        invoice_number=invoice_number,
        invoice_date=_parse_date(row[0]),
        amount=amount,
        remaining_amount=amount,
        currency=currency,
        vessel_name=_find_vessel(vessel_cell, vessel_lookup) if vessel_cell else None,
    )


# Vendor-specific fallback for a table whose extraction carries no header row to keyword-match
# against at all (see _delta_positional_row) — keyed by SoaDocument.canonical_domain, since that's
# already resolved to the real vendor identity even through an internal forward (see
# document_text.extract_original_external_sender), unlike the raw sender address/domain.
_POSITIONAL_ROW_PARSERS = {
    "deltaship.co.jp": lambda row, vessel_lookup, context_text: _delta_positional_row(row, vessel_lookup),
    "daikai.com": _daikai_positional_row,
}


def extract_line_items(
    tables: list[Table], known_vessel_names: list[str], canonical_domain: str | None = None
) -> list[ExtractedLineItem]:
    # Normalized name -> canonical DB spelling, so a match is always reported in the fleet's own
    # casing regardless of how a vendor's source text happened to write it.
    vessel_lookup = {normalize_vessel_name(n): n for n in known_vessel_names}
    items: list[ExtractedLineItem] = []
    positional_parser = _POSITIONAL_ROW_PARSERS.get(canonical_domain or "")

    for table in tables:
        detected = _detect_header(table.rows)
        if not detected:
            if positional_parser:
                for row in table.rows:
                    item = positional_parser(row, vessel_lookup, table.context_text)
                    if item:
                        items.append(item)
                log.debug("Parsed %d line item(s) from %s via positional fallback", len(items), table.source)
            continue
        header_idx, column_map = detected
        context_vessel = _find_vessel(table.context_text, vessel_lookup)
        current_section_currency: str | None = None

        for row in table.rows[header_idx + 1:]:
            if not any(c.strip() for c in row):
                continue
            # Checked across every cell, not just row[0] — a totals row's "Total" label can sit
            # in any column depending on the vendor's layout (confirmed live: a vendor whose
            # invoice-number column is blank on the totals row let the column-alignment fallback
            # below steal "Total" from a different column into invoice_number instead).
            if any(_TOTALS_ROW_RE.match(cell or "") for cell in row):
                continue
            if _looks_like_repeated_header(row, column_map):
                continue
            if _looks_like_blank_trailer_row(row, column_map):
                continue
            section_currency = _section_currency(row, column_map)
            if section_currency:
                current_section_currency = section_currency
                continue

            claimed: set[int] = set()
            values: dict[str, str] = {}
            for col_idx, field_name in column_map.items():
                reserved = set(column_map.keys()) - {col_idx}
                values[field_name] = _row_value(row, col_idx, claimed, reserved)

            invoice_number = (values.get("invoice_number") or "").strip()
            if not invoice_number:
                continue
            if _looks_like_merged_invoice_row(invoice_number):
                continue

            amount = _parse_amount(values.get("amount"))
            remaining_amount = _parse_amount(values.get("remaining_amount"))
            if remaining_amount is None:
                remaining_amount = amount

            currency = (values.get("currency") or "").strip().upper() or None
            if currency and currency not in _KNOWN_CURRENCY_CODES:
                currency = None
            if not currency:
                currency = _detect_currency(row)
            if not currency:
                currency = current_section_currency

            # Goes through _find_vessel, not a bare equality check, since a vendor's own "Vessel
            # Name" column can itself hold the same free-text phrasing as the table's
            # context_text (e.g. 'To Master/Owners of Vessel "GCL NARMADA"' — Den-Jet, confirmed
            # live), not just a clean bare name.
            vessel_cell = (values.get("vessel") or "").strip()
            vessel_name = _find_vessel(vessel_cell, vessel_lookup) if vessel_cell else None
            if not vessel_name:
                vessel_name = context_vessel

            items.append(
                ExtractedLineItem(
                    invoice_number=invoice_number,
                    invoice_date=_parse_date(values.get("invoice_date")),
                    amount=amount,
                    remaining_amount=remaining_amount,
                    currency=currency,
                    vessel_name=vessel_name,
                )
            )

        log.debug("Parsed %d line item(s) from %s", len(items), table.source)

    return _dedupe_by_invoice_number(items)


def _dedupe_by_invoice_number(items: list[ExtractedLineItem]) -> list[ExtractedLineItem]:
    """Outlook quotes the entire prior thread in a reply's body, and html_tables() has no way to
    tell "this reply's own content" apart from "the old table quoted below it" — so a vendor who
    sends an inline-HTML-table SOA and replies in the SAME thread with an update would otherwise
    have both the new AND the stale quoted table extracted, duplicating/conflicting line items
    within one document. Keeps the FIRST occurrence of a given invoice number (top-posting is the
    overwhelmingly common convention, so the newest content is normally what appears first)."""
    seen: set[str] = set()
    deduped = []
    for item in items:
        key = normalize_invoice_number(item.invoice_number)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    if len(deduped) != len(items):
        log.info("Dropped %d duplicate invoice number(s) within the same document", len(items) - len(deduped))
    return deduped
