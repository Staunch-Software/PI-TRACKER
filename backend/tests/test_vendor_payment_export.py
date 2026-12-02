"""Unit and ASGI integration tests for Vendor Payment Detail Excel export."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from io import BytesIO
import sys
from pathlib import Path
import unittest
from urllib.parse import urlencode

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from openpyxl import load_workbook

from app.api.deps import get_current_user
from app.core.enums import UserRole
from app.main import app
from app.models.user import User
from app.schemas.pending_items import (
    VendorPaymentCurrencyTotal,
    VendorPaymentFleetTotals,
    VendorPaymentSummaryResponse,
    VendorPaymentVendorRow,
)
from app.services.vendor_payment_export import (
    build_vendor_payment_workbook,
    filter_and_sort_vendor_payment,
)


def _sample_summary(fleet: str = "amns") -> VendorPaymentSummaryResponse:
    v1_curr = [
        VendorPaymentCurrencyTotal(
            currency="USD",
            paid_amount=Decimal("1500.50"),
            unpaid_amount=Decimal("500.00"),
            total_amount=Decimal("2000.50"),
        ),
        VendorPaymentCurrencyTotal(
            currency="INR",
            paid_amount=Decimal("25000.00"),
            unpaid_amount=Decimal("0"),
            total_amount=Decimal("25000.00"),
        ),
    ]
    v2_curr = [
        VendorPaymentCurrencyTotal(
            currency="EUR",
            paid_amount=Decimal("800.00"),
            unpaid_amount=Decimal("0"),
            total_amount=Decimal("800.00"),
        ),
    ]
    vendors = [
        VendorPaymentVendorRow(
            vendor_name="ALPHA MARINE SUPPLIES PRIVATE LIMITED",
            invoice_count=5,
            paid_invoice_count=4,
            unpaid_invoice_count=1,
            currency_totals=v1_curr,
            primary_currency="INR",
            paid_percent=100.0,
        ),
        VendorPaymentVendorRow(
            vendor_name="BETA NAVIGATION SERVICES",
            invoice_count=2,
            paid_invoice_count=2,
            unpaid_invoice_count=0,
            currency_totals=v2_curr,
            primary_currency="EUR",
            paid_percent=100.0,
        ),
    ]
    totals = VendorPaymentFleetTotals(
        vendor_count=2,
        invoice_count=7,
        paid_invoice_count=6,
        unpaid_invoice_count=1,
        currency_totals=[
            VendorPaymentCurrencyTotal(
                currency="EUR",
                paid_amount=Decimal("800.00"),
                unpaid_amount=Decimal("0"),
                total_amount=Decimal("800.00"),
            ),
            VendorPaymentCurrencyTotal(
                currency="INR",
                paid_amount=Decimal("25000.00"),
                unpaid_amount=Decimal("0"),
                total_amount=Decimal("25000.00"),
            ),
            VendorPaymentCurrencyTotal(
                currency="USD",
                paid_amount=Decimal("1500.50"),
                unpaid_amount=Decimal("500.00"),
                total_amount=Decimal("2000.50"),
            ),
        ],
    )
    return VendorPaymentSummaryResponse(fleet=fleet, vendors=vendors, totals=totals)


def _get_sync(asgi_app, path: str, params: dict[str, str]):
    qs = urlencode(params).encode("utf-8")

    async def _run():
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": qs,
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 0),
            "server": ("testserver", 80),
        }
        sent = False
        done_event = asyncio.Event()
        status_code = 500
        headers: dict[str, str] = {}
        chunks: list[bytes] = []

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await done_event.wait()
            return {"type": "http.disconnect"}

        async def send(msg):
            nonlocal status_code, headers
            if msg["type"] == "http.response.start":
                status_code = msg["status"]
                headers = {
                    k.decode("latin1").lower(): v.decode("latin1")
                    for k, v in msg.get("headers", [])
                }
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))
                if not msg.get("more_body", False):
                    done_event.set()

        await asgi_app(scope, receive, send)
        return status_code, headers, b"".join(chunks)

    return asyncio.run(_run())


class VendorPaymentExportTests(unittest.TestCase):
    def test_filter_and_sort_matches_ui_semantics(self) -> None:
        summary = _sample_summary("amns")

        vendors, totals, is_filtered = filter_and_sort_vendor_payment(
            summary,
            status_filter="paid",
            currency_filter="eur",
            sort_by="vendorName",
            sort_dir="asc",
        )
        self.assertTrue(is_filtered)
        self.assertEqual([v.vendor_name for v in vendors], ["BETA NAVIGATION SERVICES"])
        self.assertEqual(totals.invoice_count, 2)
        self.assertEqual(len(totals.currency_totals), 1)
        self.assertEqual(totals.currency_totals[0].currency, "EUR")
        self.assertEqual(totals.currency_totals[0].paid_amount, Decimal("800.00"))

    def test_workbook_renders_ui_headers_merges_and_totals(self) -> None:
        wb = build_vendor_payment_workbook(
            [_sample_summary("amns"), _sample_summary("other")],
            sort_by="invoiceCount",
            sort_dir="desc",
        )
        self.assertEqual(wb.sheetnames, ["AMNS Vessels", "Other Vessels"])

        ws = wb["AMNS Vessels"]
        # Colored group headers & sub-headers
        self.assertEqual(ws["A4"].value, "VENDOR")
        self.assertEqual(ws["B4"].value, "INVOICES")
        self.assertEqual(ws["C4"].value, "CURRENCY")
        self.assertIn("PAID", ws["D4"].value)
        self.assertIn("UNPAID", ws["F4"].value)
        self.assertIn("OVERALL", ws["H4"].value)

        self.assertEqual(ws["A4"].fill.fgColor.rgb[-6:], "1E293B")
        self.assertEqual(ws["D4"].fill.fgColor.rgb[-6:], "047857")
        self.assertEqual(ws["D5"].fill.fgColor.rgb[-6:], "ECFDF5")
        self.assertEqual(ws["F4"].fill.fgColor.rgb[-6:], "B91C1C")
        self.assertEqual(ws["F5"].fill.fgColor.rgb[-6:], "FEF2F2")
        self.assertEqual(ws["H4"].fill.fgColor.rgb[-6:], "0F4C81")
        self.assertEqual(ws["H5"].fill.fgColor.rgb[-6:], "EFF6FF")

        # Multi-currency vendor (ALPHA MARINE) merges rows 6-7 on A, B, D, F
        merged = {str(rng) for rng in ws.merged_cells.ranges}
        self.assertIn("A6:A7", merged)
        self.assertIn("B6:B7", merged)
        self.assertIn("D6:D7", merged)
        self.assertIn("F6:F7", merged)

        # Row 6 = USD, Row 7 = INR (unpaid = 0 renders '—')
        self.assertEqual(ws["C6"].value, "USD")
        self.assertEqual(ws["E6"].value, 1500.5)
        self.assertEqual(ws["G6"].value, 500.0)
        self.assertEqual(ws["C7"].value, "INR")
        self.assertEqual(ws["E7"].value, 25000.0)
        self.assertEqual(ws["G7"].value, "—")

        # Single-currency vendor BETA spans row 8; Grand Total spans rows 9-11 (EUR, INR, USD)
        self.assertEqual(ws["A8"].value, "BETA NAVIGATION SERVICES")
        self.assertEqual(ws["A9"].value, "GRAND TOTAL")
        self.assertIn("A9:A11", merged)
        self.assertEqual(ws.freeze_panes, "A6")

    def test_empty_filtered_workbook(self) -> None:
        wb = build_vendor_payment_workbook([_sample_summary("other")], search="NO_SUCH_VENDOR")
        ws = wb["Other Vessels"]
        self.assertEqual(ws["A6"].value, "No vendors match the selected filters.")

    def test_export_endpoints_return_valid_xlsx_for_amns_other_and_both(self) -> None:
        dummy_user = User(
            email="test-viewer@ozellar.com",
            password_hash="x",
            role=UserRole.VIEWER,
            is_active=True,
            can_access_pending_items=True,
        )
        prev_override = app.dependency_overrides.get(get_current_user)
        app.dependency_overrides[get_current_user] = lambda: dummy_user
        try:
            for fleet, expected_sheets, expected_filename in (
                ("amns", ["AMNS Vessels"], "AMNS_Vessels_Vendor_Payment_Ledger.xlsx"),
                ("other", ["Other Vessels"], "Other_Vessels_Vendor_Payment_Ledger.xlsx"),
                ("both", ["AMNS Vessels", "Other Vessels"], "All_Fleets_Vendor_Payment_Ledger.xlsx"),
            ):
                status_code, headers, body = _get_sync(
                    app,
                    "/api/pending-items/vendor-payment-summary/export",
                    {"fleet": fleet, "status": "all", "sort_by": "invoiceCount", "sort_dir": "desc"},
                )
                self.assertEqual(status_code, 200)
                self.assertIn(expected_filename, headers.get("content-disposition", ""))
                wb = load_workbook(BytesIO(body))
                self.assertEqual(wb.sheetnames, expected_sheets)
        finally:
            if prev_override is None:
                app.dependency_overrides.pop(get_current_user, None)
            else:
                app.dependency_overrides[get_current_user] = prev_override


if __name__ == "__main__":
    unittest.main()
