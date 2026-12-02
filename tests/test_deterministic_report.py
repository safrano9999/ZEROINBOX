from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from zeroinbox.models import SortResult
from zeroinbox.report import write_pdf_report


class DeterministicReportTests(unittest.TestCase):
    def test_same_complete_message_produces_same_pdf_bytes(self):
        result = SortResult(
            uid="7",
            subject="Invoice",
            sender="billing@example.test",
            date="2026-01-01",
            destination="rechnungen",
            mailbox="INBOX/Archiv/Rechnungen",
            confidence=0.9,
            summary="Invoice",
            reason="Payment confirmation",
            action="moved",
            source_account="gmail",
            source_mailbox="INBOX",
            source_address="person@example.test",
            headers=(("Subject", "Invoice"), ("X-Test", "stable")),
            body="Complete body",
            raw_message=b"Subject: Invoice\r\n\r\nComplete body",
        )
        with tempfile.TemporaryDirectory() as tmp:
            config = {"_baseDir": tmp, "classifier": "decision", "decisionModel": "jev"}
            first = write_pdf_report(config, "run-a", "gmail / INBOX", False, 1, [result]).read_bytes()
            second_path = Path(tmp) / "REPORTS" / "second.pdf"
            second = write_pdf_report(config, "run-b", "gmail / INBOX", False, 1, [result]).read_bytes()
            self.assertEqual(hashlib.sha256(first).digest(), hashlib.sha256(second).digest())
            self.assertTrue(second_path.parent.is_dir())


if __name__ == "__main__":
    unittest.main()
