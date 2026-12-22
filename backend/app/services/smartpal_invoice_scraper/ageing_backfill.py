"""Fast backfill of invoice approval timestamps (registered_at / finally_approved_at) for
Finally-Approved invoices that don't have them yet, WITHOUT re-walking the whole invoice list.

The regular invoice scrape also does this, but only after a ~20-minute list walk. Run this directly
to drain a large backlog quickly (each run handles up to _AGEING_CHAIN_CAP invoices; run it again
until it reports 0 targets):

    python -m app.services.smartpal_invoice_scraper.ageing_backfill
"""
import logging
import re

from playwright.sync_api import sync_playwright

from app.core.config import APPROVED_INVOICE_AUTH_JSON, settings
from app.db.session import SessionLocal
from app.models.smartpal_invoice_entry import SmartpalInvoiceEntry
from app.services.approved_invoice_scraper.generate_auth import run_automated_login
from app.services.payment_matching import relink_payments
from app.services.smartpal_invoice_scraper import scraper as sc

log = logging.getLogger(__name__)


def run() -> int:
    targets = sc.pending_ageing_ids()
    log.info(f"[AGEING]   {len(targets)} Finally-Approved invoice(s) still without approval timestamps.")
    if not targets:
        return 0
    run_automated_login()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=settings.mariapps_headless)
        ctx = browser.new_context(storage_state=str(APPROVED_INVOICE_AUTH_JSON), viewport={"width": 1600, "height": 1000})
        page = ctx.new_page()
        page.route(re.compile("ServiceRouter"), sc._widen_invoice_date_range)
        page.goto(settings.approved_invoice_list_url, wait_until="load", timeout=60000)
        page.wait_for_timeout(4000)
        got = sc._scrape_finally_approved_chains(page, targets)
        browser.close()
    db = SessionLocal()
    try:
        for sid, ts in got.items():
            row = db.query(SmartpalInvoiceEntry).filter(SmartpalInvoiceEntry.smartpal_invoice_id == sid).first()
            if row:
                for k, v in ts.items():
                    setattr(row, k, v)
        db.commit()
        relink_payments(db)
    finally:
        db.close()
    log.info(f"[AGEING]   Captured {len(got)} chain(s); {len(targets) - len(got)} left.")
    return len(got)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    run()
