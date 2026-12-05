import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit


RESOURCES = Path(__file__).resolve().parents[1] / "app" / "resources"
sys.path.insert(0, str(RESOURCES))
import alertmanager_evidence as evidence

spec = importlib.util.spec_from_file_location("triage", RESOURCES / "alertmanager-triage.py")
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)


def alert(number, *, reportable=True, starts_at="2026-12-05T08:00:00Z"):
    return {
        "fingerprint": f"{number:016x}",
        "startsAt": starts_at,
        "labels": {"alertname": "TestAlert"},
        "reportable": reportable,
    }


class AlertTriageTest(unittest.TestCase):
    def setUp(self):
        data = self.enterContext(tempfile.TemporaryDirectory())
        self.data_dir = Path(data)
        self.cron_dir = self.data_dir / "cron"
        self.cron_dir.mkdir()
        self.state_file = self.cron_dir / "alertmanager-triage.json"
        self.job = {
            "id": "triage-job",
            "script": triage.SCRIPT,
            "enabled_toolsets": [],
            "last_run_at": None,
            "last_status": None,
        }
        self.update_job()

    def update_job(self, **changes):
        self.job.update(changes)
        (self.cron_dir / "jobs.json").write_text(json.dumps({"jobs": [self.job]}))

    def tick(self, alerts, *, history_error=None):
        def collect(*, include_suppressed=False):
            if include_suppressed:
                if history_error:
                    raise history_error
                return alerts
            return [item for item in alerts if item["reportable"]]

        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            patch("alertmanager_evidence.collect_alerts", side_effect=collect),
            patch("alertmanager_evidence.collect_evidence", return_value={"status": "Pending"}),
        ):
            triage.run(self.data_dir)
        return json.loads(output.getvalue()) if output.getvalue() else None

    def test_batches_retries_and_acknowledges_success(self):
        alerts = [alert(number) for number in range(triage.BATCH_SIZE + 1)]
        self.assertIsNone(self.tick([]))
        first = self.tick(alerts)
        self.assertEqual(len(first), triage.BATCH_SIZE)
        self.update_job(last_run_at="failed attempt", last_status="error")
        self.assertEqual(self.tick(alerts), first)
        self.update_job(last_run_at="completed attempt", last_status="ok")
        self.assertEqual(len(self.tick(alerts)), 1)
        self.update_job(last_run_at="completed next alert", last_status="ok")
        self.assertIsNone(self.tick(alerts))

    def test_recurrence_is_new_but_suppressed_active_keys_are_retained(self):
        live = alert(1)
        self.state_file.write_text(json.dumps({
            "reported": [triage.alert_key(alert(number)) for number in range(8)],
            "pending": None,
        }))
        with patch.object(triage, "HISTORY_LIMIT", 2):
            self.assertIsNone(self.tick([alert(1, reportable=False)]))
            state = json.loads(self.state_file.read_text())
            self.assertEqual(len(state["reported"]), 3)
            self.assertIn(triage.alert_key(live), state["reported"])
            self.assertIsNone(self.tick([live]))
            occurrence = alert(1, starts_at="2026-12-05T08:30:00Z")
            self.assertEqual(self.tick([occurrence])[0]["startsAt"], occurrence["startsAt"])

    def test_a_failed_history_snapshot_does_not_stop_new_reports(self):
        seen = [triage.alert_key(alert(index)) for index in range(4)]
        self.state_file.write_text(json.dumps({"reported": seen, "pending": None}))
        with patch.object(triage, "HISTORY_LIMIT", 2):
            result = self.tick([alert(5)], history_error=evidence.EvidenceUnavailable("response too large"))
        self.assertEqual(result[0]["fingerprint"], alert(5)["fingerprint"])
        self.assertEqual(json.loads(self.state_file.read_text())["reported"], seen)

    def test_disables_the_agent_if_the_tool_allowlist_has_changed(self):
        self.update_job(enabled_toolsets=["terminal"])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.tick([alert(1)]), {"wakeAgent": False})


class AlertEvidenceTest(unittest.TestCase):
    def test_deadline_covers_response_headers(self):
        connection = Mock()
        connection.getresponse.side_effect = lambda: time.sleep(0.3)
        with patch.object(evidence, "TIMEOUT", 0.05):
            with self.assertRaisesRegex(evidence.EvidenceUnavailable, "request timed out"):
                evidence._get_json(connection, "/api/v2/alerts")
        connection.close.assert_called_once()

    def test_keeps_validated_log_app_and_requests_actionable_severities(self):
        alerts = [
            {
                **alert(1),
                "labels": {"alertname": "PSQLError", "severity": "warning", "app": "autobrr"},
                "status": {"state": "active"},
            },
            {
                **alert(2),
                "labels": {"alertname": "PSQLError", "severity": "warning", "app": "bad\napp"},
                "status": {"state": "suppressed", "silencedBy": ["silence"]},
            },
        ]
        with patch.object(evidence, "_get_json", return_value=alerts) as get_json:
            active, = evidence.collect_alerts()
            params = parse_qs(urlsplit(get_json.call_args.args[1]).query)
            self.assertEqual(params["silenced"], ["false"])
            _, suppressed = evidence.collect_alerts(include_suppressed=True)
        params = parse_qs(urlsplit(get_json.call_args.args[1]).query)
        self.assertIn('severity=~"critical|error|warning"', params["filter"])
        self.assertEqual(params["silenced"], ["true"])
        self.assertEqual(active["labels"]["app"], "autobrr")
        self.assertTrue(active["reportable"])
        self.assertNotIn("app", suppressed["labels"])
        self.assertFalse(suppressed["reportable"])

    def test_warning_events_match_the_current_pod_uid(self):
        pod = {"metadata": {"uid": "b47cfe64-d073-4743-a3cd-ccf7887a0608"}, "status": {"phase": "Running"}}
        events = {
            "items": [
                {
                    "type": "Warning",
                    "reason": reason,
                    "involvedObject": {"kind": "Pod", "name": "app", "namespace": "default", "uid": uid},
                }
                for reason, uid in (
                    ("FailedScheduling", "6d654c47-ed93-4991-9cf2-9bc5ab4bb604"),
                    ("Unhealthy", pod["metadata"]["uid"]),
                )
            ],
        }
        with patch.object(evidence, "_kubernetes_get", side_effect=[pod, events]) as kube:
            summary = evidence.collect_evidence({"labels": {"namespace": "default", "pod": "app"}})
        path = kube.call_args.args[0]
        selector, = parse_qs(urlsplit(path).query)["fieldSelector"]
        self.assertIn(f"involvedObject.uid={pod['metadata']['uid']}", selector)
        self.assertEqual(summary["events"]["warnings"], [{"reason": "Unhealthy"}])
