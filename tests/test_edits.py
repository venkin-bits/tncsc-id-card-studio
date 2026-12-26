"""Operator edits must never be lost to OCR, partial saves or a stale queue."""
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.paths import AppPaths
from core.queue_manager import QueueManager
from schema import empty_record

GOOD = {
    **empty_record(), "name": "TEST A", "designation": "ASSISTANT", "ecpf_no": "100001",
    "address_line1": "One Street", "address_line2": "Two Nagar", "address_taluk": "Sirkali",
    "address_district": "Thanjavur", "address_pincode": "600001", "contact_no1": "9876543210",
    "blood_group": "O+", "dob": "02-05-1971", "aadhaar_no": "234567890124",
}


class EditTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.queue = QueueManager(AppPaths(Path(folder.name)))
        self.id = self.queue.add_item("a.png").id

    def item(self):
        return self.queue.get_item(self.id)

    def test_typing_during_ocr_is_kept_and_gaps_are_filled(self):
        self.queue.mark_extracting(self.id)
        self.queue.update_record(self.id, {"name": "TYPED"}, branch="south")
        self.queue.apply_extraction(self.id, GOOD, {"branch": "north"})
        self.assertEqual(self.item().record["name"], "TYPED")
        self.assertEqual(self.item().record["address_line1"], "One Street")
        self.assertEqual(self.item().branch, "south")

    def test_late_partial_save_does_not_blank_ocr_values(self):
        self.queue.apply_extraction(self.id, GOOD, {})
        self.queue.update_record(self.id, {"name": "FIXED"})
        self.assertEqual(self.item().record["name"], "FIXED")
        self.assertEqual(self.item().record["dob"], "02-05-1971")

    def test_breaking_a_reviewed_form_takes_it_out_of_the_batch(self):
        self.queue.apply_extraction(self.id, GOOD, {})
        self.queue.update_record(self.id, {}, mark_reviewed=True)
        self.assertEqual(len(self.queue.exportable_items()), 1)
        self.queue.update_record(self.id, {"contact_no1": "123"})
        self.assertEqual(self.queue.exportable_items(), [])

    def test_revision_rises_with_every_change(self):
        before = self.queue.snapshot()["rev"]
        self.queue.update_record(self.id, {"name": "X"})
        self.assertGreater(self.queue.snapshot()["rev"], before)


if __name__ == "__main__":
    unittest.main()
