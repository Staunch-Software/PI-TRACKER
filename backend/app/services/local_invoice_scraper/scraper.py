# ===========================================================================
# backend/app/services/local_invoice_scraper/scraper.py
#
# Scrapes SmartPAL's "Local Invoice Approval" page (Accounts > Local Invoice Approval,
# AccountsPALApp/Accounts/LocalInvoiceApproval) — invoices registered WITHOUT a purchase order.
# Confirmed live 2026-12-01: almost entirely company-level/overhead invoices (travel agents,
# RightShip, Staunch Technologies' own SaaS invoice), vessel_name null on nearly every row, across
# 3 categories the page's own Category dropdown exposes (NPO "Invoice Without Order", TPR
# "...(Problematic)", LCL "Local Invoice" — only NPO had any rows live, but all three are cheap to
# check every run). See app/models/local_invoice_entry.py docstring for why this is a new SOA
# reconciliation match source.
#
# Reuses pir_scraper's login session (MARIAPPS_AUTH_JSON / run_automated_login) — same SSO
# domain-wide session every other SmartPAL scraper shares (see smartpal_invoice_scraper.py).
#
# This page's own grid response is the {"result": [...], "isError": ..., ...} envelope (each row
# also carrying its own "totalCount") — NOT the bare-array shape approved_invoice_scraper.py's
# Purchase-module grid returns, so pagination here is written natively rather than reusing that
# module's _capture_next_grid_response/_advance_and_capture helpers.
# ===========================================================================
import json
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

from app.core.config import MARIAPPS_AUTH_JSON, settings
from app.db.session import SessionLocal
from app.models.local_invoice_entry import LocalInvoiceEntry
from app.models.vessel import Vessel
from app.services.pir_scraper.generate_auth import run_automated_login
from app.services.pir_vessel_matcher import normalize_vessel_name
from app.services.soa_scraper.normalize import normalize_invoice_number

log = logging.getLogger(__name__)

# The page's own category codes (confirmed live 2026-12-01 via the ddlCategory Kendo dropdown's
# data source: {"code":"NPO","text":"INVOICE WITHOUT ORDER"}, {"code":"TPR","text":"... (Problematic)"},
# {"code":"LCL","text":"LOCAL INVOICE"}).
_CATEGORY_CODES = ["NPO", "TPR", "LCL"]

# Same "the app's own default window is far narrower than 'everything'" gotcha documented in
# smartpal_invoice_scraper.py's _widen_invoice_date_range — confirmed live 2026-12-01 this page's
# own default FromDate was a ~2-month rolling window, not every invoice ever registered. Matches
# the other scrapers' 2025 backfill start.
_WIDE_FROM_DATE = "01-Jul-2025"

_GRID_RESPONSE_PREDICATE = (
    lambda resp: resp.request.method == "POST"
    and "ServiceRouter" in resp.url
    and resp.request.post_data is not None
    and "gridServerOperations" in resp.request.post_data
)


def _num(v) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def _parse_date(v) -> date | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v)).date()
    except ValueError:
        return None


def _widen_date_range(route) -> None:
    request = route.request
    if request.method != "POST" or not request.post_data or "gridServerOperations" not in request.post_data:
        route.continue_()
        return
    try:
        body = json.loads(request.post_data)
    except json.JSONDecodeError:
        route.continue_()
        return
    if body.get("FromDate") != _WIDE_FROM_DATE:
        body["FromDate"] = _WIDE_FROM_DATE
        route.continue_(post_data=json.dumps(body))
    else:
        route.continue_()


def _select_category(page, code: str) -> list[dict]:
    """Switches the Category Kendo dropdown to `code` and captures the resulting grid response,
    then pages through the rest via the real 'next page' pager control (same Kendo widget as
    elsewhere in this codebase) if this category ever grows past one page — confirmed live
    2026-12-01 a raw synthetic POST to this endpoint 500s outside a real page interaction (missing
    session-init headers the page's own JS sets), same "drive the real UI, don't guess the
    request" stance as pir_scraper.py/smartpal_invoice_scraper.py."""
    with page.expect_response(_GRID_RESPONSE_PREDICATE, timeout=20000) as resp_info:
        page.evaluate(
            """(code) => {
                const dd = jQuery('#ddlCategory').data('kendoDropDownList');
                dd.value(code);
                dd.trigger('change');
            }""",
            code,
        )
    data = resp_info.value.json()
    if data.get("isError"):
        log.error(f"[GRID]     Category {code} returned an API error: {data}")
        return []
    rows = data.get("result") or []
    total_count = rows[0]["totalCount"] if rows else 0
    all_rows = list(rows)

    while len(all_rows) < total_count:
        next_btn = page.locator("a.k-pager-nav[title='Go to the next page'], .k-pager-nav .k-i-arrow-e").first
        if next_btn.count() == 0:
            break
        classes = next_btn.evaluate("el => (el.closest('a') || el).className") or ""
        if "k-state-disabled" in classes:
            break
        try:
            with page.expect_response(_GRID_RESPONSE_PREDICATE, timeout=20000) as resp_info2:
                next_btn.click(timeout=15000)
            page_data = resp_info2.value.json()
        except PlaywrightTimeoutError:
            log.warning(
                f"[GRID]     Category {code} — pager 'next' click timed out, "
                f"stopping at {len(all_rows)}/{total_count}."
            )
            break
        page_rows = page_data.get("result") or []
        if not page_rows:
            break
        all_rows.extend(page_rows)
        page.wait_for_timeout(300)

    return all_rows


def _scrape() -> dict[str, list[dict]]:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=settings.mariapps_headless)
        context = browser.new_context(storage_state=str(MARIAPPS_AUTH_JSON), viewport={"width": 1600, "height": 1000})
        page = context.new_page()
        page.route("**/ServiceRouter/**", _widen_date_range)

        log.info(f"[NAV]      Navigating to: {settings.local_invoice_approval_url}")
        page.goto(settings.local_invoice_approval_url, wait_until="load", timeout=60000)

        if "Account/Index" in page.url or "Sign in" in page.title():
            browser.close()
            raise RuntimeError("Session expired / not authenticated — SmartPAL bounced to the login page.")

        # Kendo's backing <input id="ddlCategory"> is deliberately display:none (the widget
        # renders its own styled dropdown beside it) — confirmed live 2026-12-01 this reliably
        # times out against Playwright's default "visible" wait state, so wait for "attached"
        # instead, same as elsewhere in this codebase when a Kendo widget's real control isn't
        # the visible element.
        page.wait_for_selector("#ddlCategory", state="attached", timeout=30000)
        page.wait_for_timeout(2000)

        rows_by_category: dict[str, list[dict]] = {}
        for code in _CATEGORY_CODES:
            rows = _select_category(page, code)
            log.info(f"[GRID]     Category {code}: {len(rows)} row(s).")
            if rows:
                rows_by_category[code] = rows

        browser.close()
    return rows_by_category


def run() -> None:
    log.info("=" * 60)
    log.info("  SmartPAL Local Invoice Approval scrape — starting")
    log.info("=" * 60)

    if not MARIAPPS_AUTH_JSON.exists():
        log.info("[AUTH]     No saved session found — running automated login first.")
        run_automated_login()

    db = SessionLocal()
    total_inserted = total_updated = total_errors = 0

    try:
        # Same "each retry attempt gets its own `with sync_playwright()` block" stance as
        # pir_scraper.py/po_scraper.py — Playwright's sync API doesn't support a second driver
        # while an outer one is still open, even after closing its browser.
        try:
            rows_by_category = _scrape()
        except RuntimeError as e:
            if "expired" not in str(e).lower() and "not authenticated" not in str(e).lower():
                raise
            log.warning(f"[AUTH]     {e} Re-authenticating and retrying once.")
            run_automated_login()
            rows_by_category = _scrape()

        all_rows = [(code, row) for code, rows in rows_by_category.items() for row in rows]
        log.info(
            f"[GRID]     {len(all_rows)} total local invoice row(s) fetched across "
            f"{len(rows_by_category)} categor(y/ies) with data."
        )

        vessel_cache = {normalize_vessel_name(name): vid for name, vid in db.query(Vessel.name, Vessel.id).all()}

        for category_code, row in all_rows:
            smartpal_id = row.get("invoiceId")
            if smartpal_id is None:
                total_errors += 1
                continue
            try:
                invoice_no = row.get("invoiceNo")
                vessel_name = (row.get("vesselName") or "").strip() or None
                values = {
                    "invoice_no": invoice_no,
                    "invoice_no_normalized": normalize_invoice_number(invoice_no) if invoice_no else None,
                    "vendor_invoice_no": row.get("supInvNo"),
                    "vendor_name": (row.get("supplier") or "").strip() or None,
                    "vessel_name": vessel_name,
                    "vessel_id": vessel_cache.get(normalize_vessel_name(vessel_name)) if vessel_name else None,
                    "amount": _num(row.get("amount")),
                    "currency_code": row.get("currency"),
                    "invoice_date": _parse_date(row.get("invDate")),
                    "due_date": _parse_date(row.get("dueDate")),
                    "status": row.get("currentStatus"),
                    "category_code": category_code,
                    "raw_json": row,
                }
                existing = db.query(LocalInvoiceEntry).filter(
                    LocalInvoiceEntry.smartpal_invoice_id == smartpal_id
                ).first()
                if existing:
                    for field, value in values.items():
                        setattr(existing, field, value)
                    total_updated += 1
                else:
                    db.add(LocalInvoiceEntry(smartpal_invoice_id=smartpal_id, **values))
                    total_inserted += 1
                db.commit()
            except Exception as e:
                db.rollback()
                total_errors += 1
                log.error(f"[SAVE]     Failed to upsert local invoice id={smartpal_id}: {e}")
    finally:
        db.close()

    log.info("=" * 60)
    log.info(
        f"  Local Invoice Approval scrape complete — "
        f"inserted={total_inserted} updated={total_updated} errors={total_errors}"
    )
    log.info("=" * 60)

    # Freshly-scraped data can flip a SOA line item's match result — refresh immediately rather
    # than waiting for the next SOA mail poll or a manual "Rematch Now" click (same stance as
    # smartpal_invoice_scraper.py).
    from app.services.soa_scraper.matching import rematch_all_current_line_items

    db = SessionLocal()
    try:
        log.info("Running SOA match pass...")
        rematch_all_current_line_items(db)
    finally:
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    run()
