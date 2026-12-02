"""Automated unit & integration tests for Admin TSI/TA rank & DB-driven vessel ownership.

Runs with Python's built-in unittest (and is also pytest-compatible) using a transactional
SAVEPOINT rollback per test so PostgreSQL state is never left modified.

Run from backend/:
    .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import asyncio
import json
import sys
import unittest
import uuid
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from openpyxl import load_workbook
from sqlalchemy import event

from app.api.deps import get_current_user
from app.api.routes.soa_entries import _attach_action_details
from app.core.enums import UserRole
from app.db.session import SessionLocal, engine, get_db
from app.main import app
from app.models.smartpal_invoice_entry import SmartpalInvoiceEntry
from app.models.user import User
from app.models.vessel import Vessel
from app.services import vessel_owners


class _AsgiResponse:
    def __init__(self, status_code: int, content: bytes):
        self.status_code = status_code
        self.content = content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.content.decode("utf-8"))


class _AsgiClient:
    """Lightweight ASGI test client using Python stdlib (no httpx dependency required)."""

    def __init__(self, asgi_app):
        self.app = asgi_app

    def request(self, method: str, path: str, params=None, json_body=None) -> _AsgiResponse:
        query_bytes = b""
        if params:
            pairs = []
            for k, v in params.items():
                if isinstance(v, (list, tuple)):
                    for item in v:
                        pairs.append((k, str(item)))
                elif v is not None:
                    pairs.append((k, str(v)))
            query_bytes = urlencode(pairs).encode("ascii")

        body_bytes = b""
        headers = [(b"host", b"testserver")]
        if json_body is not None:
            body_bytes = json.dumps(json_body).encode("utf-8")
            headers.append((b"content-type", b"application/json"))
            headers.append((b"content-length", str(len(body_bytes)).encode("ascii")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": query_bytes,
            "headers": headers,
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }

        async def _call():
            sent = False
            status_code = 500
            chunks = []
            done_event = asyncio.Event()

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body_bytes, "more_body": False}
                await done_event.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = message["status"]
                elif message["type"] == "http.response.body":
                    chunks.append(message.get("body", b""))
                    if not message.get("more_body", False):
                        done_event.set()

            await self.app(scope, receive, send)
            return _AsgiResponse(status_code, b"".join(chunks))

        return asyncio.run(_call())

    def get(self, path: str, params=None) -> _AsgiResponse:
        return self.request("GET", path, params=params)

    def post(self, path: str, params=None, json=None) -> _AsgiResponse:
        return self.request("POST", path, params=params, json_body=json)

    def patch(self, path: str, params=None, json=None) -> _AsgiResponse:
        return self.request("PATCH", path, params=params, json_body=json)

    def delete(self, path: str) -> _AsgiResponse:
        return self.request("DELETE", path)


class TestVesselOwnersUnit(unittest.TestCase):
    """Pure unit tests for vessel_owners helpers (no DB required)."""

    def test_owner_from_map_lookup(self):
        owners = {
            "GCL GANGA": vessel_owners.VesselOwnerInfo(
                tsi_name="Gaurav Singh",
                ta_name="Jayasri Viswanathan",
                tsi_email="gaurav@ozellar.com",
                ta_email="jayasri@ozellar.com",
            )
        }
        self.assertEqual(vessel_owners.owner_from_map(owners, " gcl ganga ", "TSI"), ("TSI", "Gaurav Singh"))
        self.assertEqual(vessel_owners.owner_from_map(owners, "GCL GANGA", "TA"), ("TA", "Jayasri Viswanathan"))
        self.assertEqual(vessel_owners.owner_from_map(owners, "UNKNOWN VESSEL", "TSI"), ("TSI", None))
        self.assertEqual(vessel_owners.owner_from_map(owners, None, "TA"), ("TA", None))

    def test_matches_actor_handles_short_full_and_avoids_surname_collision(self):
        self.assertTrue(vessel_owners.matches_actor("Viswanathan Narayanan", "viswanathan.n@ozellar.com", "Viswa"))
        self.assertTrue(vessel_owners.matches_actor("Viswanathan Narayanan", "viswanathan.n@ozellar.com", "Viswanathan Narayanan"))
        self.assertTrue(vessel_owners.matches_actor("Bharat Nemichandran", "bharat.n@ozellar.com", "Bharath"))
        self.assertTrue(vessel_owners.matches_actor("SunilKumar Srinivasan", "sunilkumar.s@ozellar.com", "SunilKumar Srinivasan"))
        # Must NOT confuse shared surname in Jayasri Viswanathan with Viswa
        self.assertFalse(vessel_owners.matches_actor("Jayasri Viswanathan", "Jayasri.v@ozellar.com", "Viswa"))
        self.assertFalse(vessel_owners.matches_actor("Test TA", "test@ozellar.com", None))
        self.assertFalse(vessel_owners.matches_actor("Test TA", "test@ozellar.com", ""))


class TestAdminVesselOwnershipIntegration(unittest.TestCase):
    """End-to-end DB + FastAPI route tests wrapped in a rolled-back transaction."""

    def setUp(self):
        self.connection = engine.connect()
        self.outer_tx = self.connection.begin()
        self.db = SessionLocal(bind=self.connection)
        self.db.begin_nested()

        @event.listens_for(self.db, "after_transaction_end")
        def _restart_savepoint(session, transaction):
            if transaction.nested and not transaction._parent.nested:
                session.begin_nested()

        self.admin_user = (
            self.db.query(User)
            .filter(User.role == UserRole.ADMIN, User.is_active.is_(True))
            .first()
        )
        self.assertIsNotNone(self.admin_user, "Active ADMIN user required for integration tests")

        self.current_actor = self.admin_user
        app.dependency_overrides[get_current_user] = lambda: self.current_actor

        def _override_get_db():
            yield self.db

        app.dependency_overrides[get_db] = _override_get_db
        self.client = _AsgiClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.db.close()
        self.outer_tx.rollback()
        self.connection.close()

    def _create_user(self, *, full_name: str, rank: str | None, role: str = "EDITOR", active: bool = True) -> dict:
        email = f"qa.{uuid.uuid4().hex[:8]}@ozellar.com"
        resp = self.client.post(
            "/api/users",
            json={
                "email": email,
                "fullName": full_name,
                "password": "QaPassword#2026",
                "role": role,
                "rank": rank,
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        user = resp.json()
        if not active:
            deact = self.client.patch(f"/api/users/{user['id']}", json={"isActive": False})
            self.assertEqual(deact.status_code, 200, deact.text)
            user = deact.json()
        return user

    def test_user_rank_crud_normalization_and_validation(self):
        bad = self.client.post(
            "/api/users",
            json={
                "email": f"bad.{uuid.uuid4().hex[:6]}@ozellar.com",
                "fullName": "Invalid Rank",
                "password": "QaPassword#2026",
                "role": "VIEWER",
                "rank": "CAPTAIN",
            },
        )
        self.assertEqual(bad.status_code, 400)

        u = self._create_user(full_name="QA Rank User", rank="tsi")
        self.assertEqual(u["rank"], "TSI")

        swap = self.client.patch(f"/api/users/{u['id']}", json={"rank": "ta"})
        self.assertEqual(swap.status_code, 200)
        self.assertEqual(swap.json()["rank"], "TA")

        cleared = self.client.patch(f"/api/users/{u['id']}", json={"rank": ""})
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["rank"])

        bad_patch = self.client.patch(f"/api/users/{u['id']}", json={"rank": "OTHER"})
        self.assertEqual(bad_patch.status_code, 400)

    def test_vessel_owner_rank_validation_and_permissions(self):
        tsi_user = self._create_user(full_name="QA TSI Owner", rank="TSI")
        ta_user = self._create_user(full_name="QA TA Owner", rank="TA")
        inactive_tsi = self._create_user(full_name="QA Inactive TSI", rank="TSI", active=False)

        # Cross-rank & inactive rejections
        self.assertEqual(
            self.client.post(
                "/api/vessels",
                json={"name": "QA BAD TSI", "imoNumber": "9900001", "assignedTsiId": ta_user["id"]},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/vessels",
                json={"name": "QA BAD TA", "imoNumber": "9900002", "assignedTaId": tsi_user["id"]},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/vessels",
                json={"name": "QA INACTIVE TSI", "imoNumber": "9900003", "assignedTsiId": inactive_tsi["id"]},
            ).status_code,
            400,
        )

        # Valid create with both owners
        created = self.client.post(
            "/api/vessels",
            json={
                "name": "QA VALID VESSEL",
                "imoNumber": "9900004",
                "assignedTsiId": tsi_user["id"],
                "assignedTaId": ta_user["id"],
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        vessel = created.json()
        self.assertEqual(vessel["assignedTsiName"], "QA TSI Owner")
        self.assertEqual(vessel["assignedTaName"], "QA TA Owner")

        # Non-admin user cannot PATCH vessels
        editor_orm = self.db.get(User, uuid.UUID(tsi_user["id"]))
        self.current_actor = editor_orm
        forbidden = self.client.patch(f"/api/vessels/{vessel['id']}", json={"isActive": False})
        self.assertEqual(forbidden.status_code, 403)
        self.current_actor = self.admin_user

        # PI dropdown visibility toggle
        hidden = self.client.patch(f"/api/vessels/{vessel['id']}", json={"isActive": False})
        self.assertEqual(hidden.status_code, 200)
        self.assertFalse(hidden.json()["isActive"])
        self.assertTrue(all(v["id"] != vessel["id"] for v in self.client.get("/api/vessels").json()))
        self.assertTrue(
            any(v["id"] == vessel["id"] for v in self.client.get("/api/vessels", params={"include_inactive": "true"}).json())
        )

        # Unrelated edit succeeds even if assigned user's rank later changes
        self.assertEqual(self.client.patch(f"/api/users/{tsi_user['id']}", json={"rank": None}).status_code, 200)
        unrelated = self.client.patch(f"/api/vessels/{vessel['id']}", json={"imoNumber": "9900005"})
        self.assertEqual(unrelated.status_code, 200)
        self.assertEqual(unrelated.json()["imoNumber"], "9900005")

        # Deleting assigned users cleanly nulls both assigned_tsi_id & assigned_ta_id
        self.assertEqual(self.client.delete(f"/api/users/{tsi_user['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/users/{ta_user['id']}").status_code, 200)
        refreshed = self.db.get(Vessel, uuid.UUID(vessel["id"]))
        self.assertIsNone(refreshed.assigned_tsi_id)
        self.assertIsNone(refreshed.assigned_ta_id)

    def test_pending_items_exports_and_emails_follow_db_changes(self):
        tsi_user = self._create_user(full_name="QA Dynamic TSI", rank="TSI")
        ta_user = self._create_user(full_name="QA Dynamic TA", rank="TA")
        inactive_tsi = self._create_user(full_name="QA Inactive TSI", rank="TSI", active=False)

        vessels = {v["name"].upper(): v for v in self.client.get("/api/vessels", params={"include_inactive": "true"}).json()}
        ganga = vessels["GCL GANGA"]

        upd = self.client.patch(
            f"/api/vessels/{ganga['id']}",
            json={"assignedTsiId": tsi_user["id"], "assignedTaId": ta_user["id"]},
        )
        self.assertEqual(upd.status_code, 200, upd.text)

        # Pending Items list & filter options
        pi_tsi = self.client.get("/api/pending-items", params={"vessel_name": "GCL GANGA", "owner_role": "TSI", "page_size": 20}).json()["items"]
        self.assertTrue(len(pi_tsi) > 0)
        self.assertTrue(all(i["ownerName"] == "QA Dynamic TSI" for i in pi_tsi))

        pi_ta = self.client.get("/api/pending-items", params={"vessel_name": "GCL GANGA", "owner_role": "TA", "page_size": 20}).json()["items"]
        self.assertTrue(len(pi_ta) > 0)
        self.assertTrue(all(i["ownerName"] == "QA Dynamic TA" for i in pi_ta))

        opts = self.client.get("/api/pending-items/filter-options").json()
        self.assertIn("QA Dynamic TSI", opts["ownerName"])
        self.assertIn("QA Dynamic TA", opts["ownerName"])

        # Dashboard & Stage summaries
        dash = self.client.get("/api/pending-items/dashboard-summary").json()
        self.assertTrue(
            any(
                g["ownerName"] == "QA Dynamic TSI" and any(v["vesselName"] == "GCL GANGA" for v in g["vessels"])
                for g in dash["tsiGroups"]
            )
        )
        self.assertTrue(
            any(
                g["ownerName"] == "QA Dynamic TA" and any(v["vesselName"] == "GCL GANGA" for v in g["vessels"])
                for g in dash["taGroups"]
            )
        )

        stage = self.client.get("/api/pending-items/stage-summary", params={"stage": "Requisition"}).json()
        self.assertTrue(any(g["ownerName"] == "QA Dynamic TSI" for g in stage["tsiGroups"]))
        self.assertTrue(any(g["ownerName"] == "QA Dynamic TA" for g in stage["taGroups"]))

        # Excel exports
        xlsx_resp = self.client.get("/api/pending-items/export", params={"vessel_name": "GCL GANGA"})
        self.assertEqual(xlsx_resp.status_code, 200)
        wb = load_workbook(BytesIO(xlsx_resp.content))
        summary_text = " ".join(
            str(cell.value) for row in wb["Ageing Summary"].iter_rows() for cell in row if cell.value is not None
        )
        self.assertIn("QA Dynamic TSI", summary_text)
        self.assertIn("QA Dynamic TA", summary_text)

        dash_xlsx = self.client.get("/api/pending-items/dashboard-summary/export", params={"role": "ALL"})
        self.assertEqual(dash_xlsx.status_code, 200)
        dash_wb = load_workbook(BytesIO(dash_xlsx.content))
        self.assertEqual(dash_wb.sheetnames, ["Vessel Manager Pending Summary", "Purchaser Pending Summary"])

        # PR review & summary email recipient resolution
        pr_mail = self.client.post(
            "/api/pending-items/vessel-pr-review/preview-email",
            json={"vesselName": "GCL GANGA", "prType": "all"},
        )
        self.assertEqual(pr_mail.status_code, 200, pr_mail.text)
        to_emails = pr_mail.json()["defaultToEmails"]
        self.assertIn(tsi_user["email"], to_emails)
        self.assertIn(ta_user["email"], to_emails)
        self.assertIn("master.gclganga@ozellar.com", to_emails)

        sum_mail = self.client.post("/api/pending-items/preview-summary-email", json={"role": "TSI"})
        self.assertEqual(sum_mail.status_code, 200, sum_mail.text)
        self.assertIn(tsi_user["email"], sum_mail.json()["defaultToEmails"])
        self.assertNotIn(inactive_tsi["email"], sum_mail.json()["defaultToEmails"])
        self.assertNotIn(ta_user["email"], sum_mail.json()["defaultToEmails"])

        # Partial & empty owners behave cleanly without crashing
        self.assertEqual(self.client.patch(f"/api/vessels/{ganga['id']}", json={"assignedTaId": None}).status_code, 200)
        self.assertEqual(
            self.client.get("/api/pending-items", params={"vessel_name": "GCL GANGA", "owner_role": "TA"}).json()["items"],
            [],
        )
        self.assertEqual(
            self.client.patch(f"/api/vessels/{ganga['id']}", json={"assignedTsiId": None, "assignedTaId": None}).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/pending-items", params={"vessel_name": "GCL GANGA"}).json()["items"], [])
        self.assertEqual(self.client.get("/api/pending-items/dashboard-summary").status_code, 200)

    def test_amns_invoice_last_actioned_by_and_soa_match_db_owners(self):
        tsi_user = self._create_user(full_name="QA AMNS TSI", rank="TSI")
        ta_user = self._create_user(full_name="QA AMNS TA", rank="TA")

        vessels = {v["name"].upper(): v for v in self.client.get("/api/vessels", params={"include_inactive": "true"}).json()}
        polar = vessels["AMNS POLAR"]

        self.assertEqual(
            self.client.patch(
                f"/api/vessels/{polar['id']}",
                json={"assignedTsiId": tsi_user["id"], "assignedTaId": ta_user["id"]},
            ).status_code,
            200,
        )

        inv_match = SmartpalInvoiceEntry(
            smartpal_invoice_id=99991001,
            invoice_no="QA-AMNS-MATCH",
            vessel_name="AMNS POLAR",
            vendor_name="QA VENDOR",
            status="Approved",
            last_actioned_by="QA AMNS TA",
            raw_json={},
        )
        inv_other = SmartpalInvoiceEntry(
            smartpal_invoice_id=99991002,
            invoice_no="QA-AMNS-OTHER",
            vessel_name="AMNS POLAR",
            vendor_name="QA VENDOR",
            status="Approved",
            last_actioned_by="Different Approver",
            raw_json={},
        )
        self.db.add_all([inv_match, inv_other])
        self.db.flush()

        tsi_invoices = self.client.get(
            "/api/pending-items",
            params={"vessel_name": "AMNS POLAR", "stage": "Invoice", "owner_role": "TSI", "page_size": 200},
        ).json()["items"]
        refs = {i["referenceNo"] for i in tsi_invoices}
        self.assertIn("QA-AMNS-MATCH", refs)
        self.assertNotIn("QA-AMNS-OTHER", refs)

        soa_rows = [
            {"matched_entry_id": inv_match.id, "match_source": "SMARTPAL", "vessel_name": "AMNS POLAR", "vessel_name_raw": "AMNS POLAR"},
            {"matched_entry_id": inv_other.id, "match_source": "SMARTPAL", "vessel_name": "AMNS POLAR", "vessel_name_raw": "AMNS POLAR"},
        ]
        enriched = _attach_action_details(soa_rows, self.db)
        self.assertEqual(enriched[0]["action_owner_role"], "TSI")
        self.assertEqual(enriched[0]["action_owner_name"], "QA AMNS TSI")
        self.assertEqual(enriched[1]["action_owner_role"], "AMNS_INTERNAL")
        self.assertIsNone(enriched[1]["action_owner_name"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
