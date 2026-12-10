import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "app" / "src"
sys.path.insert(0, str(SRC_DIR))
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

    def test_recheck_refreshes_workload_evidence_when_occurrence_disappears(self):
        with (patch.object(evidence, "monotonic", side_effect=[0, 0, 15]),
              patch.object(evidence, "sleep") as wait,
              patch.object(evidence, "_alert_state", return_value={"status": "not listed"}),
              patch.object(evidence, "collect_investigation", return_value={"current": True}) as collect):
            self.assertEqual(evidence.recheck(self.alert), {"current": True})
        wait.assert_called_once_with(15)
        collect.assert_called_once_with(self.alert)

    def test_recheck_does_not_start_a_read_that_would_exceed_its_budget(self):
        state = {"status": "not listed", "newerOccurrence": {"status": "active"}}
        with (patch.object(evidence, "monotonic", side_effect=[0, 0, 15, 99, 118]),
              patch.object(evidence, "sleep") as wait,
              patch.object(evidence, "_alert_state", return_value=state) as read_state,
              patch.object(evidence, "collect_investigation") as collect):
            evidence.recheck(self.alert)
        self.assertEqual([call.args for call in wait.call_args_list], [(15,), (15,)])
        read_state.assert_called_once_with(self.alert)
        collect.assert_called_once_with(self.alert)

    def test_recheck_preserves_the_arr_queue_summary_scope(self):
        self.alert["labels"].update(alertname="SonarrQueueNotEmpty", app="sonarr", namespace="media")
        with (patch.object(evidence, "monotonic", side_effect=[0, 120]),
              patch.object(evidence, "collect_investigation") as collect):
            evidence.recheck(self.alert)
        collect.assert_called_once_with(self.alert, arr_revisions=())
