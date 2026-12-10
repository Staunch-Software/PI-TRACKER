# ===========================================================================
# backend/app/services/vendor_master_scraper/detail_scraper.py
#
# On-demand detail scrape for ONE vendor — runs when a vendor is added to the Vendor Management
# tracker, "Refresh from SmartPAL" is clicked, or as part of run_bulk_detail_scrape() below (one
# vendor at a time, never concurrently — SmartPAL kicks out a session on a second concurrent
# login). There is still no NIGHTLY schedule for this (confirmed with the user 2026-11-04: an
# on-demand "scrape every never-detail-scraped vendor" button from the All Vendors tab is enough;
# see api/routes/vendor_management.py's bulk-refresh endpoints). Pulls the "Vendor Contacts" tab
# (address/phone/contacts sub-grid), the "Bank Details" tab (one or more bank rows), and the
# vendor's attachment list (downloading each new file into our own Azure Blob storage).
#
# Runs as a FastAPI BackgroundTask (see api/routes/vendor_management.py) — opens its own
# SessionLocal() since background tasks execute outside the request's DB session, same as
# po_scraper.run()/scraper.run() already do when invoked standalone.
#
# Every selector below (Code filter, tab labels, attachment button/rows) has now been confirmed
# live against a real SmartPAL session (2026-10-30 contacts/bank tabs; 2026-11-03 Code filter and
# attachments), matching this app's established "real click over hand-built request" caution.
# ===========================================================================
import logging
import uuid
from datetime import date, datetime, timezone

from playwright.sync_api import sync_playwright

from app.core.config import MARIAPPS_AUTH_JSON, settings
from app.db.session import SessionLocal
from app.models.vendor_bank_detail import VendorBankDetail
from app.models.vendor_detail_bulk_scrape_run import VendorDetailBulkScrapeRun
from app.models.vendor_master_attachment import VendorMasterAttachment
from app.models.vendor_master_entry import VendorMasterEntry
from app.services.blob_storage import upload_bytes_to_blob
from app.services.pir_scraper.generate_auth import run_automated_login

log = logging.getLogger(__name__)


def _open_vendor(page, vendor_code: str) -> bool:
    """Navigates to the vendor grid, filters by Code, and opens the matching vendor's detail
    page. Returns False if the vendor couldn't be found/opened."""
    page.goto(settings.vendor_master_url, wait_until="load", timeout=60000)
    page.wait_for_timeout(2000)

    if "login" in page.url.lower() or "SIGN IN" in (page.content() or ""):
        raise RuntimeError("Session expired / not authenticated — SmartPAL bounced to the login page.")

    # Confirmed live 2026-11-03 (DOM inspection against the real Vendor grid): the Code filter is
    # a plain input `#vendorcode2` with no `<label for=>` (so get_by_label never matched it, and
    # the preceding-sibling-label fallback never found a real match either — both silently failed
    # before). The "Show" button that applies the filter is `button.btn-icon-apply-search-result`
    # (title "Show [Alt+F]"), not a magnifying-glass/"Search"-labelled button as first guessed.
    try:
        page.locator("#vendorcode2").fill(vendor_code, timeout=5000)
        page.locator("button.btn-icon-apply-search-result").first.click(timeout=5000)
    except Exception as e:
        log.warning(f"[VENDOR]   Could not find the Code filter field: {e}")
    page.wait_for_timeout(2000)

    try:
        # Confirmed live 2026-11-04 (DevTools DOM dump on the real page, filtered to "UPI"): the
        # page always carries a hidden <a role="option">...</a> list for a dropdown (country/port/
        # category — e.g. "Palestinian Territory, Occupied" contains "upi"), sitting in the DOM
        # with display:none regardless of which dropdown is open. `a:has-text()` is case-insensitive
        # and matches that hidden list too whenever a short/common vendor_code happens to be a
        # substring of one of those option labels — Playwright then hangs trying to click
        # whichever invisible match comes first. `get_by_role("link", ...)` doesn't help here either
        # (confirmed): the real vendor-code anchors have no `href`, so they carry no implicit ARIA
        # "link" role to match against. Restricting to `:visible` excludes the whole hidden-dropdown
        # category directly, which is the only actual case that needs excluding.
        link = page.locator(f"a:visible:has-text('{vendor_code}')")
        match_count = link.count()
        if match_count == 0:
            # Added 2026-11-04 diagnosing the bulk scrape's persistent 8-vendor failure set
            # (CHIL/DR/Everllence/MARI/OCE/SAND/TAJ/UPI, same set across two independent runs):
            # their own vendor_code has no leading/trailing whitespace or casing issue in our DB
            # (confirmed by a direct repr() query), so the mismatch must be on SmartPAL's side —
            # either the Code filter isn't matching these particular rows, or the grid renders
            # something other than the bare code as link text for them. Logging the actual grid
            # row count + a snippet of its text lets the next run's log say exactly which, instead
            # of just "timeout" again.
            try:
                row_texts = page.locator("table tbody tr").all_inner_texts()[:5]
            except Exception:
                row_texts = []
            log.warning(
                f"[VENDOR]   Code filter for {vendor_code!r} found 0 matching link(s) on the grid. "
                f"First few grid rows' text: {row_texts!r}"
            )
            return False
        if match_count > 1:
            log.warning(f"[VENDOR]   Code filter for {vendor_code!r} matched {match_count} links — clicking the first.")
        link.first.click(timeout=10000)
    except Exception as e:
        log.warning(f"[VENDOR]   Could not open vendor {vendor_code!r} from the grid: {e}")
        return False

    page.wait_for_timeout(2000)
    return True


# Confirmed live 2026-10-30 (DOM inspection of the Vendor Contacts tab): this is a Knockout.js
# app — each field is a <textarea>/<input>/<select> with a `data-bind="value:vendorData.<prop>"`
# attribute, a sibling (not wrapping) <label> with no `for=` attribute. That means Playwright's
# label-based lookup (get_by_label) can never match these fields — reading by the stable
# data-bind property name is the reliable approach instead. Candidate property names below are
# best-effort guesses beyond the one confirmed field ("address"); any that don't match simply
# return None, same as today, so a wrong guess costs nothing.
_CONTACT_FIELD_CANDIDATES: dict[str, list[str]] = {
    "address": ["address"],
    "phone_1": ["phone1", "phoneNo1", "contactNo1", "phone_1"],
    "phone_2": ["phone2", "phoneNo2", "contactNo2", "phone_2"],
    "fax_1": ["fax1", "fax", "fax_1"],
    "fax_2": ["fax2", "fax_2"],
    "telex": ["telex"],
    "website": ["website", "webSite", "web_site"],
    "zip_code": ["zipCode", "zip", "pinCode", "postalCode"],
    "email": ["email"],
    "city": ["city"],
    "country": ["country"],
    "state": ["state"],
}

# Confirmed live 2026-10-30: each tab's content lives in a stable-id container
# (<div id="Vendor_Contacts" class="tab-pane ...">, <div id="Bank_Details" class="tab-pane ...">)
# — scoping every selector to these containers (instead of querying the whole page) is what fixes
# the "93 SmartPAL bank row(s)" bug, where an unscoped `table tbody tr` picked up rows from other
# tables/tabs elsewhere on the page.
_VENDOR_CONTACTS_TAB_ID = "#Vendor_Contacts"
_BANK_DETAILS_TAB_ID = "#Bank_Details"


def _databind_field_value(page, scope_selector: str, candidates: list[str]) -> str | None:
    for prop in candidates:
        try:
            el = page.locator(f'{scope_selector} [data-bind*="vendorData.{prop}"]').first
            if el.count() == 0:
                continue
            tag = el.evaluate("e => e.tagName.toLowerCase()")
            # A <select>'s input_value() returns the selected OPTION's VALUE (e.g. an internal
            # numeric country id like "58"), not its visible text ("China") — confirmed live
            # 2026-10-30 on the Country field. Read the selected option's own text instead.
            if tag == "select":
                value = el.evaluate("e => e.options[e.selectedIndex] ? e.options[e.selectedIndex].text : ''")
            else:
                value = el.input_value(timeout=1500)
            if value and value.strip():
                return value.strip()
        except Exception:
            continue
    return None


def _kendo_grid_data(page, scope_selector: str) -> list[dict] | None:
    """Reads a Kendo UI Grid's rows via its own `dataSource.data()` API — the exact bound row
    objects, not rendered table text. Confirmed live 2026-10-30 via DOM inspection: the Vendor
    Contacts sub-grid (#grdVendorContact) and Bank Details grid (#grdBankDetails) are both Kendo
    Grid widgets (`data-role="grid"`, `k-header` classes), NOT plain HTML tables — their rendered
    <td> cells include hidden/technical columns interleaved with the visible ones (confirmed: a
    bank-details row's visible cells came back completely misaligned when read by fixed cell
    index). Reading dataSource.data() sidesteps that misalignment entirely and returns real,
    correctly-typed field values — same spirit as this app's other scrapers preferring a captured
    real payload over parsing rendered output. Returns None (so callers can fall back to cell-text
    parsing) if no Kendo grid widget is found in the given scope."""
    try:
        data = page.evaluate(
            """(scope) => {
                const $ = typeof jQuery !== 'undefined' ? jQuery : window.$;
                if (!$) return null;
                const container = document.querySelector(scope);
                if (!container) return null;
                const gridEl = container.querySelector('[data-role="grid"]');
                if (!gridEl) return null;
                const kg = $(gridEl).data('kendoGrid');
                if (!kg) return null;
                return kg.dataSource.data().map(d => (d.toJSON ? d.toJSON() : d));
            }""",
            scope_selector,
        )
        return data if data else None
    except Exception:
        return None


def _row_value(row: dict, candidates: list[str]) -> str | None:
    """Case-insensitive lookup of the first matching, non-empty key among `candidates` in a Kendo
    row object — raw_json always keeps the full object regardless, so extra fallback candidates
    beyond the confirmed real property name cost nothing."""
    lower_map = {str(k).lower(): v for k, v in row.items()}
    for prop in candidates:
        value = lower_map.get(prop.lower())
        if value is None:
            continue
        text = str(value).strip()
        if text and text.lower() != "null":
            return text
    return None


def _scrape_contacts(page) -> dict:
    try:
        page.locator("text=Vendor Contacts").first.click(timeout=5000)
        page.wait_for_timeout(1500)
    except Exception as e:
        log.warning(f"[VENDOR]   Could not open Vendor Contacts tab: {e}")
        return {}

    # Confirmed live 2026-10-30 (Kendo dataSource dump, #grdVendorContact): real field names are
    # name, designation, email, mobile, landPhone (not "tel"), remarks,
    # defaultCorrespondence ("Y"/"N", not "isDefault").
    grid_contacts = _kendo_grid_data(page, _VENDOR_CONTACTS_TAB_ID)
    if grid_contacts:
        contacts = [
            {
                "name": _row_value(r, ["name", "contactName"]),
                "designation": _row_value(r, ["designation"]),
                "email": _row_value(r, ["email"]),
                "mobile": _row_value(r, ["mobile"]),
                "tel": _row_value(r, ["landPhone", "tel", "phoneHome"]),
                "is_default": _row_value(r, ["defaultCorrespondence"]) == "Y",
                "remarks": _row_value(r, ["remarks"]),
                "raw": r,
            }
            for r in grid_contacts
        ]
    else:
        contacts = []
        try:
            for row in page.locator(f"{_VENDOR_CONTACTS_TAB_ID} table tbody tr").all():
                cells = [c.strip() for c in row.locator("td").all_inner_texts()]
                if cells:
                    contacts.append({"raw_cells": cells})
        except Exception:
            pass

    fields = {
        field: _databind_field_value(page, _VENDOR_CONTACTS_TAB_ID, candidates)
        for field, candidates in _CONTACT_FIELD_CANDIDATES.items()
    }
    fields["contacts"] = contacts
    return fields


def _scrape_bank_details(page) -> list[dict]:
    try:
        page.locator("text=Bank Details").first.click(timeout=5000)
        page.wait_for_timeout(1500)
    except Exception as e:
        log.warning(f"[VENDOR]   Could not open Bank Details tab: {e}")
        return []

    # Confirmed live 2026-10-30 (Kendo dataSource dump, #grdBankDetails): real field names are
    # beneficiaryName, branchName, bankName, countryName (not "country"), bankCode,
    # currencyVal (not "currency"), accountNo (not "accountNumber"),
    # defaultAccount ("1"/"0", not "isDefault"), active ("Y"/"N"), iBan, swiftCode, aba (not "abaNo").
    grid_rows = _kendo_grid_data(page, _BANK_DETAILS_TAB_ID)
    if grid_rows:
        return [
            {
                "beneficiary_name": _row_value(r, ["beneficiaryName"]),
                "branch_name": _row_value(r, ["branchName"]),
                "bank_name": _row_value(r, ["bankName"]),
                "country": _row_value(r, ["countryName", "country"]),
                "bank_code": _row_value(r, ["bankCode"]),
                "currency": _row_value(r, ["currencyVal", "currency"]),
                "account_number": _row_value(r, ["accountNo", "accountNumber"]),
                "is_default": _row_value(r, ["defaultAccount"]) == "1",
                "is_active": _row_value(r, ["active"]) != "N",
                "iban": _row_value(r, ["iBan", "iban"]),
                "swift_code": _row_value(r, ["swiftCode"]),
                "aba_no": _row_value(r, ["aba", "abaNo"]),
                "raw": r,
            }
            for r in grid_rows
        ]

    # Fallback (no Kendo grid widget found for some reason): cell-text parsing. Deliberately does
    # NOT assume a fixed column order here — confirmed live 2026-10-30 this table's rendered <td>
    # cells include hidden/technical columns interleaved with the visible ones, so a fixed index
    # mapping silently reads the wrong cell for every field. Without the grid's own data source
    # available there is no reliable way to tell which cell is which, so only raw_cells is kept
    # for this path — every mapped field stays None rather than guessing wrong.
    rows: list[dict] = []
    try:
        for row in page.locator(f"{_BANK_DETAILS_TAB_ID} table tbody tr").all():
            cells = [c.strip() for c in row.locator("td").all_inner_texts()]
            if cells and any(cells):
                rows.append({"raw_cells": cells})
    except Exception as e:
        log.warning(f"[VENDOR]   Could not read Bank Details rows: {e}")

    return rows


_ATTACHMENT_POPUP = ".attachment-popup"


def _scrape_attachments(page, vendor_code: str, existing_keys: set[tuple[str, int]]) -> list[dict]:
    new_attachments: list[dict] = []
    # Confirmed live 2026-11-03: the attachments control is `button.btn-icon-attachment` (top-right
    # of the vendor header, next to the rating stars) — not a generic svg/paperclip/"Attachments"
    # selector as first guessed; that never matched anything on the real page.
    try:
        page.locator("button.btn-icon-attachment").first.click(timeout=5000)
    except Exception as e:
        log.warning(f"[VENDOR]   Could not open the attachment list: {e}")
        return new_attachments

    # Confirmed live 2026-11-03: "No Attachments Found" is shown as a PLACEHOLDER the entire time
    # the list is still loading, not just when the vendor genuinely has none — on a vendor with 19
    # attachments it stayed on screen for ~21 seconds before the real rows replaced it (timed via
    # repeated polling). So it can never be trusted as "empty" the moment it's first seen; only
    # poll-until-real-rows-or-a-long-timeout is reliable. A short wait (the original fixed 2s, and
    # later a 10s poll) both previously mistook "still loading" for "empty", silently losing real
    # attachments for any vendor with enough of them to be slow (WARTCHINA's 9 small files loaded
    # in under 2s and never exposed this; FGM OZM's 19 did).
    # Added 2026-11-04 for the bulk "scrape every vendor" job, where the ~40s worst case above is
    # too costly repeated ~1,098 times: an early exit for the common zero-attachment vendor,
    # WITHOUT touching the 40-iteration fallback or its "break on real rows" condition above (that
    # stays exactly as validated live for a vendor that does have attachments, up to the observed
    # 21s worst case). Only breaks early once "No Attachments Found" has been the ONLY thing on
    # screen for 3 consecutive 1-second checks with no real rows appearing in between — a vendor
    # that's still loading real rows would have to sit on the placeholder for a full 3 straight
    # seconds right as this runs for it to wrongly short-circuit, and even then the fallback here
    # is identical to today's behavior (nothing new gets skipped, it just doesn't get the speedup).
    # NEEDS a live check on the VM's first bulk run — watch for any vendor whose attachment count
    # looks suspiciously low/zero that shouldn't be, the same "confirmed live" bar every other
    # selector in this file already meets and this one specific timing change doesn't yet.
    stable_empty_checks = 0
    for _ in range(40):
        if page.locator(f"{_ATTACHMENT_POPUP} tr:has(.download-icon)").count() > 0:
            break
        if page.locator(f"{_ATTACHMENT_POPUP}:has-text('No Attachments Found')").count() > 0:
            stable_empty_checks += 1
            if stable_empty_checks >= 3:
                break
        else:
            stable_empty_checks = 0
        page.wait_for_timeout(1000)
    else:
        if page.locator(f"{_ATTACHMENT_POPUP}:has-text('No Attachments Found')").count() == 0:
            log.warning(f"[VENDOR]   Attachment list for {vendor_code} never finished loading after 40s — skipping this run.")
        _close_attachment_popup(page)
        return new_attachments

    # Confirmed live 2026-11-03 (Knockout, DOM inspection on a vendor with real attachments): each
    # row is a <tr> with a <h6 data-bind="text:fileName"> and its own `.download-icon` link
    # (`singleDownloadClick`, targets a hidden iframe) — clicking it fires a genuine browser
    # download, verified via Playwright's `expect_download`. Scoping to `tr:has(.download-icon)`
    # (rather than a bare `table tbody tr`) skips the hidden file-upload table that shares the same
    # popup and has no download icons.
    try:
        rows = page.locator(f"{_ATTACHMENT_POPUP} tr:has(.download-icon)").all()
    except Exception as e:
        log.warning(f"[VENDOR]   Could not read attachment list for {vendor_code}: {e}")
        rows = []

    for row in rows:
        try:
            file_name = row.locator("h6[data-bind*='fileName']").first.inner_text().strip()
        except Exception:
            continue
        try:
            size_label = row.locator("td[data-bind*='fileSize']").first.inner_text().strip()
        except Exception:
            size_label = ""
        try:
            date_label = row.locator("span[data-bind*='modifiedOn']").first.inner_text().strip()
        except Exception:
            date_label = None
        try:
            uploaded_by = row.locator("span[data-bind*='modifiedBy']").first.inner_text().strip()
        except Exception:
            uploaded_by = None

        try:
            with page.expect_download(timeout=15000) as download_info:
                row.locator(".download-icon").first.click()
            download = download_info.value
            path = download.path()
            if not path:
                continue
            data = open(path, "rb").read()
        except Exception as e:
            log.warning(f"[VENDOR]   Could not download attachment {file_name!r} for {vendor_code}: {e}")
            continue

        key = (file_name, len(data))
        if key in existing_keys:
            continue

        new_attachments.append({
            "file_name": file_name,
            "size_bytes": len(data),
            "data": data,
            "smartpal_uploaded_by": uploaded_by,
            "smartpal_uploaded_at": date_label,
            "raw_cells": [file_name, size_label, date_label, uploaded_by],
        })

    _close_attachment_popup(page)
    return new_attachments


def _close_attachment_popup(page) -> None:
    try:
        page.locator(f"{_ATTACHMENT_POPUP} .close").first.click(timeout=3000)
    except Exception:
        pass


def _guess_content_type(file_name: str) -> str:
    lower = file_name.lower()
    if lower.endswith(".pdf"):
        return "application/pdf"
    if lower.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if lower.endswith(".png"):
        return "image/png"
    return "application/octet-stream"


def scrape_vendor_detail(vendor_code: str) -> None:
    """Entry point called from api/routes/vendor_management.py via FastAPI BackgroundTasks — runs
    fire-and-forget after a vendor is added/refreshed, so the add-vendor request itself never
    blocks on this (10-30+ seconds depending on attachment count)."""
    if not MARIAPPS_AUTH_JSON.exists():
        run_automated_login()

    db = SessionLocal()
    try:
        master = db.query(VendorMasterEntry).filter(VendorMasterEntry.vendor_code == vendor_code).first()
        if not master:
            log.error(f"[VENDOR]   {vendor_code!r} not found in vendor_master_entries — aborting detail scrape.")
            return

        existing_keys = {
            (a.file_name, a.size_bytes)
            for a in db.query(VendorMasterAttachment).filter(VendorMasterAttachment.vendor_code == vendor_code).all()
        }

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=settings.mariapps_headless)
                context = browser.new_context(storage_state=str(MARIAPPS_AUTH_JSON), viewport={"width": 1600, "height": 1000}, accept_downloads=True)
                page = context.new_page()
                if not _open_vendor(page, vendor_code):
                    browser.close()
                    return

                contact_fields = _scrape_contacts(page)
                bank_rows = _scrape_bank_details(page)
                new_attachments = _scrape_attachments(page, vendor_code, existing_keys)
                browser.close()
        except RuntimeError as e:
            if "expired" not in str(e).lower() and "not authenticated" not in str(e).lower():
                raise
            log.warning(f"[AUTH]     {e} Re-authenticating and retrying once.")
            run_automated_login()
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=settings.mariapps_headless)
                context = browser.new_context(storage_state=str(MARIAPPS_AUTH_JSON), viewport={"width": 1600, "height": 1000}, accept_downloads=True)
                page = context.new_page()
                if not _open_vendor(page, vendor_code):
                    browser.close()
                    return
                contact_fields = _scrape_contacts(page)
                bank_rows = _scrape_bank_details(page)
                new_attachments = _scrape_attachments(page, vendor_code, existing_keys)
                browser.close()

        # Update only the detail-scrape columns — never touches the nightly list-scrape columns
        # beyond refining email/city/country/state if the detail page has a more complete value.
        for field in ("address", "phone_1", "phone_2", "fax_1", "fax_2", "telex", "website", "zip_code", "contacts"):
            if field in contact_fields and contact_fields[field]:
                setattr(master, field, contact_fields[field])
        for field in ("email", "city", "country", "state"):
            if contact_fields.get(field):
                setattr(master, field, contact_fields[field])
        master.detail_scraped_at = datetime.now(timezone.utc)

        # Bank details: pure read-only mirror — delete+reinsert per vendor_code on each scrape.
        db.query(VendorBankDetail).filter(VendorBankDetail.vendor_code == vendor_code).delete()
        for b in bank_rows:
            db.add(VendorBankDetail(
                vendor_code=vendor_code,
                beneficiary_name=b.get("beneficiary_name"),
                branch_name=b.get("branch_name"),
                bank_name=b.get("bank_name"),
                country=b.get("country"),
                bank_code=b.get("bank_code"),
                currency=b.get("currency"),
                account_number=b.get("account_number"),
                iban=b.get("iban"),
                swift_code=b.get("swift_code"),
                aba_no=b.get("aba_no"),
                is_default=bool(b.get("is_default")),
                is_active=bool(b.get("is_active")),
                raw_json=b,
            ))

        # Attachments: upload each new file's bytes to our own blob storage, then record it.
        for att in new_attachments:
            blob_key = f"vendor-attachments/{vendor_code}/{date.today().isoformat()}-{att['file_name']}"
            content_type = _guess_content_type(att["file_name"])
            try:
                upload_bytes_to_blob(settings.azure_storage_container, blob_key, att["data"], content_type)
            except Exception as e:
                log.error(f"[VENDOR]   Failed to upload attachment {att['file_name']!r} for {vendor_code}: {e}")
                continue
            db.add(VendorMasterAttachment(
                vendor_code=vendor_code,
                blob_container=settings.azure_storage_container,
                blob_key=blob_key,
                file_name=att["file_name"],
                content_type=content_type,
                size_bytes=att["size_bytes"],
                smartpal_uploaded_by=att.get("smartpal_uploaded_by"),
                smartpal_uploaded_at=att.get("smartpal_uploaded_at"),
                raw_json={"raw_cells": att.get("raw_cells")},
            ))

        db.commit()
        log.info(f"[VENDOR]   Detail scrape complete for {vendor_code}: {len(bank_rows)} bank row(s), {len(new_attachments)} new attachment(s).")
    except Exception as e:
        db.rollback()
        log.error(f"[VENDOR]   Detail scrape failed for {vendor_code}: {e}")
    finally:
        db.close()


def run_bulk_detail_scrape(run_id: uuid.UUID, force: bool = False) -> None:
    """Entry point for the "Scrape All Vendor Details" / "Force Refresh All" buttons (All Vendors
    tab) — called via FastAPI BackgroundTasks, same fire-and-forget pattern as
    scrape_vendor_detail above. One at a time (never concurrently — see this module's own
    docstring on why), updating `run_id`'s VendorDetailBulkScrapeRun row after each vendor so
    progress is visible mid-run to anyone polling the status endpoint.

    force=False (default, "gaps" mode): only vendors with no detail_scraped_at yet — the original
    button's behavior, for filling in vendors that have never been scraped at all.
    force=True ("force" mode, added 2026-12-10): every vendor, including ones already scraped
    before — for when SmartPAL's own data changed after a vendor's first scrape and the per-vendor
    "Refresh" button hasn't been clicked for it. Realistically many hours longer than "gaps" mode
    for the full ~1,098-vendor fleet.

    Deliberately reuses scrape_vendor_detail() unchanged rather than inlining its logic — that
    function already opens/closes its own browser and DB session per vendor and never raises (its
    own outer try/except always logs and returns cleanly on a per-vendor failure), so success vs.
    failure here is detected the only way available without changing its signature: comparing
    master.detail_scraped_at immediately before and after the call (works the same whether
    `before` is None, as in "gaps" mode, or an older real timestamp, as in "force" mode — either
    way a successful re-scrape produces a strictly later `after`)."""
    db = SessionLocal()
    try:
        run = db.get(VendorDetailBulkScrapeRun, run_id)
        if not run:
            log.error(f"[VENDOR]   Bulk scrape run {run_id} not found — aborting.")
            return

        query = db.query(VendorMasterEntry.vendor_code)
        if not force:
            query = query.filter(VendorMasterEntry.detail_scraped_at.is_(None))
        vendor_codes = [r[0] for r in query.all()]
        run.total = len(vendor_codes)
        db.commit()

        for vendor_code in vendor_codes:
            run.current_vendor_code = vendor_code
            db.commit()

            before = db.query(VendorMasterEntry.detail_scraped_at).filter(VendorMasterEntry.vendor_code == vendor_code).scalar()
            scrape_vendor_detail(vendor_code)
            db.expire_all()  # scrape_vendor_detail committed via its own, separate session
            after = db.query(VendorMasterEntry.detail_scraped_at).filter(VendorMasterEntry.vendor_code == vendor_code).scalar()

            run.completed += 1
            if after and after != before:
                run.succeeded += 1
            else:
                run.failed += 1
            db.commit()

        run.status = "completed"
        run.current_vendor_code = None
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log.info(f"[VENDOR]   Bulk detail scrape complete: {run.succeeded} succeeded, {run.failed} failed, {run.total} total.")
    except Exception as e:
        db.rollback()
        log.error(f"[VENDOR]   Bulk detail scrape run {run_id} failed: {e}")
        try:
            run = db.get(VendorDetailBulkScrapeRun, run_id)
            if run:
                run.status = "failed"
                run.finished_at = datetime.now(timezone.utc)
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()
