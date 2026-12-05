import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import time
import types
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit


RESOURCES = Path(__file__).resolve().parents[1] / "app" / "resources"
sys.path.insert(0, str(RESOURCES))
import alertmanager_evidence as evidence


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, RESOURCES / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


triage = load_script("triage", "alertmanager-triage.py")
receiver = load_script("receiver", "alertmanager-receiver.py")


def alert(number=1, *, status="firing", app="autobrr"):
    return {
        "fingerprint": f"{number:016x}",
        "startsAt": "2026-12-05T08:00:00Z",
        "labels": {"alertname": "PSQLError", "severity": "warning", "app": app},
        "status": status,
    }


class AlertTriageTest(unittest.TestCase):
    def setUp(self):
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cron_dir = self.data_dir / "cron"
        self.cron_dir.mkdir()
        self.batch_dir = self.data_dir / "alertmanager-inbox" / ("a" * 32)
        self.batch_dir.mkdir(parents=True)

    def run_batch(self, *, workdir=None, tools=None):
        jobs = [{"script": triage.SCRIPT, "workdir": str(self.batch_dir), "enabled_toolsets": tools or []}]
        (self.cron_dir / "jobs.json").write_text(json.dumps({"jobs": jobs}))
        notifications = evidence.normalize_notifications({"alerts": [alert()]})
        (self.batch_dir / "alerts.json").write_text(json.dumps(notifications))

        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(evidence, "collect_evidence", return_value={"status": "Pending"}) as collect:
            triage.run(self.data_dir, workdir=workdir or self.batch_dir)
        return json.loads(output.getvalue()), collect

    def test_pushed_batch_gets_kubernetes_evidence(self):
        result, collect = self.run_batch()
        self.assertEqual(result[0]["labels"]["app"], "autobrr")
        self.assertEqual(result[0]["observations"]["status"], "Pending")
        collect.assert_called_once()

    def test_an_old_scheduled_poll_skips_without_reading_a_source(self):
        result, collect = self.run_batch(workdir=self.data_dir)
        self.assertEqual(result, {"wakeAgent": False})
        collect.assert_not_called()

    def test_disables_agent_if_the_tool_allowlist_has_changed(self):
        with contextlib.redirect_stderr(io.StringIO()):
            result, collect = self.run_batch(tools=["terminal"])
        self.assertEqual(result, {"wakeAgent": False})
        collect.assert_not_called()

    def test_migration_pauses_only_the_old_poll_and_preserves_state(self):
        previous = self.cron_dir / "alertmanager-triage.json"
        previous.write_text('{"reported": ["retained"]}')
        cron = types.ModuleType("cron")
        jobs = types.ModuleType("cron.jobs")
        jobs.list_jobs = Mock(return_value=[
            {"id": "poll", "name": "Alertmanager triage", "script": triage.POLL_SCRIPT,
             "schedule": {"kind": "cron"}, "enabled": True},
            {"id": "pushed", "name": "Alertmanager triage · test", "script": triage.SCRIPT,
             "schedule": {"kind": "once"}, "enabled": True},
            {"id": "other", "name": "Another job", "script": "other.py",
             "schedule": {"kind": "cron"}, "enabled": True},
        ])
        jobs.pause_job = Mock()
        with patch.dict(sys.modules, {"cron": cron, "cron.jobs": jobs}), contextlib.redirect_stdout(io.StringIO()):
            triage.configure("gpt-6-sol", self.data_dir)
        jobs.pause_job.assert_called_once_with("poll", "Replaced by Alertmanager webhook delivery")
        self.assertEqual((self.batch_dir.parent / "model").read_text().strip(), "gpt-6-sol")
        self.assertEqual(json.loads(previous.read_text()), {"reported": ["retained"]})


class AlertEvidenceTest(unittest.TestCase):
    def test_deadline_covers_response_headers(self):
        connection = Mock()
        connection.getresponse.side_effect = lambda: time.sleep(0.3)
        with patch.object(evidence, "TIMEOUT", 0.05):
            with self.assertRaisesRegex(evidence.EvidenceUnavailable, "request timed out"):
                evidence._get_json(connection, "/api/v1/pods")
        connection.close.assert_called_once()

    def test_normalization_ignores_resolved_entries_and_disallowed_fields(self):
        alerts = [
            alert(1),
            alert(2, status="resolved"),
            {**alert(3, app="bad\napp"), "annotations": {"description": "untrusted text"}},
        ]
        active, sanitized = evidence.normalize_notifications({"alerts": alerts})
        self.assertEqual(active["labels"]["app"], "autobrr")
        self.assertNotIn("app", sanitized["labels"])
        self.assertNotIn("annotations", sanitized)
        with self.assertRaises(ValueError):
            evidence.normalize_notifications({"alerts": "not an array"})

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


class AlertReceiverTest(unittest.TestCase):
    def setUp(self):
        self.inbox = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.inbox / "model").write_text("gpt-6-sol\n")
        self.database = self.enterContext(closing(receiver.open_inbox(self.inbox)))
        self.jobs = []
        cron = types.ModuleType("cron")
        jobs = types.ModuleType("cron.jobs")

        def create_job(**settings):
            job = {
                **settings,
                "id": f"job-{len(self.jobs)}",
                "schedule": {"kind": "once"},
                "repeat": {"times": 1},
                "state": "scheduled",
            }
            self.jobs.append(job)
            return job

        self.rearm = Mock()
        jobs._jobs_lock = nullcontext
        jobs.create_job = create_job
        jobs.list_jobs = lambda **_settings: self.jobs
        jobs.rearm_oneshot = self.rearm
        self.enterContext(patch.dict(sys.modules, {"cron": cron, "cron.jobs": jobs}))

    def receive(self, notifications):
        normalized = evidence.normalize_notifications({"alerts": notifications})
        return receiver.record_notifications(self.database, normalized)

    def test_repeated_push_creates_one_read_only_job_per_new_batch(self):
        notifications = [alert(number) for number in range(receiver.BATCH_SIZE + 1)]
        batches = self.receive(notifications)
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(len(self.jobs), 2)
        self.assertEqual(self.receive(notifications), batches)
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(len(self.jobs), 2)
        for job in self.jobs:
            self.assertEqual(job["enabled_toolsets"], [])
            self.assertEqual(job["repeat"]["times"], 1)
            self.assertTrue(job["catch_up"])
            self.assertTrue((Path(job["workdir"]) / "alerts.json").exists())

    def test_retry_recovers_if_the_job_exists_before_its_receipt_is_updated(self):
        batch_ids = self.receive([alert()])
        receiver.schedule_batches(self.database, self.inbox, batch_ids)
        with self.database:
            self.database.execute("UPDATE batches SET job_id = NULL")
        receiver.schedule_batches(self.database, self.inbox, self.receive([alert()]))
        self.assertEqual(len(self.jobs), 1)
        receipt, = self.database.execute("SELECT job_id FROM batches").fetchone()
        self.assertEqual(receipt, self.jobs[0]["id"])

    def test_repeat_rearms_only_a_failed_job_with_the_expected_policy(self):
        batches = self.receive([alert()])
        receiver.schedule_batches(self.database, self.inbox, batches)
        job, = self.jobs
        job.update(state="completed", last_run_at="2026-12-05T08:01:00Z", last_status="ok")
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.rearm.assert_not_called()
        job.update(last_status="error", enabled_toolsets=["terminal"])
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.rearm.assert_not_called()
        job.update(enabled_toolsets=[])
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(self.rearm.call_args.args[0], job["id"])
