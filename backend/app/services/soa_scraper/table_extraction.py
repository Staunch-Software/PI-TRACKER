# ===========================================================================
# backend/app/services/soa_scraper/table_extraction.py
#
# Pulls STRUCTURED tables (not flattened text) out of an SOA/invoice email's body + attachments,
# for the deterministic header-keyword extraction in line_item_extractor.py. Replaces the old
# "flatten everything into one text blob for an LLM prompt" approach (document_text.py's
# build_document_text/pdf_bytes_to_text/xlsx_bytes_to_text/attachment_to_text, all removed) — see
# line_item_extractor.py module docstring for why.
#
# Every vendor's SOA line items live in some kind of table: an inline HTML <table> in the email
# body (Shell, Navarino/ABS — confirmed live), a PDF attachment, or an Excel attachment (Den-Jet —
# confirmed live). Each Table below carries its own rows PLUS "context_text" — nearby non-table
# text (the preceding HTML between tables, the worksheet title, the PDF page's non-table text) —
# since some vendor formats name the vessel in free text next to/above the table rather than in a
# column of their own (Den-Jet: 'To Master/Owners of Vessel "GCL NARMADA"').
# ===========================================================================
import io
import logging
import re
from dataclasses import dataclass, field

import openpyxl
import pdfplumber
from bs4 import BeautifulSoup, Tag

log = logging.getLogger(__name__)


@dataclass
class Table:
    rows: list[list[str]]
    context_text: str = ""
    source: str = ""  # human-readable origin, for logging only (e.g. "email body", "Sheet1")


def _cell_text(cell) -> str:
    return " ".join(cell.get_text(separator=" ", strip=True).split()) if hasattr(cell, "get_text") else str(cell or "").strip()


def html_tables(html: str) -> list[Table]:
    """One Table per <table> element in the email body. context_text is the plain text between
    the previous table (or the start of the document) and this one — covers vendor formats that
    put a vessel-naming heading directly above each per-vessel table."""
    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")
    html_table_tags = soup.find_all("table")
    if not html_table_tags:
        return []

    tables: list[Table] = []
    for i, tag in enumerate(html_table_tags):
        # Text between the end of the previous table and the start of this one (or from the
        # document start for the first table) — covers vendor formats that put a vessel-naming
        # heading directly above each per-vessel table.
        context_text = _preceding_text(tag)

        rows = []
        for tr in tag.find_all("tr"):
            # find_all("tr") is recursive, so a <table> nested inside one of THIS table's cells
            # (a common email-HTML layout trick — confirmed live 2026-12-01 on a vendor whose SOA
            # wraps its real table in an outer layout <table>) would otherwise have its rows
            # counted TWICE: once (correctly) when the outer find_all("table") loop reaches the
            # inner table as its own element, and again here, duplicated into the OUTER table's
            # own `rows` list alongside a garbage row whose single <td> flattens the entire nested
            # table's text into one cell. Skip any <tr> whose nearest ancestor <table> isn't this
            # exact tag — it belongs to a nested table, which gets its own Table object already.
            if tr.find_parent("table") is not tag:
                continue
            cells = tr.find_all(["td", "th"])
            if cells:
                rows.append([_cell_text(c) for c in cells])
        if rows:
            tables.append(Table(rows=rows, context_text=context_text, source=f"email body table #{i + 1}"))

    return tables


def _preceding_text(table_tag: Tag) -> str:
    """Plain text of everything between the previous <table> (exclusive) and this one
    (exclusive), or from the top of the document if this is the first table."""
    parts: list[str] = []
    node = table_tag.previous_element
    while node is not None:
        if isinstance(node, Tag) and node.name == "table":
            break
        if isinstance(node, str):
            text = node.strip()
            if text:
                parts.append(text)
        node = node.previous_element
    parts.reverse()
    return " ".join(parts)


def xlsx_tables(data: bytes) -> list[Table]:
    tables: list[Table] = []
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                if all(v is None or str(v).strip() == "" for v in row):
                    continue
                rows.append(["" if v is None else str(v).strip() for v in row])
            if rows:
                tables.append(Table(rows=rows, context_text=ws.title, source=f"sheet {ws.title!r}"))
    except Exception:
        log.exception("Failed to extract tables from Excel attachment")
    return tables


def pdf_tables(data: bytes) -> list[Table]:
    tables: list[Table] = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page_no, page in enumerate(pdf.pages, start=1):
                page_text = page.extract_text() or ""
                page_tables = page.find_tables()
                if page_tables:
                    for pt in page_tables:
                        rows = _extract_table_rows(page, pt)
                        rows = [r for r in rows if any(c for c in r)]
                        if rows:
                            tables.append(Table(rows=rows, context_text=page_text, source=f"PDF page {page_no}"))
                else:
                    # No ruled lines anywhere on the page at all — a borderless, whitespace-aligned
                    # export (confirmed live: Hempel's SAP-style "Customer account statement", with
                    # no drawn table gridlines whatsoever). page.find_tables() has nothing to find
                    # there, so reconstruct columns from the words' own positions instead.
                    for rows, context_text in _borderless_tables(page):
                        if rows:
                            tables.append(
                                Table(rows=rows, context_text=context_text, source=f"PDF page {page_no} (borderless)")
                            )
    except Exception:
        log.exception("Failed to extract tables from PDF attachment")
    return tables


def _strip(cell) -> str:
    return (cell or "").strip() if isinstance(cell, str) else ("" if cell is None else str(cell).strip())


def _extract_table_rows(page, pt) -> list[list[str]]:
    """pdfplumber's own per-row cell text (pt.extract()) is usually fine, but a real vendor PDF
    SOA (Sunrich — confirmed live) draws its header row as one solid-colour band with NO internal
    vertical ruling lines, while every data row below it does have them — pdfplumber's grid
    detection then reports the header as a single wide cell holding all the column captions
    concatenated together, with the other 8 cells in that row empty. _detect_header in
    line_item_extractor.py then only ever sees ONE populated header cell (whichever keyword
    happens to match first in that giant string) and never finds the required amount/remaining-
    amount column alongside invoice_number, so the whole document silently fails to extract.

    Fixed generically (not a Sunrich-only patch) by re-deriving that row's per-column text:
    whichever row in this table has the MOST distinct (non-merged) cells defines the real column
    x-boundaries (the data rows, which share one consistent grid), then any row with fewer
    populated cells than that has its own words re-extracted from the page within that row's
    vertical span and bucketed into those same x-boundaries by each word's horizontal position.
    """
    rows_cells = [row.cells for row in pt.rows]
    raw_rows = [[_strip(cell) for cell in row] for row in pt.extract()]
    col_count = max((sum(1 for c in cells if c is not None) for cells in rows_cells), default=0)
    if col_count < 2:
        return raw_rows

    column_bounds = next(
        (
            [(c[0], c[2]) for c in cells]
            for cells in rows_cells
            if len(cells) == col_count and all(c is not None for c in cells)
        ),
        None,
    )
    if not column_bounds:
        return raw_rows

    rows: list[list[str]] = []
    for cells, text_row in zip(rows_cells, raw_rows):
        populated = sum(1 for c in cells if c is not None)
        if populated < col_count:
            rebuilt = _rebuild_row_by_column(page, cells, column_bounds)
            if rebuilt:
                text_row = rebuilt
        rows.append(text_row)
    return rows


def _rebuild_row_by_column(page, cells, column_bounds: list[tuple[float, float]]) -> list[str] | None:
    defined = [c for c in cells if c is not None]
    if not defined:
        return None
    top = min(c[1] for c in defined)
    bottom = max(c[3] for c in defined)
    try:
        words = page.crop((page.bbox[0], top, page.bbox[2], bottom)).extract_words()
    except Exception:
        return None

    buckets = ["" for _ in column_bounds]
    for word in words:
        center_x = (word["x0"] + word["x1"]) / 2
        for i, (x0, x1) in enumerate(column_bounds):
            if x0 - 1 <= center_x <= x1 + 1:
                buckets[i] = f"{buckets[i]} {word['text']}".strip()
                break
    return buckets


# --- Borderless (no ruled lines) PDF table reconstruction --------------------------------------
#
# A whitespace-aligned ledger/statement export (confirmed live: Hempel's SAP-style "Customer
# account statement") draws no table lines at all — every "column" is just text positioned at a
# consistent x-coordinate. Columns are rebuilt from word geometry: words on the same visual line
# are clustered, split into cells wherever the horizontal gap between them is unusually wide (a
# real inter-column gap, not normal word spacing), and a run of consecutive "look tabular" lines
# (cell count >= 2 — plain prose/address lines never split this way) becomes one candidate table,
# using whichever line in it has the most cells to define the real column x-centers.
#
# A logical row can itself wrap onto a second physical line (a long invoice/PO number — confirmed
# live) with no blank line or extra gap to mark it as a continuation, so a vertical-gap heuristic
# alone can't find row boundaries. Instead, a row only ends when the FIRST column acquires a new
# value shaped like a date (this format's — and most ledger exports' — natural row key); anything
# before that just keeps getting appended into the open row's columns. A row is allowed
# at most one such continuation line — a second non-date line in a row signals the real line-item
# table has ended (e.g. the "Balance / Amount due / Amount not due" totals that follow it, which
# would otherwise get appended as garbage onto the last row).
_WORD_GAP = 5.5  # smaller than a real inter-column gap, bigger than normal word-to-word spacing
_LINE_TOP_TOLERANCE = 2.5
# "05. Oct 2026" (Wrist Ship Supply's own export — confirmed live 2026-12-09, a period directly
# after the day-of-month) needs its own alternative: the day-month-year alternative below requires
# whitespace right after the day digits, which a trailing "." before that whitespace breaks.
# Without this, NO line in that vendor's table ever anchors a new row (every date cell silently
# fails to match), so every physical line gets treated as a continuation of the first instead —
# and since only one continuation is ever allowed per row (see below), extraction silently stops
# after the second physical line, dropping every remaining real invoice row.
_ROW_ANCHOR_DATE_RE = re.compile(
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}\.?\s+[A-Za-z]{3,9}\s+\d{2,4}\b"
)
# A line made up ENTIRELY of rule/divider characters (an underscore or dash rule, a lone "."),
# never real prose — confirmed live 2026-12-09 as the ONLY thing separating a borderless PDF
# table's header line(s) from its own data lines on 2 different vendors (LIBJENG, Wrist Ship
# Supply), which otherwise breaks them into two separate, individually-useless Table objects (see
# the header/data-folding step in _borderless_tables below).
_DIVIDER_LINE_RE = re.compile(r"^[\s._=\-]+$")


def _cluster_words_into_lines(words: list[dict]) -> list[list[dict]]:
    lines: list[list[dict]] = []
    for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and abs(lines[-1][0]["top"] - word["top"]) <= _LINE_TOP_TOLERANCE:
            lines[-1].append(word)
        else:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda w: w["x0"])
    return lines


def _split_line_into_cells(line_words: list[dict]) -> list[tuple[str, float]]:
    """Returns (cell_text, cell_center_x) pairs, splitting wherever the gap to the next word is
    wider than normal word spacing."""
    cells: list[list[dict]] = [[line_words[0]]]
    for word in line_words[1:]:
        if word["x0"] - cells[-1][-1]["x1"] > _WORD_GAP:
            cells.append([word])
        else:
            cells[-1].append(word)
    return [
        (" ".join(w["text"] for w in cell), (cell[0]["x0"] + cell[-1]["x1"]) / 2)
        for cell in cells
    ]


def _borderless_tables(page) -> list[tuple[list[list[str]], str]]:
    words = page.extract_words()
    if not words:
        return []
    lines = _cluster_words_into_lines(words)
    per_line_cells = [_split_line_into_cells(line) for line in lines]

    # A run of consecutive lines that each split into >= 2 cells is a candidate table — plain
    # prose/address text almost never has a gap that wide anywhere in it, so those lines stay at
    # a single cell and break the run; the prose immediately before a run becomes its context_text
    # (same "nearby non-table text" convention as html_tables' preceding-text / xlsx_tables' sheet
    # title), since that's where this kind of statement names the vessel the run is for.
    runs: list[list[list[tuple[str, float]]]] = []
    contexts: list[str] = []
    # Parallel to runs/contexts — True when EVERY line skipped immediately before this run was a
    # pure divider/rule line (see _DIVIDER_LINE_RE), never real prose — used below to recognize a
    # short header-only run immediately followed by its data, split apart only by a printed rule.
    gap_is_divider_only: list[bool] = []
    preceding_text_parts: list[str] = []
    gap_has_prose = False
    current: list[list[tuple[str, float]]] = []
    for cells in per_line_cells:
        if len(cells) >= 2:
            if not current:
                contexts.append(" ".join(preceding_text_parts))
                gap_is_divider_only.append(bool(preceding_text_parts) and not gap_has_prose)
                preceding_text_parts = []
                gap_has_prose = False
            current.append(cells)
        else:
            if current:
                runs.append(current)
                current = []
            if cells:
                text = cells[0][0]
                preceding_text_parts.append(text)
                if not _DIVIDER_LINE_RE.match(text):
                    gap_has_prose = True
    if current:
        runs.append(current)

    # (rows, context_text, physical line count, original index into runs/gap_is_divider_only)
    assembled: list[tuple[list[list[str]], str, int, int]] = []
    for run_idx, (run, context_text) in enumerate(zip(runs, contexts)):
        if len(run) < 2:
            continue
        best = max(run, key=len)
        if len(best) < 3:
            continue
        col_centers = [center for _, center in best]
        rows = _merge_borderless_rows(run, col_centers)
        if rows:
            assembled.append((rows, context_text, len(run), run_idx))

    # A short run (<=2 physical lines, producing <=2 merged rows) immediately followed by a real
    # table, with nothing but a divider line between them, is a multi-line header that landed in
    # its own run rather than its data's — confirmed live 2026-12-09 on LIBJENG and Wrist Ship
    # Supply, whose header line(s) are followed by a printed rule ("___…", "---…", or a lone ".")
    # before the actual line items. Folded into the FOLLOWING table (not merged via
    # _merge_borderless_rows' own continuation logic, which has no notion of "this run is really
    # two logical pieces" and would misparse the result) so line_item_extractor's header-keyword
    # matching gets a chance to see header and data together at all; never folded across a gap
    # that also contained real prose, since that's far more likely to mean they're genuinely
    # unrelated blocks (e.g. a vessel-naming caption between two separate tables).
    results: list[tuple[list[list[str]], str]] = []
    i = 0
    while i < len(assembled):
        rows, context_text, line_count, run_idx = assembled[i]
        following = assembled[i + 1] if i + 1 < len(assembled) else None
        if (
            line_count <= 2
            and len(rows) <= 2
            and following is not None
            and following[3] == run_idx + 1  # truly adjacent runs, nothing filtered out between them
            and gap_is_divider_only[following[3]]
        ):
            next_rows, next_context, _, _ = following
            results.append((rows + next_rows, context_text or next_context))
            i += 2
            continue
        results.append((rows, context_text))
        i += 1
    return results


def _merge_borderless_rows(run: list[list[tuple[str, float]]], col_centers: list[float]) -> list[list[str]]:
    rows: list[list[str]] = []
    pending: list[str] | None = None
    continuations_used = 0
    for line_cells in run:
        bucket = ["" for _ in col_centers]
        for text, center in line_cells:
            nearest = min(range(len(col_centers)), key=lambda i: abs(col_centers[i] - center))
            bucket[nearest] = f"{bucket[nearest]} {text}".strip()

        if pending is None:
            pending = bucket
            continuations_used = 0
            continue

        if _ROW_ANCHOR_DATE_RE.search(bucket[0]):
            rows.append(pending)
            pending = bucket
            continuations_used = 0
        elif continuations_used < 1:
            for i, value in enumerate(bucket):
                if not value:
                    continue
                if pending[i] and pending[i][-1] in "-/.":
                    pending[i] += value
                elif pending[i]:
                    pending[i] += f" {value}"
                else:
                    pending[i] = value
            continuations_used += 1
        else:
            # Already absorbed this row's one allowed continuation line — a further non-date line
            # isn't part of the table at all (e.g. the totals/ageing-summary lines that follow a
            # borderless statement's line-item table), so stop here rather than appending garbage.
            break

    if pending is not None:
        rows.append(pending)
    return rows


def extract_all_tables(body_html: str, attachments: list[dict]) -> list[Table]:
    """Combines every table found in the email body and its extractable attachments. Same
    attachment type dispatch as the old attachment_to_text (PDF, .xlsx/.xlsm) — anything else is
    skipped (logged) since we have no structured reader for it."""
    tables = html_tables(body_html)
    for att in attachments:
        name = att["name"].lower()
        content_type = att["content_type"]
        if name.endswith(".pdf") or content_type == "application/pdf":
            tables.extend(pdf_tables(att["bytes"]))
        elif name.endswith((".xlsx", ".xlsm")) or "spreadsheetml" in content_type:
            tables.extend(xlsx_tables(att["bytes"]))
        else:
            log.info("Skipping attachment %s (%s) — unsupported type for table extraction", att["name"], content_type)
    return tables
