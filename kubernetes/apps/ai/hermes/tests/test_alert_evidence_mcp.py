import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

RESOURCES = Path(__file__).resolve().parents[1] / "app" / "resources"
sys.path.insert(0, str(RESOURCES))
import alert_evidence_mcp as evidence


class AlertEvidenceToolTest(unittest.TestCase):
    def setUp(self):
        self.alert = {"fingerprint": "a" * 16, "startsAt": "2026-12-07T08:00:00Z",
                      "labels": {"alertname": "TestAlert", "severity": "warning"}}

    def test_validates_normalized_input_before_reading_sources(self):
        with patch.object(evidence, "collect_investigation", return_value={"current": True}) as collect:
            self.assertEqual(evidence.collect(self.alert, ""), {"current": True})
            collect.assert_called_once_with(self.alert)
            for alert, revision in (({**self.alert, "url": "arbitrary"}, ""), (self.alert, "a" * 64)):
                with self.subTest(alert=alert, revision=revision), self.assertRaises(ValueError):
                    evidence.collect(alert, revision)
            self.assertEqual(collect.call_count, 1)

    def test_scopes_a_revision_to_one_arr_case(self):
        self.alert["labels"].update(alertname="SonarrQueueNotEmpty", app="sonarr", namespace="media")
        revision = "a" * 64
        with patch.object(evidence, "collect_investigation") as collect:
            evidence.collect(self.alert, revision)
            collect.assert_called_once_with(self.alert, arr_revisions={revision})
            with self.assertRaises(ValueError):
                evidence.collect(self.alert, "*")

    def test_rejects_oversized_requests_before_starting_a_process(self):
        with self.assertRaisesRegex(ValueError, "size limit"):
            asyncio.run(evidence.get_alert_evidence({"data": "a" * evidence.MAX_BATCH_BYTES}))
