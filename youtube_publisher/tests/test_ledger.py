from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from youtube_publisher.ledger import UploadLedger, UploadLedgerError


class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.ledger = UploadLedger(Path(self.temp.name) / "ledger.json")
        self.key = "job-001"
        self.fingerprint = "fingerprint-a"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_completed_upload_is_returned_on_retry(self) -> None:
        self.assertIsNone(self.ledger.reserve(self.key, self.fingerprint))
        self.ledger.mark_complete(self.key, self.fingerprint, "abcdefghijk")
        previous = self.ledger.reserve(self.key, self.fingerprint)
        self.assertEqual(previous["video_id"], "abcdefghijk")
        self.assertEqual(previous["status"], "complete")

    def test_pending_upload_blocks_blind_retry(self) -> None:
        self.ledger.reserve(self.key, self.fingerprint)
        with self.assertRaisesRegex(UploadLedgerError, "pending or uncertain"):
            self.ledger.reserve(self.key, self.fingerprint)

    def test_reusing_key_for_different_request_is_blocked(self) -> None:
        self.ledger.reserve(self.key, self.fingerprint)
        with self.assertRaisesRegex(UploadLedgerError, "different media or metadata"):
            self.ledger.reserve(self.key, "fingerprint-b")

    def test_uncertain_upload_can_be_reconciled_to_existing_video(self) -> None:
        self.ledger.reserve(self.key, self.fingerprint)
        self.ledger.mark_uncertain(self.key, self.fingerprint, OSError("connection lost"))
        result = self.ledger.reconcile(self.key, fingerprint=self.fingerprint, video_id="abcdefghijk")
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["reconciled"])

    def test_uncertain_upload_can_be_reconciled_only_after_no_upload_confirmed(self) -> None:
        self.ledger.reserve(self.key, self.fingerprint)
        self.ledger.mark_uncertain(self.key, self.fingerprint, OSError("connection lost"))
        result = self.ledger.reconcile(
            self.key, fingerprint=self.fingerprint, confirmed_not_uploaded=True
        )
        self.assertEqual(result["status"], "retryable")
        self.assertIsNone(self.ledger.reserve(self.key, self.fingerprint))

    def test_reconciliation_requires_exactly_one_resolution(self) -> None:
        self.ledger.reserve(self.key, self.fingerprint)
        with self.assertRaises(UploadLedgerError):
            self.ledger.reconcile(self.key, fingerprint=self.fingerprint)
        with self.assertRaises(UploadLedgerError):
            self.ledger.reconcile(
                self.key,
                fingerprint=self.fingerprint,
                video_id="abcdefghijk",
                confirmed_not_uploaded=True,
            )


if __name__ == "__main__":
    unittest.main()
