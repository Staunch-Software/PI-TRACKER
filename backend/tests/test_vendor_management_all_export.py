"""ASGI integration tests for all 4 Vendor Management Excel exports (DD, All, ANMS, Active/Inactive)."""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path
import sys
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


def _get_sync(asgi_app, path: str, params: dict[str, str] | None = None):
    qs = urlencode(params or {}).encode("utf-8")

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


class VendorManagementExportsTests(unittest.TestCase):
    def _with_viewer(self):
        dummy_user = User(
            email="test-viewer@ozellar.com",
            password_hash="x",
            role=UserRole.VIEWER,
            is_active=True,
            can_access_vendor=True,
        )
        prev = app.dependency_overrides.get(get_current_user)
        app.dependency_overrides[get_current_user] = lambda: dummy_user
        return prev

    def _restore_user(self, prev):
        if prev is None:
            app.dependency_overrides.pop(get_current_user, None)
        else:
            app.dependency_overrides[get_current_user] = prev

    def test_dd_all_and_anms_exports_use_modern_layout_with_document_names_only(self) -> None:
        prev = self._with_viewer()
        try:
            cases = (
                ("/api/vendor-management/dd/export", "DD Vendors", "DD_Vendors_Details.xlsx", "DD VENDORS"),
                ("/api/vendor-management/all/export", "All Vendors", "All_Vendors_Details.xlsx", "ALL VENDORS"),
                ("/api/vendor-management/anms/export", "ANMS Vendors", "ANMS_Vendors_Details.xlsx", "ANMS VENDORS"),
            )
            for path, sheet_name, expected_filename, expected_banner in cases:
                status_code, headers, body = _get_sync(app, path)
                self.assertEqual(status_code, 200)
                self.assertIn(expected_filename, headers.get("content-disposition", ""))

                wb = load_workbook(BytesIO(body))
                self.assertEqual(wb.sheetnames, [sheet_name])
                ws = wb[sheet_name]

                self.assertIn(expected_banner, str(ws["A1"].value))
                self.assertEqual(ws["E4"].value, "VENDOR DETAILS")
                self.assertEqual(ws["K4"].value, "BANK DETAILS STATUS & ACCOUNT INFO")
                self.assertEqual(ws["T4"].value, "BANK VERIFICATION")
                self.assertEqual(ws["W4"].value, "FULL DOCUMENTS")

                header_row = [ws.cell(row=5, column=c).value for c in range(1, ws.max_column + 1)]
                self.assertEqual(header_row[0], "S.No")
                self.assertEqual(header_row[1], "Vendor Code")
                self.assertEqual(header_row[2], "Vendor Name")
                self.assertEqual(header_row[-2], "Docs Count")
                self.assertEqual(header_row[-1], "Full Documents")
                self.assertEqual(ws.freeze_panes, "A6")
                self.assertGreater(ws.max_row, 5)

                docs_col = len(header_row)
                addr_col = header_row.index("Address") + 1
                for r in range(6, min(ws.max_row + 1, 60)):
                    rh = ws.row_dimensions[r].height
                    self.assertIsNotNone(rh)
                    self.assertGreaterEqual(rh, 24.0)
                    self.assertLessEqual(rh, 405.0)
                    addr_val = ws.cell(row=r, column=addr_col).value
                    if addr_val:
                        self.assertNotIn("\n\n", str(addr_val))
                    val = ws.cell(row=r, column=docs_col).value
                    if val and val != "—":
                        self.assertNotIn("http://", str(val))
                        self.assertNotIn("https://", str(val))
                        self.assertTrue(str(val).startswith("1. "))

            # Search filter test
            s_code, _h, s_body = _get_sync(
                app, "/api/vendor-management/all/export", {"search": "NO_SUCH_VENDOR_XYZ_999"}
            )
            self.assertEqual(s_code, 200)
            self.assertEqual(load_workbook(BytesIO(s_body))["All Vendors"].max_row, 5)
        finally:
            self._restore_user(prev)

    def test_activity_export_uses_modern_layout_and_clean_vessel_breakup(self) -> None:
        prev = self._with_viewer()
        try:
            status_code, headers, body = _get_sync(
                app,
                "/api/vendor-management/activity/export",
                {"status": "active", "sort_by": "total_pos", "sort_dir": "desc"},
            )
            self.assertEqual(status_code, 200)
            self.assertIn("Active_Inactive_Vendors.xlsx", headers.get("content-disposition", ""))

            wb = load_workbook(BytesIO(body))
            self.assertEqual(wb.sheetnames, ["Active-Inactive Vendors"])
            ws = wb["Active-Inactive Vendors"]

            self.assertIn("ACTIVE / INACTIVE VENDORS", str(ws["A1"].value))
            self.assertEqual(ws["E4"].value, "CONTACT & LOCATION")
            self.assertEqual(ws["J4"].value, "PO ACTIVITY SUMMARY")
            self.assertEqual(ws["N4"].value, "VESSEL-WISE BREAKUP")
            self.assertEqual(ws.freeze_panes, "A6")
            self.assertGreater(ws.max_row, 5)
            self.assertEqual(ws["J6"].value, "Active")
            self.assertTrue(str(ws["O6"].value).startswith("1. "))
        finally:
            self._restore_user(prev)


if __name__ == "__main__":
    unittest.main()
