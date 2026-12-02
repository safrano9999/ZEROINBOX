from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from zeroinbox.decision import classify_decision, decision_providers
from zeroinbox.models import MailSummary


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class DecisionTests(unittest.TestCase):
    def test_repeat_groups_normalize_and_keep_their_keys(self):
        values = {
            "ZEROINBOX_DECISION_URL": "http://decision-a:4000/v1/decisions",
            "ZEROINBOX_DECISION_KEY": "a",
            "ZEROINBOX_DECISION_MODEL": "jev",
            "ZEROINBOX_DECISION_URL_2": "decision-b",
            "ZEROINBOX_DECISION_PORT_2": "4001",
            "ZEROINBOX_DECISION_KEY_2": "b",
            "ZEROINBOX_DECISION_MODEL_2": "other",
        }
        providers = decision_providers(values)
        self.assertEqual([item.url for item in providers], [
            "http://decision-a:4000/v1/decisions",
            "http://decision-b:4001/v1/decisions",
        ])
        self.assertEqual([item.api_key for item in providers], ["a", "b"])

    def test_decision_choice_is_normalized_to_an_allowed_destination(self):
        account = {
            "destinations": [
                {"key": "newsletter", "mailbox": "INBOX/newsletter", "description": "News"},
                {"key": "uncertain", "mailbox": "INBOX/uncertain", "description": "Fallback"},
            ]
        }
        mail = MailSummary(uid="1", subject="Sale", sender="shop@example.test", date="", body="Body")
        response = {"answers": [{"choice": "newsletter", "confidence": 0.8}]}
        with (
            patch.dict(
                "os.environ",
                {
                    "ZEROINBOX_DECISION_URL": "http://decision:4000/v1/decisions",
                    "ZEROINBOX_DECISION_KEY": "secret",
                    "ZEROINBOX_DECISION_MODEL": "jev",
                },
                clear=False,
            ),
            patch("zeroinbox.decision.urllib.request.urlopen", return_value=_Response(response)) as request,
        ):
            decision = classify_decision({"decisionModel": "jev", "rules": []}, account, mail)
        self.assertEqual(decision.destination, "newsletter")
        self.assertEqual(decision.confidence, 0.8)
        request.assert_called_once()
        self.assertEqual(request.call_args.args[0].headers["Authorization"], "Bearer secret")


if __name__ == "__main__":
    unittest.main()
