# ===========================================================================
# backend/app/services/smartpal_invoice_scraper/scraper.py
#
# Scrapes SmartPAL's Purchase > Transactions > Invoice Approval page
# (PurchasePALApp/Purchase/InvoiceList) — but unlike approved_invoice_scraper (which only reads
# the "Finally Approved" tab for the 4 AMNS-fleet vessels), this reads the "All" tab: confirmed
# live (2026-09-22) it returns EVERY invoice across EVERY vessel and EVERY status (Pending,
# Approved, Finally Approved, Disputed, Cancelled, Rejected — confirmed live tab labels) in one
# grid, each row carrying its own `status` field. So one sweep of "All" covers every status
# without needing to click through each status tab separately.
#
# This table (smartpal_invoice_entries) is the 1st-priority SOA reconciliation match source (see
# that model's docstring / soa_scraper/matching.py) — the point is to know an invoice's REAL
# current SmartPAL state, whatever vessel/vendor it belongs to, not just the AMNS Finally
# Approved subset approved_invoice_entries tracks for its own (unrelated) Paid/Not-Paid workflow.
#
# Shares the login session/auth.json with approved_invoice_scraper (same URL, same account —
# see APPROVED_INVOICE_AUTH_JSON) and reuses its generic Kendo-grid-paging helpers
# (_capture_next_grid_response/_advance_and_capture are pure functions with no AMNS-specific
# behavior) rather than duplicating ~40 lines of pagination logic that would otherwise drift.
# ===========================================================================
import json
import logging
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

from app.core.config import APPROVED_INVOICE_AUTH_JSON, settings
from app.db.session import SessionLocal
from app.models.smartpal_invoice_entry import SmartpalInvoiceEntry
from app.models.vessel import Vessel
from app.services.approved_invoice_scraper.generate_auth import run_automated_login
from app.services.approved_invoice_scraper.scraper import AMNS_VESSEL_NAMES, _advance_and_capture, _capture_next_grid_response
from app.services.pir_vessel_matcher import normalize_vessel_name
from app.services.soa_scraper.normalize import normalize_invoice_number

log = logging.getLogger(__name__)

_ALL_TAB_LABEL = "All"


def _num(v) -> Decimal | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _parse_date(v: str | None) -> date | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.split("T")[0]).date()
    except ValueError:
        return None


def _select_all_tab(page) -> None:
    """[SELECTOR] Same plain-clickable-text pattern as approved_invoice_scraper's tab
    selection, confirmed live 2026-09-22."""
    tab = page.locator(f"*:text-is('{_ALL_TAB_LABEL}')").first
    try:
        tab.click(timeout=10000)
    except PlaywrightTimeoutError:
        page.locator(f"text={_ALL_TAB_LABEL}").first.click(timeout=10000, force=True)
    page.wait_for_timeout(1000)


_DISPUTED_TAB_LABEL = "Disputed"


def _select_disputed_tab(page) -> None:
    tab = page.locator(f"*:text-is('{_DISPUTED_TAB_LABEL}')").first
    try:
        tab.click(timeout=10000)
    except PlaywrightTimeoutError:
        page.locator(f"text={_DISPUTED_TAB_LABEL}").first.click(timeout=10000, force=True)
    try:
        page.locator("#loading-container").wait_for(state="hidden", timeout=15000)
    except PlaywrightTimeoutError:
        pass
    page.wait_for_timeout(1000)
    _wait_for_grid_icons(page)


def _wait_for_grid_icons(page) -> None:
    """After a tab switch the date-widened grid (see _widen_invoice_date_range) can take well over
    the old fixed ~1s to render — confirmed live 2026-12-22: walking tabs without waiting found 0
    pending-list icons (0/88 disputed, 0/62 AMNS), while waiting for the first icon found all 25."""
    try:
        page.locator("a.pendinglistpopup1").first.wait_for(state="attached", timeout=60000)
    except PlaywrightTimeoutError:
        log.warning("[GRID]     No pending-list icons appeared within 60s of a tab switch.")


def _fetch_pending_list_history(page, smartpal_id: int, log_tag: str = "DISPUTE") -> list[dict]:
    """Confirmed live 2026-11-26: each grid row has its own "Show Pending Users" icon
    (`a.pendinglistpopup1`, `data-id` = the row's smartpal invoice id) — clicking it fires a GET
    to PurchasePALApp/api/ServiceRouter/GET?pData=docId=<id>&docType=0&pageType=INV_DEF, returning
    the invoice's full approval-workflow history (every status it's passed through, each with its
    own userName/actionDate/remarks, MOST RECENT FIRST — confirmed live 2026-11-30 against a real
    chain). A raw `page.request.get()` to that same URL 500s — it depends on several session-init
    headers (s_key, v_cmpid, etc.) set by the page's own JS, not reproducible from outside a real
    click — so this drives the actual icon click and captures the response, same "prefer a real
    click over guessing the API" stance as elsewhere in this codebase. Shared by
    _fetch_dispute_details (Disputed tab) and _scrape_amns_last_actions (Approved tab) — the icon/
    endpoint is generic to any status tab, only which tab is on-screen differs. Returns [] if the
    icon isn't on the current page or no matching response arrives in time. Best-effort closes the
    popup afterward regardless of outcome, so the grid is left usable for the next row."""
    icon = page.locator(f"a.pendinglistpopup1[data-id='{smartpal_id}']").first
    if icon.count() == 0:
        return []
    history: list[dict] = []
    try:
        with page.expect_response(
            lambda resp: resp.request.method == "GET"
            and "ServiceRouter" in resp.url
            and f"docId%3D{smartpal_id}%26" in resp.url,
            timeout=15000,
        ) as resp_info:
            icon.click(timeout=10000)
        history = json.loads(resp_info.value.text())
    except (PlaywrightTimeoutError, json.JSONDecodeError) as e:
        log.warning(f"[{log_tag}]  No Pending List history captured for invoice id={smartpal_id}: {e}")
    finally:
        try:
            page.locator("button:has-text('×'), .close, [aria-label='Close']").first.click(timeout=3000)
            page.wait_for_timeout(300)
        except Exception:
            pass
    return history


def _fetch_dispute_details(page, smartpal_id: int) -> dict | None:
    """Returns the entry whose OWN status is "Disputed" (who disputed it / when / remarks), or
    None if no history was captured or no such entry exists in it."""
    history = _fetch_pending_list_history(page, smartpal_id, log_tag="DISPUTE")
    for entry in history:
        if entry.get("status") == "Disputed":
            action_date = entry.get("actionDate")
            try:
                disputed_at = datetime.fromisoformat(action_date) if action_date else None
            except ValueError:
                disputed_at = None
            return {
                "disputed_by": entry.get("userName"),
                "disputed_at": disputed_at,
                "disputed_remarks": entry.get("remarks"),
            }
    return None


def _fetch_last_action(page, smartpal_id: int) -> dict | None:
    """Confirmed with the user 2026-11-30 — see SmartpalInvoiceEntry.last_actioned_by docstring.
    The history's own top-of-list entries can include a CURRENT "Pending" placeholder (whoever
    it's awaiting action from right now) with a null actionDate — that's not an action taken yet,
    so this skips straight to the first entry that actually HAS an actionDate, which (given the
    most-recent-first ordering) is the most recent real action taken on this invoice."""
    history = _fetch_pending_list_history(page, smartpal_id, log_tag="AMNS")
    entry = next((e for e in history if e.get("actionDate")), None)
    if not entry:
        return None
    try:
        actioned_at = datetime.fromisoformat(entry["actionDate"])
    except ValueError:
        actioned_at = None
    return {"last_actioned_by": entry.get("userName"), "last_actioned_at": actioned_at}


_APPROVED_TAB_LABEL = "Approved"


def _select_approved_tab(page) -> None:
    tab = page.locator(f"*:text-is('{_APPROVED_TAB_LABEL}')").first
    try:
        tab.click(timeout=10000)
    except PlaywrightTimeoutError:
        page.locator(f"text={_APPROVED_TAB_LABEL}").first.click(timeout=10000, force=True)
    try:
        page.locator("#loading-container").wait_for(state="hidden", timeout=15000)
    except PlaywrightTimeoutError:
        pass
    page.wait_for_timeout(1000)
    _wait_for_grid_icons(page)


def _scrape_amns_last_actions(page, target_ids: set[int]) -> dict[int, dict]:
    """Walks the Approved tab's full pager (fleet-wide, every vessel — confirmed live 2026-11-30
    this is ~500 rows / ~20 pages, not the ~2400-row All tab) fetching each AMNS-vessel row's
    approval-chain popup via _fetch_last_action, same mechanism _scrape_dispute_details already
    uses for the Disputed tab. Scoped to target_ids (the AMNS-vessel ids already collected from
    the All-tab row set by vesselName) — clicking through ~100-150 of those ~500 rows is cheap
    enough that walking the whole Approved tab beats trying to drive SmartPAL's own Vessel Name
    column filter widget (not confirmed live to actually narrow the server-side result set, unlike
    the date/category filters po_scraper.py already depends on).

    Confirmed live 2026-11-30: a full ~20-page walk clicking ~100+ icons in a row can crash the
    headless page outright partway through (a real Playwright "Page crashed" error, not a
    recoverable timeout) — unlike a single missed icon, that kills the page object itself, so
    nothing after the crash point can be collected regardless. Caught here (rather than left to
    propagate out to run()'s own try/except) so a crash on, say, page 15 still returns the ~70
    rows already collected from pages 1-14 instead of the caller's except throwing all of them
    away for the sake of the handful that weren't reached."""
    collected: dict[int, dict] = {}
    try:
        _select_approved_tab(page)

        while True:
            icons = page.locator("a.pendinglistpopup1")
            for i in range(icons.count()):
                data_id = icons.nth(i).get_attribute("data-id")
                if not data_id:
                    continue
                smartpal_id = int(data_id)
                if smartpal_id not in target_ids or smartpal_id in collected:
                    continue
                action = _fetch_last_action(page, smartpal_id)
                if action:
                    collected[smartpal_id] = action

            next_page_rows = _advance_and_capture(page)
            if next_page_rows is None:
                break
            page.wait_for_timeout(500)
    except Exception as e:
        log.error(
            f"[AMNS]     Approved-tab walk stopped early ({len(collected)}/{len(target_ids)} "
            f"collected so far): {e}"
        )

    return collected


_FINALLY_APPROVED_TAB_LABEL = "Finally Approved"
# Per-run cap on chain popups for the Vendor Orders ageing backfill — the chain is fixed once an
# invoice is Finally Approved, so each invoice is fetched once ever; a large first-run backlog
# drains over several runs rather than risking the page crash described in _scrape_amns_last_actions.
_AGEING_CHAIN_CAP = 400


def _chain_timestamps(history: list[dict]) -> dict:
    """registered_at / finally_approved_at from a Pending List chain (actionDate of the entry
    whose own status is "Registered" / "Finally Approved")."""
    out: dict = {}
    for status, key in (("Registered", "registered_at"), ("Finally Approved", "finally_approved_at")):
        entry = next((e for e in history if e.get("status") == status and e.get("actionDate")), None)
        if entry:
            try:
                out[key] = datetime.fromisoformat(entry["actionDate"])
            except ValueError:
                pass
    return out


def pending_ageing_ids(extra_ids: set[int] | None = None) -> set[int]:
    """Finally-Approved invoices still lacking an approval timestamp. Read from the DB (not just the
    rows of the current run) so invoices beyond where the list pager stops early still get
    targeted; `extra_ids` adds brand-new Finally-Approved rows from the current run."""
    db = SessionLocal()
    try:
        ids = {
            r[0]
            for r in db.query(SmartpalInvoiceEntry.smartpal_invoice_id)
            .filter(SmartpalInvoiceEntry.status == "Finally Approved", SmartpalInvoiceEntry.finally_approved_at.is_(None))
            .all()
        }
        done = {
            r[0]
            for r in db.query(SmartpalInvoiceEntry.smartpal_invoice_id).filter(SmartpalInvoiceEntry.finally_approved_at.isnot(None)).all()
        }
    finally:
        db.close()
    return (ids | (extra_ids or set())) - done


def _scrape_finally_approved_chains(page, target_ids: set[int]) -> dict[int, dict]:
    """Walks the Finally Approved tab fetching each target invoice's approval chain popup, keeping
    registered_at/finally_approved_at. Stops early (returning what it has) on a page crash or once
    _AGEING_CHAIN_CAP chains are collected. Unverified against the live tab label — see
    _FINALLY_APPROVED_TAB_LABEL; failures are logged and never abort the main invoice upsert."""
    collected: dict[int, dict] = {}
    try:
        tab = page.locator(f"*:text-is('{_FINALLY_APPROVED_TAB_LABEL}')").first
        tab.click(timeout=10000)
        try:
            page.locator("#loading-container").wait_for(state="hidden", timeout=15000)
        except PlaywrightTimeoutError:
            pass
        page.wait_for_timeout(1000)
        _wait_for_grid_icons(page)
        while len(collected) < _AGEING_CHAIN_CAP:
            icons = page.locator("a.pendinglistpopup1")
            for i in range(icons.count()):
                data_id = icons.nth(i).get_attribute("data-id")
                if not data_id:
                    continue
                sid = int(data_id)
                if sid not in target_ids or sid in collected:
                    continue
                ts = _chain_timestamps(_fetch_pending_list_history(page, sid, log_tag="AGEING"))
                if ts.get("finally_approved_at"):
                    collected[sid] = ts
                if len(collected) >= _AGEING_CHAIN_CAP:
                    break
            if len(collected) >= _AGEING_CHAIN_CAP or _advance_and_capture(page) is None:
                break
            page.wait_for_timeout(500)
    except Exception as e:
        log.error(f"[AGEING]   Finally-Approved walk stopped early ({len(collected)}/{len(target_ids)} collected): {e}")
    return collected


def _scrape_dispute_details(page, disputed_ids: set[int]) -> dict[int, dict]:
    """Switches to the Disputed tab (a small ~100-row subset, not the full ~2400-row All tab) and
    pages through it, fetching each row's dispute history via _fetch_dispute_details. Keyed by
    smartpal_invoice_id so the caller can merge results back into the main All-tab row set."""
    collected: dict[int, dict] = {}
    _select_disputed_tab(page)

    while True:
        icons = page.locator("a.pendinglistpopup1")
        for i in range(icons.count()):
            data_id = icons.nth(i).get_attribute("data-id")
            if not data_id:
                continue
            smartpal_id = int(data_id)
            if smartpal_id not in disputed_ids or smartpal_id in collected:
                continue
            detail = _fetch_dispute_details(page, smartpal_id)
            if detail:
                collected[smartpal_id] = detail

        next_page_rows = _advance_and_capture(page)
        if next_page_rows is None:
            break
        page.wait_for_timeout(500)

    return collected


# SmartPAL date format (DD-Mon-YYYY), confirmed live 2026-11-23 from the captured request body's
# own 'fromDate'/'toDate' fields. Matches po_scraper.py's 2025 backfill start — same "every PR/PO/
# invoice from here onward" scope, not a narrower rolling window.
_WIDE_FROM_DATE = "01-Jul-2025"


def _widen_invoice_date_range(route) -> None:
    """Confirmed live 2026-11-23: a fresh automated login lands on this page with its OWN default
    date filter already applied — a rolling 3-month window ('fromDate': '23-Aug-2026', 'toDate':
    '23-Nov-2026', captured the same day) — NOT "every invoice ever" as this scraper's own
    docstring assumed. Since every run does a brand-new login (see run()), every single scheduled
    run has been silently scoped to only the last ~3 months: any invoice older than that sitting
    in Pending/Approved status was invisible and never had its status refreshed, which is the
    real root cause behind the TSI/TA Pending dashboard's count mismatches against SmartPAL's own
    UI. Intercepts every gridServerOperations POST (the initial "All" tab click AND every
    subsequent pager "next page" click both go through here) and rewrites fromDate before it
    reaches the server — this is cheaper and more robust than trying to drive the page's own date
    picker widget, and applies uniformly across pagination without re-deriving it per page."""
    request = route.request
    if request.method != "POST" or not request.post_data or "gridServerOperations" not in request.post_data:
        route.continue_()
        return
    try:
        body = json.loads(request.post_data)
    except json.JSONDecodeError:
        route.continue_()
        return
    if "fromDate" in body and body["fromDate"] != _WIDE_FROM_DATE:
        body["fromDate"] = _WIDE_FROM_DATE
        route.continue_(post_data=json.dumps(body))
    else:
        route.continue_()


def _extract_rows(page) -> list[dict]:
    all_rows: list[dict] = []

    # Diagnostic added 2026-11-23: the live SmartPAL UI's Invoice List page shows its own
    # From/To Date and Category filter widgets, separate from the status tabs — this scraper has
    # never touched either, just clicking "All" and trusting whatever filter state the page
    # happens to have (fresh login's own default, not necessarily "every invoice ever"). Confirmed
    # with the user 2026-11-23: a fresh scrape's own captured total_count (2371) came in far below
    # SmartPAL's own live "All" tab count (3966) — logging the exact request body used here will
    # show whether a narrower date range or category filter is silently in effect.
    captured_body: dict = {}

    def _on_request(req):
        if req.method == "POST" and "ServiceRouter" in req.url and req.post_data and "gridServerOperations" in req.post_data:
            try:
                captured_body["body"] = json.loads(req.post_data)
            except json.JSONDecodeError:
                pass

    page.on("request", _on_request)
    first_page_rows = _capture_next_grid_response(page, lambda: _select_all_tab(page))
    page.remove_listener("request", _on_request)
    if captured_body.get("body"):
        filter_keys = {k: v for k, v in captured_body["body"].items() if k != "gridServerOperations"}
        log.info(f"[GRID]     Captured request filter fields: {filter_keys}")

    all_rows.extend(first_page_rows)
    total_count = first_page_rows[0]["totalCount"] if first_page_rows else 0
    log.info(f"[GRID]     All: {total_count} total invoice(s) across every vessel/status, page 1 → {len(first_page_rows)} row(s).")

    page_num = 1
    while len(all_rows) < total_count:
        page_rows = _advance_and_capture(page)
        if page_rows is None:
            log.warning(
                f"[GRID]     Pager 'next' unavailable/disabled after {len(all_rows)}/{total_count} rows collected — "
                "stopping here rather than looping forever."
            )
            break
        all_rows.extend(page_rows)
        page_num += 1
        log.info(f"[GRID]     Page {page_num} → {len(page_rows)} row(s) ({len(all_rows)}/{total_count} total so far).")

    return all_rows


def run() -> None:
    log.info("=" * 60)
    log.info("  SmartPAL Invoice (all statuses/vessels) scrape — starting")
    log.info("=" * 60)

    # Same short-session stance as approved_invoice_scraper — always regenerate rather than
    # assume a saved auth.json is still good.
    run_automated_login()

    db = SessionLocal()
    total_inserted = total_updated = total_errors = 0

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=settings.mariapps_headless)
            context = browser.new_context(storage_state=str(APPROVED_INVOICE_AUTH_JSON))
            page = context.new_page()
            page.route(re.compile("ServiceRouter"), _widen_invoice_date_range)

            log.info(f"[NAV]      Navigating to: {settings.approved_invoice_list_url}")
            page.goto(settings.approved_invoice_list_url, wait_until="load", timeout=60000)

            if "Account/Index" in page.url or "Sign in" in page.title():
                log.error("[NAV]      Session did not stick — landed back on the login page. Aborting.")
                browser.close()
                db.close()
                return

            page.wait_for_timeout(2000)
            rows = _extract_rows(page)

            # A genuine 0-row result across every vessel/status is practically impossible for
            # this fleet (thousands of invoices exist) — confirmed live 2026-11-22: a run can
            # silently report "0 total invoice(s)" with no error at all (the "All" tab click
            # apparently raced the page still loading, same class of timing issue as the vendor
            # attachments popup elsewhere in this codebase), which previously left every
            # existing row's status stale with zero visibility that anything went wrong. Reload
            # and retry the whole capture once before giving up, rather than trusting a bare 0.
            if not rows:
                log.warning(
                    "[GRID]     0 invoice rows returned — almost certainly a page-load race, not "
                    "reality. Reloading and retrying the capture once."
                )
                page.reload(wait_until="load", timeout=60000)
                page.wait_for_timeout(3000)
                rows = _extract_rows(page)

            disputed_ids = {row["id"] for row in rows if row.get("status") == "Disputed" and row.get("id") is not None}
            dispute_details: dict[int, dict] = {}
            if disputed_ids:
                log.info(f"[DISPUTE]  Fetching dispute details for {len(disputed_ids)} disputed invoice(s)...")
                try:
                    dispute_details = _scrape_dispute_details(page, disputed_ids)
                except Exception as e:
                    log.error(f"[DISPUTE]  Failed to scrape dispute details: {e} — continuing without them.")
                log.info(
                    f"[DISPUTE]  Captured dispute details for {len(dispute_details)}/{len(disputed_ids)} disputed invoice(s)."
                )

            amns_approved_ids = {
                row["id"]
                for row in rows
                if row.get("status") == "Approved"
                and (row.get("vesselName") or "").strip() in AMNS_VESSEL_NAMES
                and row.get("id") is not None
            }
            last_actions: dict[int, dict] = {}
            if amns_approved_ids:
                log.info(f"[AMNS]     Fetching last-action details for {len(amns_approved_ids)} AMNS-vessel Approved invoice(s)...")
                try:
                    last_actions = _scrape_amns_last_actions(page, amns_approved_ids)
                except Exception as e:
                    log.error(f"[AMNS]     Failed to scrape AMNS last-action details: {e} — continuing without them.")
                log.info(
                    f"[AMNS]     Captured last-action details for {len(last_actions)}/{len(amns_approved_ids)} invoice(s)."
                )

            ageing_chains: dict[int, dict] = {}
            fa_ids = pending_ageing_ids(extra_ids={r["id"] for r in rows if r.get("status") == "Finally Approved" and r.get("id") is not None})
            if fa_ids:
                log.info(f"[AGEING]   Fetching approval chains for {len(fa_ids)} Finally-Approved invoice(s) (cap {_AGEING_CHAIN_CAP}/run)...")
                # Fresh page: after the All-tab pager walk the grid state is unreliable for tab
                # switches + popup clicks (confirmed live 2026-12-22 — 0 chains captured in-run,
                # same click works on a freshly loaded page).
                ageing_page = context.new_page()
                ageing_page.route(re.compile("ServiceRouter"), _widen_invoice_date_range)
                ageing_page.goto(settings.approved_invoice_list_url, wait_until="load", timeout=60000)
                ageing_page.wait_for_timeout(4000)
                ageing_chains = _scrape_finally_approved_chains(ageing_page, fa_ids)
                log.info(f"[AGEING]   Captured {len(ageing_chains)} chain(s).")

            browser.close()

        if not rows:
            log.error(
                "[GRID]     Still 0 invoice rows after retry — aborting without touching existing "
                "data. This is a scrape failure, not reality; investigate rather than re-running "
                "blindly (existing smartpal_invoice_entries rows are untouched and may now be stale)."
            )
            return

        log.info(f"[GRID]     {len(rows)} total invoice row(s) fetched (all vessels, all statuses).")

        # Exact normalized match only (same conservative stance as SOA ingest's vessel
        # resolution) — no substring/fuzzy guessing here, since a wrong match would corrupt the
        # SOA reconciliation match source. Rows with no confident match keep vessel_id NULL.
        vessel_cache = {normalize_vessel_name(name): vid for name, vid in db.query(Vessel.name, Vessel.id).all()}

        for row in rows:
            smartpal_id = row.get("id")
            if smartpal_id is None:
                total_errors += 1
                continue

            try:
                invoice_no = row.get("invoiceNo")
                vessel_name = (row.get("vesselName") or "").strip() or None
                values = {
                    "invoice_no": invoice_no,
                    "invoice_no_normalized": normalize_invoice_number(invoice_no) if invoice_no else None,
                    "vendor_invoice_no": row.get("vendorInvoiceNo"),
                    "vendor_name": (row.get("vendorName") or "").strip() or None,
                    "vessel_name": vessel_name,
                    "vessel_id": vessel_cache.get(normalize_vessel_name(vessel_name)) if vessel_name else None,
                    "amount": _num(row.get("invoiceAmount")),
                    "currency_code": row.get("invoiceCurrency"),
                    "invoice_date": _parse_date(row.get("invDate")),
                    "status": row.get("status"),
                    "paid_status": row.get("paidStatus"),
                    "po_nos": row.get("poNos"),
                    "category_name": row.get("categoryName"),
                    "raw_json": row,
                }
                if row.get("status") == "Disputed":
                    dispute = dispute_details.get(smartpal_id)
                    if dispute:
                        values["disputed_by"] = dispute["disputed_by"]
                        values["disputed_at"] = dispute["disputed_at"]
                        values["disputed_remarks"] = dispute["disputed_remarks"]

                # Refreshed every run (not sticky like disputed_by above) — an AMNS invoice that's
                # moved on from "Approved" since the last scrape must have these cleared, not left
                # showing a stale actor from while it was still Approved.
                action = last_actions.get(smartpal_id) if smartpal_id in amns_approved_ids else None
                values["last_actioned_by"] = action["last_actioned_by"] if action else None
                values["last_actioned_at"] = action["last_actioned_at"] if action else None

                values.update(ageing_chains.get(smartpal_id, {}))

                existing = db.query(SmartpalInvoiceEntry).filter(
                    SmartpalInvoiceEntry.smartpal_invoice_id == smartpal_id
                ).first()
                if existing:
                    for field, value in values.items():
                        setattr(existing, field, value)
                    total_updated += 1
                else:
                    db.add(SmartpalInvoiceEntry(smartpal_invoice_id=smartpal_id, **values))
                    total_inserted += 1
                db.commit()
            except Exception as e:
                db.rollback()
                total_errors += 1
                log.error(f"[SAVE]     Failed to upsert invoice id={smartpal_id}: {e}")
    finally:
        db.close()

    log.info("=" * 60)
    log.info(f"  SmartPAL Invoice scrape complete — inserted={total_inserted} updated={total_updated} errors={total_errors}")
    log.info("=" * 60)

    # Freshly-scraped SmartPAL data can flip a SOA line item's match result (e.g. an invoice
    # that was previously "No Match" now exists here) — refresh immediately rather than waiting
    # for the next SOA mail poll or a manual "Rematch Now" click.
    from app.services.payment_matching import relink_payments

    db = SessionLocal()
    try:
        relink_payments(db)
    except Exception as e:
        log.error(f"[PMT]      Relinking payments after invoice scrape failed: {e}")
    finally:
        db.close()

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
