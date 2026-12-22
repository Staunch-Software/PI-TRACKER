# ===========================================================================
# backend/app/services/payment_scraper/scraper.py
#
# Scrapes SmartPAL's Accounts > Transaction List (AccountsPALApp/Accounts/TransactionApproval),
# Transaction Type "PMT - PAYMENT VOUCHER ENTRY", "Approved" tab -> smartpal_payments, then
# relinks vouchers to invoices (services/payment_matching.py) to set invoices' paid_at.
#
# Same approach as po_scraper: drive the page's real controls ONCE to get a genuine
# gridServerOperations request (headers + body, whatever endpoint/URL this page really uses),
# then replay it in-page with a large pageSize and the wide date range.
#
# Controls/field names verified live 2026-12-22. Nothing is written if zero rows are returned.
# ===========================================================================
import json
import logging
from datetime import date, datetime

from playwright.sync_api import sync_playwright
from sqlalchemy.orm import Session

from app.core.config import MARIAPPS_AUTH_JSON, settings
from app.db.session import SessionLocal
from app.models.smartpal_payment import SmartpalPayment
from app.services.payment_matching import relink_payments
from app.services.pir_scraper.generate_auth import run_automated_login
from app.services.po_scraper.scraper import _GRID_HEADER_KEYS, _num, _to_smartpal_date

log = logging.getLogger(__name__)

FROM_DATE = date(2025, 7, 1)
_PAGE_SIZE = 2000
_PMT_LABEL = "PMT - PAYMENT VOUCHER ENTRY"

# Field names confirmed live 2026-12-22 against GetTransactionAppovedList's response envelope.
_FIELD_CANDIDATES = {
    "voucher_no": ("transactionNo",),
    "trans_date": ("transactionDate",),
    "currency": ("transactionCurrencyCode",),
    "amount": ("amount",),
    "reverse_date": ("reversalDate",),
    "narration": ("transactionNarration",),
}
_SERVICEPATH = "Accounts/TransactionApproval/GetTransactionAppovedList"

_FETCH_JS = """async ([url, body, hdrs]) => {
    const resp = await fetch(url, {
        method: 'POST',
        headers: Object.assign({'Content-Type': 'application/json;charset=UTF-8'}, hdrs),
        credentials: 'include',
        body: JSON.stringify(body),
    });
    return {status: resp.status, text: await resp.text()};
}"""


def _pick(row: dict, key: str):
    for name in _FIELD_CANDIDATES[key]:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return None


def _parse_date(v) -> date | None:
    if not v:
        return None
    s = str(v).strip()
    try:
        d = datetime.strptime(s, "%d-%b-%Y").date()
    except ValueError:
        try:
            d = datetime.fromisoformat(s).date()
        except ValueError:
            return None
    return d if d.year > 1 else None


def _capture_request(page) -> tuple[str, dict, dict] | None:
    """Confirmed live 2026-12-22: the page's controls are Kendo widgets (#transTypeDropDownId,
    #userDropDownId, #starDatePicker, #toDatePicker). The user dropdown defaults to the logged-in
    user, so it is reset to "--Select--" (all users); the "Show" button is the
    btn-icon-apply* button. Clicking it on the Approved tab POSTs GetTransactionAppovedList."""
    captured: dict = {}

    def on_request(req):
        if req.method == "POST" and req.headers.get("servicepath", "").endswith("GetTransactionAppovedList"):
            captured["url"], captured["headers"], captured["body"] = req.url, req.headers, req.post_data

    page.on("request", on_request)
    page.goto(settings.transaction_list_url, wait_until="load", timeout=60000)
    page.wait_for_timeout(5000)
    if "login" in page.url.lower() or "Account/Index" in page.url:
        page.remove_listener("request", on_request)
        raise RuntimeError("Session expired / not authenticated — SmartPAL bounced to the login page.")

    page.evaluate(
        """() => {
            const t = $('#transTypeDropDownId').data('kendoDropDownList');
            t.select(function (d) { return d.value === 'PMT'; }); t.trigger('change');
            const f = $('#starDatePicker').data('kendoDatePicker'); f.value(new Date(2025, 6, 1)); f.trigger('change');
            const e = $('#toDatePicker').data('kendoDatePicker'); e.value(new Date()); e.trigger('change');
            const u = $('#userDropDownId').data('kendoDropDownList') || $('#userDropDownId').data('kendoComboBox');
            if (u) { u.select(0); u.trigger('change'); }
        }"""
    )
    page.locator("li:has(a:text-is('Approved')) a").first.click(timeout=10000)
    page.wait_for_timeout(1500)
    page.locator("button[class*='btn-icon-apply']").first.click(timeout=10000)
    page.wait_for_timeout(5000)
    page.remove_listener("request", on_request)
    if "body" not in captured:
        return None
    return captured["url"], captured["headers"], json.loads(captured["body"])


def _fetch_all(page) -> list[dict]:
    cap = _capture_request(page)
    if cap is None:
        raise RuntimeError("No GetTransactionAppovedList request captured on the Transaction List page.")
    url, headers, body = cap
    hdrs = {k: v for k, v in headers.items() if k in _GRID_HEADER_KEYS}
    rows: list[dict] = []
    page_num = 1
    while True:
        body["gridServerOperations"] = {"filters": None, "page": page_num, "pageSize": _PAGE_SIZE}
        res = page.evaluate(_FETCH_JS, [url, body, hdrs])
        if res["status"] != 200:
            raise RuntimeError(f"Grid fetch failed (page {page_num}, status {res['status']}): {res['text'][:300]}")
        data = json.loads(res["text"])
        batch = data.get("result") if isinstance(data, dict) else data
        if not isinstance(batch, list):
            raise RuntimeError(f"Unexpected response shape: {res['text'][:300]}")
        rows.extend(batch)
        total = batch[0].get("totalCount", len(rows)) if batch else 0
        log.info(f"[PMT]      page {page_num}: {len(batch)} rows (total {total})")
        if not batch or len(batch) < _PAGE_SIZE and len(rows) >= total or len(rows) >= total:
            break
        page_num += 1
    return rows


def _upsert(db: Session, rows: list[dict]) -> dict:
    ins = upd = skipped = 0
    if rows:
        log.info(f"[PMT]      First row keys: {sorted(rows[0].keys())}")
    for r in rows:
        voucher_no = _pick(r, "voucher_no")
        if not voucher_no:
            skipped += 1
            continue
        values = {
            "trans_date": _parse_date(_pick(r, "trans_date")),
            "currency": (str(_pick(r, "currency") or "").split(" - ")[0].strip() or None),
            "amount": _num(_pick(r, "amount")),
            "reverse_date": _parse_date(_pick(r, "reverse_date")),
            "narration": _pick(r, "narration"),
            "raw_json": r,
        }
        existing = db.query(SmartpalPayment).filter(SmartpalPayment.voucher_no == str(voucher_no)).first()
        if existing:
            for k, v in values.items():
                setattr(existing, k, v)
            upd += 1
        else:
            db.add(SmartpalPayment(voucher_no=str(voucher_no), **values))
            ins += 1
    db.commit()
    return {"inserted": ins, "updated": upd, "skipped_no_voucher_no": skipped}


def run() -> None:
    if not MARIAPPS_AUTH_JSON.exists():
        run_automated_login()
    db = SessionLocal()
    try:
        for attempt in (1, 2):
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=settings.mariapps_headless)
                    ctx = browser.new_context(storage_state=str(MARIAPPS_AUTH_JSON), viewport={"width": 1600, "height": 1000})
                    rows = _fetch_all(ctx.new_page())
                    browser.close()
                break
            except RuntimeError as e:
                if attempt == 2 or "expired" not in str(e).lower():
                    raise
                log.warning(f"[AUTH]     {e} Re-authenticating and retrying once.")
                run_automated_login()
        if not rows:
            log.error("[PMT]      0 voucher rows — treating as a scrape failure, nothing written.")
            return
        counters = _upsert(db, rows)
        link = relink_payments(db)
        log.info(f"[PMT]      scrape complete — {counters}; linking — {link}")
    finally:
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    run()
