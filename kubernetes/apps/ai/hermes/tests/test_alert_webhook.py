import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


SRC_DIR = Path(__file__).resolve().parents[1] / "app" / "src"
sys.path.insert(0, str(SRC_DIR))
import alert_webhook as webhook


def notification(app="sonarr", fingerprint="0123456789abcdef", revision="", repair=True):
    alert = {
        "labels": {"app": app, "alertname": f"{app.capitalize()}QueueNotEmpty", "severity": "warning", "namespace": "media"},
        "fingerprint": fingerprint,
        "startsAt": "2026-12-06T12:00:00.123456789Z",
    }
    return {
        "alert_json": json.dumps(alert, sort_keys=True, separators=(",", ":")),
        "incident": webhook.incident_id(alert, revision),
        "revision": revision,
        "repair": repair,
    }


class ArrWebhookTest(unittest.TestCase):
    def setUp(self):
        self.inbox = Path(self.enterContext(tempfile.TemporaryDirectory())) / "alertmanager-inbox"
        self.jobs = []
        self.runs = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.runs.execute("CREATE TABLE executions (job_id TEXT, status TEXT)")
        jobs = ModuleType("cron.jobs")
        jobs._jobs_lock = nullcontext
        jobs.list_jobs = lambda **_: list(self.jobs)
        jobs.create_job = self.create
        jobs.trigger_job = Mock(side_effect=self.trigger)
        jobs.remove_job = self.remove
        executions = ModuleType("cron.executions")
        executions._transaction = lambda: nullcontext(self.runs)
        self.trigger_job = jobs.trigger_job
        self.enterContext(patch.dict(sys.modules, {"cron": ModuleType("cron"), "cron.jobs": jobs, "cron.executions": executions}))
        self.enterContext(patch.dict(os.environ))

    def create(self, **policy):
        self.assertEqual(policy["schedule"], "every 1m")
        job = {
            **policy, "id": f"job-{len(self.jobs)}", "schedule": {"kind": "interval", "minutes": 1},
            "state": "paused", "enabled": False,
        }
        self.jobs.append(job)
        return job

    def trigger(self, job_id):
        job = next(job for job in self.jobs if job["id"] == job_id)
        job.update(state="scheduled", enabled=True, paused_reason=None)
        return job

    def remove(self, job_id):
        self.jobs[:] = [job for job in self.jobs if job["id"] != job_id]
        return True

    def test_one_repair_for_initial_review_revisions_and_retries(self):
        base = notification()
        case = notification(revision="f" * 64)
        for event in (case, base, case):
            self.assertEqual(webhook.prepare(event, self.inbox), event)
        self.assertEqual([path.name for path in self.inbox.iterdir()], [base["incident"]])
        self.assertEqual(webhook.read_batch(self.inbox, base["incident"]), [json.loads(base["alert_json"])])
        self.trigger_job.assert_called_once()
        job, = self.jobs
        self.assertTrue(job["no_agent"])
        self.assertEqual(job["workdir"], str(self.inbox / base["incident"]))

    def test_restart_between_create_and_trigger_resumes_the_owned_job(self):
        self.trigger_job.side_effect = OSError
        with self.assertRaises(OSError):
            webhook.prepare(notification(), self.inbox)
        self.trigger_job.side_effect = self.trigger
        webhook.prepare(notification(), self.inbox)
        job, = self.jobs
        self.assertEqual(job["state"], "scheduled")

    def test_legacy_workdir_is_reused_and_an_operator_pause_is_honored(self):
        event = notification()
        webhook.prepare(event, self.inbox)
        job, = self.jobs
        legacy = self.inbox / ("3" * 32)
        Path(job["workdir"]).rename(legacy)
        job.update(workdir=str(legacy), state="paused", enabled=False, paused_reason="Operator paused")
        webhook.prepare(event, self.inbox)
        self.trigger_job.assert_called_once()
        job["paused_reason"] = webhook.ARR_REPAIR_PAUSED_REASON
        webhook.prepare(event, self.inbox)
        self.assertEqual(self.trigger_job.call_count, 2)
        self.assertFalse((self.inbox / event["incident"]).exists())
        job["no_agent"] = False
        with self.assertRaisesRegex(ValueError, "policy"):
            webhook.prepare(event, self.inbox)
        self.assertEqual(len(self.jobs), 1)

    def test_cached_repeat_resumes_owned_job_without_opening_a_chat(self):
        event = notification()
        webhook.process(event, self.inbox)
        job, = self.jobs
        job.update(state="paused", enabled=False, paused_reason=webhook.ARR_REPAIR_PAUSED_REASON)
        directory = self.inbox.parent / "alertmanager-webhook"
        directory.mkdir()
        check = "f" * 32
        self.assertEqual(webhook.process({**event, "repair_check": check}, self.inbox), {"__hermes_ignore__": True})
        self.assertEqual((directory / "repair-check").read_text(), check)
        self.assertEqual(job["state"], "scheduled")
        self.assertEqual(len(self.jobs), 1)

    def test_invalid_payload_never_starts_repairs_or_writes_evidence(self):
        event = notification()
        alert = json.loads(event["alert_json"])
        invalid = [
            {"incident": "../other"}, {"revision": "F" * 64}, {"repair": "true"}, {"extra": "prompt"},
            {"alert_json": json.dumps({**alert, "labels": {**alert["labels"], "namespace": "default"}})},
            {"alert_json": json.dumps({**alert, "annotations": {"summary": "raw"}})},
            {"alert_json": event["alert_json"] + "," + event["alert_json"]},
        ]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                webhook.prepare({**event, **fields}, self.inbox)
        self.assertFalse(self.inbox.exists())
        self.assertFalse(self.jobs)

    def test_script_prints_json_on_success_and_exits_nonzero_on_failure(self):
        event = notification(repair=False)
        script = [sys.executable, str(SRC_DIR / "alert_webhook.py")]
        success = subprocess.run(script, input=json.dumps(event), capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(success.stdout), event)
        failure = subprocess.run(script, input="{}", capture_output=True, text=True)
        self.assertNotEqual(failure.returncode, 0)
        self.assertFalse(failure.stdout)

    def test_prune_requires_owned_cleared_expired_job_without_pending_execution(self):
        event = notification()
        webhook.prepare(event, self.inbox)
        job, = self.jobs
        job.update(state="paused", enabled=False, paused_reason=webhook.ARR_REPAIR_PAUSED_REASON,
                   paused_at="2000-01-01T00:00:00Z")
        self.runs.execute("INSERT INTO executions VALUES (?, 'claimed')", (job["id"],))
        other = notification("radarr", "1234567890abcdef")
        webhook.prepare(other, self.inbox)
        self.assertIn(job, self.jobs)
        self.runs.execute("DELETE FROM executions")
        job["paused_reason"] = "Paused by operator"
        webhook.prepare(other, self.inbox)
        self.assertIn(job, self.jobs)
        job["paused_reason"] = webhook.ARR_REPAIR_PAUSED_REASON
        webhook.prepare(other, self.inbox)
        self.assertNotIn(job, self.jobs)
        self.assertFalse(Path(job["workdir"]).exists())

    def test_prune_keeps_a_legacy_batch_directory(self):
        event = notification()
        webhook.prepare(event, self.inbox)
        job, = self.jobs
        legacy = self.inbox / ("1" * 32)
        Path(job["workdir"]).rename(legacy)
        job.update(workdir=str(legacy), state="paused", enabled=False, paused_reason=webhook.ARR_REPAIR_PAUSED_REASON,
                   paused_at="2000-01-01T00:00:00Z")
        webhook.prepare(notification("radarr", "1234567890abcdef"), self.inbox)
        self.assertNotIn(job, self.jobs)
        self.assertTrue((legacy / "alerts.json").exists())
