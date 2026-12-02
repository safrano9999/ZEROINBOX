import unittest

from zeroinbox.deterministic import classify_deterministic
from zeroinbox.models import MailSummary


class DeterministicSortTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "deterministicRules": [
                {
                    "match": "sender_domain",
                    "value": "cobratate.com",
                    "destination": "newsletter",
                }
            ]
        }
        self.account = {
            "destinations": [
                {"key": "newsletter", "mailbox": "INBOX/Archiv/newsletter"},
                {"key": "rechnungen", "mailbox": "INBOX/Archiv/Rechnungen"},
            ]
        }

    def test_sender_domain_rule_is_case_insensitive_and_precedes_models(self):
        mail = MailSummary(
            uid="1",
            subject="Top G's Birthday Message.",
            sender="Andrew Tate <TATE@COBRATATE.COM>",
            date="",
            body="",
        )
        decision = classify_deterministic(self.config, self.account, mail)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.destination, "newsletter")
        self.assertEqual(decision.confidence, 1.0)

    def test_non_matching_sender_has_no_override(self):
        mail = MailSummary(
            uid="2",
            subject="Invoice",
            sender="billing@example.test",
            date="",
            body="",
        )
        self.assertIsNone(classify_deterministic(self.config, self.account, mail))


if __name__ == "__main__":
    unittest.main()
