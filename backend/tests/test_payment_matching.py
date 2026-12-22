import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.payment_matching import InvoiceKey, match_narration, narration_tokens
from app.services.soa_scraper.normalize import normalize_invoice_number as n


class PaymentMatchingTests(unittest.TestCase):
    def test_tokens_skip_vendor_name(self):
        toks = narration_tokens("2026-2977, DHV MARINE GmbH")
        self.assertIn(n("2026-2977"), toks)
        self.assertEqual(len(toks), 1)

    def test_multi_invoice_with_vessel_suffix(self):
        toks = narration_tokens("INV-2026-020 SARASWATI,INV-2026-021 SARASWATI SEP,Meta weave Consulting LLP")
        self.assertIn(n("INV-2026-020"), toks)
        self.assertIn(n("INV-2026-021"), toks)

    def test_unique_candidate_matches(self):
        idx = {n("HMT265811"): [InvoiceKey(1, "Headway Technology Group (Qingdao) Co., Ltd.")]}
        self.assertEqual(match_narration("HMT265811,Headway Technology Group (Qingdao) Co., Ltd.", idx), [1])

    def test_collision_resolved_by_vendor(self):
        idx = {n("2026-2977"): [InvoiceKey(1, "DHV MARINE GmbH"), InvoiceKey(2, "OTHER CO")]}
        self.assertEqual(match_narration("2026-2977, DHV MARINE GmbH", idx), [1])

    def test_collision_unresolved_is_unmatched(self):
        idx = {n("123456"): [InvoiceKey(1, "A LTD"), InvoiceKey(2, "B LTD")]}
        self.assertEqual(match_narration("123456, C LTD", idx), [])

    def test_no_match(self):
        self.assertEqual(match_narration("something, ACME", {}), [])


if __name__ == "__main__":
    unittest.main()
