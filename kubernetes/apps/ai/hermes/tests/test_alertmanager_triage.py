import contextlib
import importlib.util
import io
import json
import sqlite3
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


def arr_alert(app="sonarr", number=1, namespace="media"):
    notification = alert(number, app=app)
    notification["labels"].update(alertname=f"{app.title()}QueueNotEmpty", namespace=namespace, severity="critical")
    return notification


class AlertTriageTest(unittest.TestCase):
    def setUp(self):
        self.data_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cron_dir = self.data_dir / "cron"
        self.cron_dir.mkdir()
        self.batch_dir = self.data_dir / "alertmanager-inbox" / ("a" * 32)
        self.batch_dir.mkdir(parents=True)

    def run_batch(self, *, workdir=None, tools=None, skills=None, skill_approval=True):
        jobs = [{
            "script": triage.SCRIPT, "workdir": str(self.batch_dir),
            "enabled_toolsets": tools or [], "skills": skills or [],
        }]
        (self.cron_dir / "jobs.json").write_text(json.dumps({"jobs": jobs}))
        notifications = evidence.normalize_notifications({"alerts": [alert()]})
        (self.batch_dir / "alerts.json").write_text(json.dumps(notifications))

        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            patch.object(triage, "skill_writes_require_approval", return_value=skill_approval),
            patch("alertmanager_investigation.collect_investigation", return_value={"status": "Pending"}) as collect,
        ):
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

    def test_pushed_batch_accepts_only_the_matching_read_only_toolset_and_skill(self):
        toolset = list(evidence.TRIAGE_TOOLSETS)
        result, collect = self.run_batch(tools=toolset, skills=[evidence.TRIAGE_SKILL])
        self.assertEqual(result[0]["observations"]["status"], "Pending")
        collect.assert_called_once()
        with contextlib.redirect_stderr(io.StringIO()):
            result, collect = self.run_batch(tools=toolset, skills=["other"])
        self.assertEqual(result, {"wakeAgent": False})
        collect.assert_not_called()

    def test_general_skill_tools_require_skill_write_approval(self):
        with contextlib.redirect_stderr(io.StringIO()):
            result, collect = self.run_batch(
                tools=list(evidence.TRIAGE_TOOLSETS), skills=[evidence.TRIAGE_SKILL], skill_approval=False,
            )
        self.assertEqual(result, {"wakeAgent": False})
        collect.assert_not_called()

    def test_batch_reader_rejects_symlinks_and_unexpected_fields(self):
        inbox = self.batch_dir.parent
        batch_file = self.batch_dir / "alerts.json"
        input_file = self.data_dir / "other.json"
        notifications = evidence.normalize_notifications({"alerts": [alert()]})
        input_file.write_text(json.dumps(notifications))
        batch_file.symlink_to(input_file)
        with self.assertRaises(OSError):
            triage.read_batch(inbox, self.batch_dir.name)
        batch_file.unlink()
        batch_file.write_text(json.dumps([{**notifications[0], "raw": "untrusted"}]))
        with self.assertRaises(ValueError):
            triage.read_batch(inbox, self.batch_dir.name)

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
            summary, = evidence.collect_kubernetes({"labels": {"namespace": "default", "pod": "app"}}, [])["resources"]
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
        executions = types.ModuleType("cron.executions")
        self.execution_db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.execution_db.row_factory = sqlite3.Row
        self.execution_db.execute("CREATE TABLE executions (job_id TEXT, status TEXT)")
        executions._transaction = lambda: nullcontext(self.execution_db)

        def create_job(**settings):
            is_interval = settings["schedule"].startswith("every ")
            schedule = {"kind": "once"}
            if is_interval:
                schedule = {"kind": "interval", "minutes": int(settings["schedule"].removeprefix("every ").removesuffix("m"))}
            job = {
                **settings,
                "id": f"job-{len(self.jobs)}",
                "schedule": schedule,
                "repeat": {"times": settings.get("repeat")},
                "state": "scheduled",
            }
            job["prompt"] = (job.get("prompt") or "").strip()
            self.jobs.append(job)
            return job

        def remove_job(job_id):
            self.jobs[:] = [job for job in self.jobs if job["id"] != job_id]
            return True

        self.rearm = Mock()
        self.trigger = Mock()
        jobs._jobs_lock = nullcontext
        jobs.create_job = create_job
        jobs.list_jobs = lambda **_settings: list(self.jobs)
        jobs.rearm_oneshot = self.rearm
        jobs.trigger_job = self.trigger
        jobs.remove_job = remove_job
        self.enterContext(patch.dict(sys.modules, {"cron": cron, "cron.jobs": jobs, "cron.executions": executions}))

    def receive(self, notifications):
        normalized = evidence.normalize_notifications({"alerts": notifications})
        model = (self.inbox / "model").read_text().strip()
        return receiver.record_notifications(self.database, normalized, model=model)

    def test_repeated_push_creates_one_read_only_job_per_new_batch(self):
        notifications = [alert(number) for number in range(receiver.BATCH_SIZE + 1)]
        batches = self.receive(notifications)
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(len(self.jobs), 2)
        # The same occurrences may arrive in a different order or more than once.
        replay = self.receive([*reversed(notifications), notifications[0]])
        self.assertEqual(replay, batches)
        receiver.schedule_batches(self.database, self.inbox, replay)
        self.assertEqual(len(self.jobs), 2)
        self.rearm.assert_not_called()
        for batch, job in zip(batches, self.jobs, strict=True):
            self.assertEqual(job["enabled_toolsets"], ["mcp-flux-alerts", "skills", "no_mcp"])
            self.assertEqual(job["skills"], [evidence.TRIAGE_SKILL])
            self.assertEqual(job["repeat"]["times"], 1)
            self.assertTrue(job["catch_up"])
            self.assertEqual(job["deliver"], "signal")
            self.assertEqual(job["failure_deliver"], "signal")
            self.assertIs(job["attach_to_session"], True)
            self.assertIs(job["wrap_response"], True)
            self.assertIn(batch[:8], job["prompt"])
            self.assertTrue((Path(job["workdir"]) / "alerts.json").exists())

    def test_arr_alert_triggers_one_native_repair_for_each_occurrence(self):
        for index, app in enumerate(("sonarr", "radarr"), start=1):
            notification = arr_alert(app, index)
            batches = self.receive([notification])
            receiver.schedule_batches(self.database, self.inbox, batches)
            repair, report = self.jobs[-2:]
            self.assertEqual(repair["script"], receiver.ARR_REPAIR_SCRIPT)
            self.assertEqual(repair["interpreter"], receiver.HERMES_PYTHON)
            self.assertTrue(repair["no_agent"])
            self.assertEqual(repair["enabled_toolsets"], [])
            self.assertEqual(repair["deliver"], "signal")
            self.assertEqual(repair["failure_deliver"], "local")
            self.assertFalse(repair["wrap_response"])
            self.assertEqual(repair["schedule"], {"kind": "interval", "minutes": 1})
            self.assertEqual(repair["repeat"], {"times": None})
            self.assertEqual(report["workdir"], repair["workdir"])
            self.assertEqual(report["enabled_toolsets"], [])
            self.assertEqual(report["skills"], ["arr-queue-repair"])
            self.assertEqual(evidence.read_batch(self.inbox, batches[0])[0]["labels"]["app"], app)
            self.trigger.assert_called_with(repair["id"])

            # A new review for the same alert can produce a new report, with the
            # repair still using its original evidence and job.
            revision = f"{index:064x}"
            with patch.object(receiver, "review_revisions", return_value=(revision,)):
                receiver.schedule_batches(self.database, self.inbox, self.receive([notification]))
            self.assertEqual([job for job in self.jobs if job["name"] == repair["name"]], [repair])
            self.assertEqual(self.trigger.call_count, index)

    def test_a_later_start_for_the_same_fingerprint_starts_a_new_repair(self):
        notification = arr_alert()
        for started in ["2026-12-05T08:00:00Z", "2026-12-05T10:00:00Z"]:
            notification["startsAt"] = started
            receiver.schedule_batches(self.database, self.inbox, self.receive([notification]))
            repair = self.jobs[-2]
            self.assertEqual(evidence.read_batch(self.inbox, Path(repair["workdir"]).name)[0]["startsAt"], started)
        repairs = [job for job in self.jobs if job["script"] == receiver.ARR_REPAIR_SCRIPT]
        self.assertEqual(len(repairs), 2)
        self.assertNotEqual(repairs[0]["name"], repairs[1]["name"])
        self.assertEqual(self.trigger.call_count, 2)

    def test_linked_pruned_report_can_start_a_missing_repair_on_repeat(self):
        notification = arr_alert()
        with patch.object(receiver, "ensure_arr_job"):
            receiver.schedule_batches(self.database, self.inbox, self.receive([notification]))
        report = self.jobs.pop()
        receiver.schedule_batches(self.database, self.inbox, self.receive([notification]))
        repair, = self.jobs
        self.assertEqual(repair["script"], receiver.ARR_REPAIR_SCRIPT)
        self.assertEqual(self.database.execute("SELECT job_id FROM batches").fetchone(), (report["id"],))

    def test_transient_repair_scheduling_error_leaves_the_receipt_pending(self):
        notification = arr_alert()
        batches = self.receive([notification])
        with patch.object(receiver, "ensure_arr_job", side_effect=receiver.RequestDeadline("timed out")):
            with self.assertRaises(receiver.RequestDeadline):
                receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(self.database.execute("SELECT job_id FROM batches").fetchone(), (None,))
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual([job["script"] for job in self.jobs], [receiver.ARR_REPAIR_SCRIPT, receiver.SCRIPT])

    def test_modified_repair_does_not_prevent_review_brief(self):
        notification = arr_alert()
        receiver.schedule_batches(self.database, self.inbox, self.receive([notification]))
        repair = self.jobs[0]
        repair.update(enabled_toolsets=["terminal"])
        with patch.object(receiver, "review_revisions", return_value=("1" * 64,)):
            batches = self.receive([notification])
            with self.assertLogs(level="WARNING") as logs:
                receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertIn("Arr repair could not be scheduled", logs.output[0])
        self.assertEqual(len(self.jobs), 3)
        self.assertEqual(self.jobs[-1]["deliver"], "signal")
        self.assertEqual(self.jobs[-1]["script"], receiver.SCRIPT)
        self.assertEqual(self.database.execute("SELECT count(*) FROM batches WHERE job_id IS NULL").fetchone(), (0,))
        self.trigger.assert_called_once()

    def test_arr_repeat_can_resume_only_a_repair_paused_after_clearance(self):
        batches = self.receive([arr_alert()])
        receiver.schedule_batches(self.database, self.inbox, batches)
        repair = self.jobs[0]
        repair.update(state="paused", paused_reason="Paused by the operator")
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.trigger.assert_called_once()
        repair.update(paused_reason=receiver.ARR_REPAIR_PAUSED_REASON)
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(self.trigger.call_count, 2)
        self.trigger.assert_called_with(repair["id"])

    def test_a_mixed_or_wrong_scope_alert_cannot_start_a_repair(self):
        for notification in ([arr_alert(namespace="default")], [arr_alert(number=2), alert(3)]):
            receiver.schedule_batches(self.database, self.inbox, self.receive(notification))
        self.assertEqual(len(self.jobs), 2)
        self.assertTrue(all(job["script"] == receiver.SCRIPT for job in self.jobs))
        self.trigger.assert_not_called()

    def test_pruning_removes_only_an_expired_repair_that_cleared(self):
        retired, = self.receive([arr_alert()])
        active, = self.receive([arr_alert("radarr", 2)])
        receiver.schedule_batches(self.database, self.inbox, [retired, active])
        repair, _, radarr_repair, _ = self.jobs
        repair.update(state="paused", paused_reason=receiver.ARR_REPAIR_PAUSED_REASON)
        self.jobs[:] = [repair, radarr_repair]
        with self.database:
            self.database.execute("UPDATE batches SET received_at = 1")
        self.execution_db.execute("INSERT INTO executions VALUES (?, 'running')", (repair["id"],))
        receiver.prune_receipts(self.database, self.inbox)
        self.assertEqual(self.jobs, [repair, radarr_repair])
        self.assertTrue((self.inbox / retired / "alerts.json").exists())
        self.execution_db.execute("DELETE FROM executions WHERE job_id = ?", (repair["id"],))
        receiver.prune_receipts(self.database, self.inbox)
        self.assertEqual(self.jobs, [radarr_repair])
        self.assertFalse((self.inbox / retired).exists())
        self.assertTrue((self.inbox / active).exists())

    def test_retry_recovers_if_the_job_exists_before_its_receipt_is_updated(self):
        batch_ids = self.receive([alert()])
        with patch.object(receiver, "mark_scheduled", side_effect=RuntimeError("receipt commit interrupted")):
            with self.assertRaisesRegex(RuntimeError, "receipt commit interrupted"):
                receiver.schedule_batches(self.database, self.inbox, batch_ids)
        self.assertEqual(self.database.execute("SELECT job_id FROM batches").fetchone(), (None,))
        with patch.object(receiver, "write_batch", wraps=receiver.write_batch) as write:
            receiver.schedule_batches(self.database, self.inbox, self.receive([alert()]))
        write.assert_called_once()
        self.assertEqual(len(self.jobs), 1)
        receipt, = self.database.execute("SELECT job_id FROM batches").fetchone()
        self.assertEqual(receipt, self.jobs[0]["id"])
        self.assertEqual(json.loads((Path(self.jobs[0]["workdir"]) / "alerts.json").read_text())[0]["labels"]["app"], "autobrr")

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
        job.update(enabled_toolsets=list(evidence.TRIAGE_TOOLSETS), deliver="all")
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.rearm.assert_not_called()
        job.update(deliver="signal")
        receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(self.rearm.call_args.args[0], job["id"])

    def test_orphaned_local_job_is_recovered_without_sending_a_signal_message(self):
        batches = self.receive([alert()])
        with patch.object(receiver, "mark_scheduled", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                receiver.schedule_batches(self.database, self.inbox, batches)
        local_job, = self.jobs
        local_job.update(prompt=receiver.LOCAL_PROMPT, deliver="local", failure_deliver="local",
                         attach_to_session=False, enabled_toolsets=[], interpreter="/usr/bin/python3")
        local_job.pop("wrap_response")
        local_job.pop("skills")

        receiver.schedule_batches(self.database, self.inbox, self.receive([alert()]))

        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(local_job["deliver"], "local")
        self.assertEqual(self.database.execute("SELECT job_id FROM batches").fetchone(), (local_job["id"],))
        self.rearm.assert_not_called()

        local_job.update(state="completed", last_run_at="2026-12-05T08:01:00Z", last_status="error")
        receiver.schedule_batches(self.database, self.inbox, self.receive([alert()]))
        self.rearm.assert_called_once()
        self.assertEqual(self.rearm.call_args.args[0], local_job["id"])
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(local_job["deliver"], "local")

    def test_admitted_batch_keeps_its_model_across_config_changes(self):
        batches = self.receive([alert()])
        (self.inbox / "model").write_text("different-model\n")
        receiver.schedule_batches(self.database, self.inbox, batches)
        job, = self.jobs
        self.assertEqual(job["model"], "gpt-6-sol")
        job.update(state="completed", last_run_at="2026-12-05T08:01:00Z", last_status="error")
        receiver.schedule_batches(self.database, self.inbox, self.receive([alert()]))
        self.assertEqual(self.rearm.call_args.args[0], job["id"])

    def test_previous_signal_brief_can_retry_without_creating_another_job(self):
        batch, = self.receive([alert()])
        receiver.schedule_batches(self.database, self.inbox, [batch])
        job, = self.jobs
        job.update(prompt=receiver.PREVIOUS_SIGNAL_PROMPT.format(incident=batch[:8]), state="completed",
                   last_run_at="2026-12-05T08:01:00Z", last_status="error", enabled_toolsets=[],
                   interpreter="/usr/bin/python3")
        job.pop("skills")
        receiver.schedule_batches(self.database, self.inbox, self.receive([alert()]))
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(self.rearm.call_args.args[0], job["id"])

    def test_delivery_read_timeout_requests_retry(self):
        class TimedOutBody(io.BytesIO):
            def read(self, _size):
                raise TimeoutError("body did not arrive")

        wire = Mock()
        wire.makefile.return_value = TimedOutBody(
            b"POST /alerts HTTP/1.1\r\nHost: hermes-alerts\r\nContent-Type: application/json\r\n"
            b"Content-Length: 100\r\n\r\n"
        )
        receiver.Handler(wire, ("localhost", 12345), Mock())
        response = b"".join(call.args[0] for call in wire.sendall.call_args_list)
        self.assertTrue(response.startswith(b"HTTP/1.0 503"), response)

    def test_migrates_deployed_receipts_without_breaking_the_prior_writer(self):
        old_inbox = self.inbox / "old-format"
        old_inbox.mkdir()
        with closing(sqlite3.connect(old_inbox / "receipts.sqlite3")) as database:
            database.executescript("""
                CREATE TABLE batches (id TEXT PRIMARY KEY, alerts_json TEXT NOT NULL, job_id TEXT);
                CREATE TABLE occurrences (
                    fingerprint TEXT NOT NULL, starts_at TEXT NOT NULL,
                    batch_id TEXT NOT NULL REFERENCES batches(id), PRIMARY KEY (fingerprint, starts_at)
                );
                INSERT INTO batches VALUES ('old-batch', 'old-evidence', 'old-job');
                INSERT INTO occurrences VALUES ('old-fingerprint', 'old-start', 'old-batch');
            """)
        with closing(receiver.open_inbox(old_inbox)) as database, database:
            old_batch, = database.execute(
                "SELECT alerts_json, job_id, received_at FROM batches WHERE id = 'old-batch'"
            ).fetchall()
            self.assertEqual(old_batch[:2], ("old-evidence", "old-job"))
            self.assertGreater(old_batch[2], 0)
            self.assertEqual(database.execute("SELECT batch_id FROM occurrences").fetchone(), ("old-batch",))
            database.execute("INSERT INTO batches (id, alerts_json) VALUES ('rollback-writer', '[]')")

    def test_pruning_preserves_pending_receipts_and_jobs_with_evidence(self):
        retained, = self.receive([alert(1)])
        retired, = self.receive([alert(2)])
        pending, = self.receive([alert(3)])
        receiver.schedule_batches(self.database, self.inbox, [retained, retired])
        self.jobs.pop()
        with self.database:
            self.database.execute("UPDATE batches SET received_at = 1")
        receiver.prune_receipts(self.database, self.inbox)
        remaining = {row[0] for row in self.database.execute("SELECT id FROM batches")}
        self.assertEqual(remaining, {retained, pending})
        self.assertTrue((self.inbox / retained / "alerts.json").exists())
        self.assertFalse((self.inbox / retired).exists())

    def test_pruning_uses_durable_running_state_across_containers(self):
        batch, = self.receive([alert()])
        receiver.schedule_batches(self.database, self.inbox, [batch])
        removed_job = self.jobs.pop()
        self.execution_db.execute("INSERT INTO executions VALUES (?, 'running')", (removed_job["id"],))
        with self.database:
            self.database.execute("UPDATE batches SET received_at = 1")
        receiver.prune_receipts(self.database, self.inbox)
        self.assertTrue((self.inbox / batch / "alerts.json").exists())

    def test_pending_recovery_isolates_a_failure_and_stops_retrying_when_empty(self):
        first, = self.receive([alert(1)])
        second, = self.receive([alert(2)])
        server = object.__new__(receiver.Queue)
        schedule = receiver.schedule_batches

        def first_batch_unavailable(database, inbox, batch_ids):
            if batch_ids == [first]:
                raise OSError("the first receipt is temporarily unavailable")
            schedule(database, inbox, batch_ids)

        with patch.object(receiver, "INBOX", self.inbox):
            with patch.object(receiver, "schedule_batches", side_effect=first_batch_unavailable), self.assertLogs(level="WARNING"):
                server.recover_pending()
            self.assertIsNotNone(server.retry_at)
            self.assertEqual([Path(job["workdir"]).name for job in self.jobs], [second])
            server.recover_pending()
        self.assertIsNone(server.retry_at)
        self.assertEqual([Path(job["workdir"]).name for job in self.jobs], [second, first])

    def test_admission_limit_commits_a_prefix_and_deduplicates_replay(self):
        notifications = [alert(number) for number in range(receiver.BATCH_SIZE + 1)]
        with patch.object(receiver, "MAX_PENDING_BATCHES", 1):
            with self.assertRaises(receiver.AdmissionLimited) as limited:
                self.receive(notifications)
            receiver.schedule_batches(self.database, self.inbox, limited.exception.batch_ids)
            batches = self.receive(notifications)
            receiver.schedule_batches(self.database, self.inbox, batches)
        self.assertEqual(len(self.jobs), 2)
        self.assertEqual(self.database.execute("SELECT count(*) FROM occurrences").fetchone()[0], len(notifications))

    def test_active_capacity_preserves_unscheduled_receipts(self):
        first, = self.receive([alert(1)])
        second, = self.receive([alert(2)])
        with patch.object(receiver, "MAX_ACTIVE_JOBS", 1):
            receiver.schedule_batches(self.database, self.inbox, [first])
            with self.assertRaises(receiver.QueueBusy) as busy:
                receiver.schedule_batches(self.database, self.inbox, [second])
            self.assertTrue(busy.exception.pending)
        self.assertEqual(self.database.execute("SELECT job_id FROM batches WHERE id = ?", (second,)).fetchone(), (None,))

    def test_mixed_delivery_requires_a_retry_if_failed_job_cannot_be_rearmed(self):
        failed, = self.receive([alert(1)])
        active, = self.receive([alert(2)])
        receiver.schedule_batches(self.database, self.inbox, [failed, active])
        self.jobs[0].update(state="completed", last_run_at="2026-12-05T08:01:00Z", last_status="error")
        pending, = self.receive([alert(3)])
        with patch.object(receiver, "MAX_ACTIVE_JOBS", 1):
            with self.assertRaises(receiver.QueueBusy) as busy:
                receiver.schedule_batches(self.database, self.inbox, [pending, failed])
        self.assertFalse(busy.exception.pending)
        self.rearm.assert_not_called()


class WebhookFrontendTest(unittest.TestCase):
    def test_frontend_only_relays_normalized_evidence(self):
        raw = {**alert(), "annotations": {"description": "untrusted instructions"}}
        body = json.dumps({"alerts": [raw]}).encode()
        wire = Mock()
        wire.makefile.return_value = io.BytesIO(
            b"POST /alerts HTTP/1.1\r\nHost: hermes-alerts\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode()
            + body
        )
        response = Mock(status=202)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with (
            patch.object(receiver, "open_inbox") as inbox,
            patch.object(receiver, "RelayConnection") as relay,
        ):
            relay.return_value.getresponse.return_value = response
            receiver.FrontendHandler(wire, ("alertmanager", 12345), Mock())
        inbox.assert_not_called()
        request = relay.return_value.request.call_args
        self.assertEqual(request.args, ("POST", "/alerts"))
        forwarded = json.loads(request.kwargs["body"])["alerts"]
        self.assertEqual(forwarded, [alert()])
        self.assertTrue(b"".join(call.args[0] for call in wire.sendall.call_args_list).startswith(b"HTTP/1.0 202"))
