import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, call, patch


script = Path(__file__).resolve().parents[1] / "app/resources/arr-repair.py"
sys.path.insert(0, str(script.parent))
spec = importlib.util.spec_from_file_location("arr_repair", script)
repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)

DOWNLOAD = "FixtureDownload42"
EVENT = "2f220b85-bf93-461c-9d44-5b1c93c54d30"
NEXT_EVENT = "3d43813e-30a9-4d6d-a906-b8a97cc2aa59"
FOLDER = "/data/downloads/torrents/complete/sonarr/Release"
VIDEO = f"{FOLDER}/release.mkv"
SAMPLE = f"{FOLDER}/sample.mkv"
ARCHIVE = f"{FOLDER}/release.r00"
ALERT = {
    "labels": {"alertname": "SonarrQueueNotEmpty", "app": "sonarr", "namespace": "media", "severity": "critical"},
    "fingerprint": "0123456789abcdef",
    "startsAt": "2026-12-07T01:23:45Z",
}
OCCURRENCE = f"{ALERT['fingerprint']}/{ALERT['startsAt']}"


def notice_ledger():
    cron = ModuleType("cron")
    executions = ModuleType("cron.executions")
    executions.get_execution = Mock(return_value=None)
    executions.cancellable_execution = Mock()
    return {"cron": cron, "cron.executions": executions}, executions


class RepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        state = patch.object(repair, "STATE", Path(temp.name) / "alerts.sqlite3")
        state.start()
        self.addCleanup(state.stop)
        repair.initialize()
        repair.admit("sonarr", DOWNLOAD, EVENT)
        self.arr = Mock()
        self.arr.name = "sonarr"
        self.arr.queue_alert_active.return_value = True
        self.row = {
            "id": 45,
            "seriesId": 7,
            "episodeId": 8,
            "downloadId": DOWNLOAD,
            "title": "Example release",
            "outputPath": FOLDER,
            "status": "completed",
            "trackedDownloadStatus": "warning",
            "trackedDownloadState": "importBlocked",
            "statusMessages": [
                {"title": "One or more episodes expected in this release were not imported or missing from the release", "messages": []},
                {"title": "release.mkv", "messages": ["Sample"]},
            ],
        }
        self.arr.queue.return_value = [self.row]
        self.arr.path_type.return_value = "folder"
        self.arr.videos.return_value = {VIDEO}
        self.arr.inventory.return_value = ({VIDEO}, True)
        self.arr.import_candidates.return_value = [{"path": VIDEO, "rejections": [{"reason": "Sample"}]}]
        self.arr.search_blocker.return_value = None
        self.arr.metadata_deadline.return_value = None
        self.arr.history.return_value = []

    def job(self):
        with closing(repair.database()) as db:
            return db.execute("SELECT * FROM alerts").fetchone()

    def test_write_guard_checks_the_original_unsilenced_occurrence(self):
        arr = repair.Arr("sonarr", ALERT, key="fixture")
        with patch.object(repair, "_alert_state", side_effect=[
            {"status": "active"}, {"status": "active", "silenced": True}, {"status": "unknown"}
        ]) as check:
            self.assertTrue(arr.queue_alert_active())
            self.assertFalse(arr.queue_alert_active())
            self.assertFalse(arr.queue_alert_active())
        self.assertEqual([call(ALERT)] * 3, check.call_args_list)

    def test_active_job_only_inspects_confirmed_downloads_in_its_scope(self):
        repair.admit("sonarr", "old-case", NEXT_EVENT, "other-occurrence")
        with patch.object(repair, "_alert_state", return_value={"status": "active"}), \
                patch.object(repair, "discover"), patch.object(repair, "reconcile_reviews"), \
                patch.object(repair, "inspect") as inspect, patch("builtins.print") as output:
            self.assertFalse(repair.run_once(self.arr, ALERT))
            inspect.assert_not_called()
            self.assertTrue(repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE))
            self.assertFalse(repair.run_once(self.arr, ALERT))
            inspect.assert_called_once()
            self.assertEqual(DOWNLOAD, inspect.call_args.args[1]["download_id"])
            output.assert_not_called()

    def test_new_active_scope_retires_old_cases_before_applying_capacity(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, "superseded-alert")
        repair.update(self.job(), "review", action_at=7, note="Verify the prior action")
        with patch.object(repair, "MAX_ACTIVE", 1), \
                patch.object(repair, "_alert_state", return_value={"status": "active"}), \
                patch.object(repair, "discover", side_effect=lambda *_: repair.admit(
                    "sonarr", "new-case", NEXT_EVENT, OCCURRENCE,
                )) as discover, patch.object(repair, "inspect") as inspect:
            self.assertFalse(repair.run_once(self.arr, ALERT))
        discover.assert_called_once()
        self.assertIsNotNone(self.job()["retired_at"])
        self.assertEqual("review", self.job()["state"])
        self.assertEqual(7, self.job()["action_at"])
        inspect.assert_called_once()
        self.assertEqual("new-case", inspect.call_args.args[1]["download_id"])

    def test_verification_continues_after_the_occurrence_clears(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        repair.update(self.job(), "verify-retry", action_at=repair.time())
        self.arr.queue.return_value = []
        self.arr.history.return_value = [{
            "eventType": "downloadFolderImported",
            "date": repair.datetime.fromtimestamp(repair.time()).astimezone().isoformat(),
        }]
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}), \
                patch.object(repair, "discover") as discover:
            self.assertTrue(repair.run_once(self.arr, ALERT))
        discover.assert_not_called()
        self.arr.retry_import.assert_not_called()
        self.arr.blocklist.assert_not_called()
        self.assertEqual("done", self.job()["state"])

    def test_still_waiting_for_verification_prevents_pause_and_output(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        repair.update(self.job(), "verify-retry", delay=60, action_at=repair.time())
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}), \
                patch("builtins.print") as output:
            self.assertFalse(repair.run_once(self.arr, ALERT))
            output.assert_not_called()
        self.assertEqual("verify-retry", self.job()["state"])

    def test_clearance_retries_the_summary_until_its_delivery_is_confirmed(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        attempted = repair.time() - repair.VERIFY_WAIT - 1
        repair.update(
            self.job(), "verify-blocklist", action_at=attempted, title="Untrusted release text",
        )
        now = repair.time()
        self.arr.queue.return_value = []
        modules, executions = notice_ledger()
        running = {"id": "first", "job_id": "job", "status": "running", "pid": repair.os.getppid()}
        executions.cancellable_execution.return_value = running
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}), \
                patch.dict(sys.modules, modules), patch.object(repair, "time", return_value=now) as clock, \
                patch("builtins.print") as output:
            self.assertFalse(repair.run_once(self.arr, ALERT, "job"))
            output.assert_called_once()
            message = output.call_args.args[0]
            self.assertIsNone(self.job()["clearance_emitted_at"])
            executions.get_execution.return_value = {**running, "status": "failed", "delivery_outcome": "delivered"}
            self.arr.reset_mock()
            self.assertFalse(repair.run_once(self.arr, ALERT, "job"))
            output.assert_called_once()
            clock.return_value += repair.CLEARANCE_RETRY_WAIT
            executions.cancellable_execution.return_value = {**running, "id": "second"}
            self.assertFalse(repair.run_once(self.arr, ALERT, "job"))
            self.assertEqual([call(message), call(message)], output.call_args_list)
            self.assertEqual("second", repair.read_notice("sonarr", OCCURRENCE)["attempt_id"])
            executions.get_execution.return_value = {
                **running, "id": "second", "status": "completed", "delivery_outcome": "delivered",
            }
            self.assertTrue(repair.run_once(self.arr, ALERT, "job"))
            self.assertEqual([call("first"), call("first"), call("second")], executions.get_execution.call_args_list)
            self.assertIsNone(repair.read_notice("sonarr", OCCURRENCE))
            self.assertEqual([call(message), call(message)], output.call_args_list)
        self.assertIn("Sonarr", message)
        self.assertIn(repair._case_name("sonarr", DOWNLOAD), message)
        self.assertNotIn(DOWNLOAD, message)
        self.assertNotIn("Untrusted", message)
        self.assertEqual("review", self.job()["state"])
        self.assertEqual(attempted, self.job()["action_at"])
        self.assertIn("could not verify", self.job()["note"])
        self.assertIsNotNone(self.job()["retired_at"])
        self.assertIsNotNone(self.job()["clearance_emitted_at"])
        self.assertEqual([], self.arr.mock_calls)

    def test_clearance_adopts_legacy_unscoped_actions_for_verification_and_notice(self):
        attempted = repair.time() - repair.VERIFY_WAIT - 1
        repair.update(self.job(), "verify-blocklist", action_at=attempted)
        self.assertEqual("", self.job()["occurrence"])
        self.arr.queue.return_value = []
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}), \
                patch.object(repair, "discover") as discover:
            self.assertFalse(repair.run_once(self.arr, ALERT))
        self.assertEqual("review", self.job()["state"])
        self.assertEqual(OCCURRENCE, self.job()["occurrence"])
        self.assertEqual(attempted, self.job()["action_at"])
        self.assertEqual([[DOWNLOAD, attempted]], json.loads(repair.read_notice("sonarr", OCCURRENCE)["cases_json"]))
        discover.assert_not_called()
        self.arr.retry_import.assert_not_called()
        self.arr.blocklist.assert_not_called()

    def test_clearance_does_not_offer_a_notice_from_an_unowned_execution(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        repair.update(self.job(), "review", action_at=repair.time())
        modules, executions = notice_ledger()
        executions.cancellable_execution.return_value = {
            "id": "foreign-run", "job_id": "job", "status": "running", "pid": repair.os.getppid() + 1,
        }
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}), \
                patch.dict(sys.modules, modules), patch("builtins.print") as output:
            self.assertFalse(repair.run_once(self.arr, ALERT, "job"))
        output.assert_not_called()
        self.assertIsNone(repair.read_notice("sonarr", OCCURRENCE)["attempt_id"])

    def test_pending_notice_does_not_suspend_a_returning_alert(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        repair.update(self.job(), "review", action_at=repair.time())
        modules, executions = notice_ledger()
        running = {"id": "first", "job_id": "job", "status": "running", "pid": repair.os.getppid()}
        executions.cancellable_execution.return_value = running
        states = [{"status": "not listed"}, {"status": "active"}, {"status": "active"}]
        with patch.object(repair, "_alert_state", side_effect=states), patch.dict(sys.modules, modules), \
                patch.object(repair, "time", return_value=repair.time()) as clock, \
                patch.object(repair, "discover", side_effect=lambda *_: repair.admit(
                    "sonarr", "new-download", NEXT_EVENT, OCCURRENCE,
                )) as discover, patch.object(repair, "inspect") as inspect, patch("builtins.print") as output:
            self.assertFalse(repair.run_once(self.arr, ALERT, "job"))
            output.assert_called_once()
            discover.assert_not_called()
            inspect.assert_not_called()

            clock.return_value += repair.CLEARANCE_RETRY_WAIT
            executions.get_execution.return_value = {**running, "status": "completed", "delivery_outcome": "failed"}
            executions.cancellable_execution.return_value = {**running, "id": "second"}
            self.assertFalse(repair.run_once(self.arr, ALERT, "job"))
            self.assertEqual("second", repair.read_notice("sonarr", OCCURRENCE)["attempt_id"])
            self.assertEqual(2, output.call_count)
            discover.assert_called_once_with(self.arr, OCCURRENCE)
            inspect.assert_called_once()
            self.assertEqual("new-download", inspect.call_args.args[1]["download_id"])

            executions.get_execution.return_value = {
                **running, "id": "second", "status": "completed", "delivery_outcome": "delivered",
            }
            self.assertFalse(repair.run_once(self.arr, ALERT, "job"))
            self.assertIsNone(repair.read_notice("sonarr", OCCURRENCE))
            self.assertEqual(2, discover.call_count)
            self.assertEqual(2, output.call_count)

    def test_unknown_and_suppressed_alerts_stay_armed_without_inspections(self):
        states = [
            {"status": "unknown"},
            {"status": "suppressed", "silenced": True},
            {"status": "active", "inhibited": True},
        ]
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        with patch.object(repair, "_alert_state", side_effect=states), \
                patch.object(repair, "discover") as discover, patch.object(repair, "inspect") as inspect:
            for state in states:
                with self.subTest(state=state):
                    self.assertFalse(repair.run_once(self.arr, ALERT))
        discover.assert_not_called()
        inspect.assert_not_called()

    def test_retired_case_retains_legacy_state_and_rejoins_the_same_alert_on_discovery(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        original_due = self.job()["due"]
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}):
            self.assertTrue(repair.run_once(self.arr, ALERT))
        self.assertEqual("inspect", self.job()["state"])
        self.assertEqual(original_due, self.job()["due"])
        self.assertIsNotNone(self.job()["retired_at"])
        with closing(repair.database()) as db:
            legacy_due = db.execute(
                "SELECT download_id FROM alerts WHERE state IN ('inspect', 'verify-retry', 'verify-blocklist') "
                "AND due <= ?",
                (repair.time(),),
            ).fetchone()
        self.assertEqual(DOWNLOAD, legacy_due["download_id"])
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        self.assertIsNone(self.job()["retired_at"])
        self.assertEqual(OCCURRENCE, self.job()["occurrence"])

    def test_new_occurrence_keeps_retired_review_action_checkpoint(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        requested_at = repair.time()
        repair.update(self.job(), "review", action_at=requested_at, note="Check the result")
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}), \
                patch("builtins.print") as output:
            self.assertFalse(repair.run_once(self.arr, ALERT))
            output.assert_not_called()
        self.assertTrue(repair.admit("sonarr", DOWNLOAD, EVENT, "next-occurrence"))
        self.assertEqual("review", self.job()["state"])
        self.assertEqual(requested_at, self.job()["action_at"])
        self.assertEqual("Check the result", self.job()["note"])
        self.assertIsNone(self.job()["retired_at"])

    def test_expired_receipt_does_not_discard_an_uncertain_action(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        old = repair.time() - repair.RETENTION - 100
        repair.update(
            self.job(), "review", action_at=old, retired_at=old, note="The repair result is unknown",
            delay=-repair.RETENTION - 100,
        )
        with closing(repair.database()) as db, db:
            db.execute("UPDATE deliveries SET created = ?", (old,))
        self.assertTrue(repair.admit("sonarr", DOWNLOAD, EVENT, "next-occurrence"))
        row = self.job()
        self.assertEqual("review", row["state"])
        self.assertEqual(old, row["action_at"])
        self.assertEqual("The repair result is unknown", row["note"])
        self.assertIsNone(row["retired_at"])

    def test_legacy_unscoped_case_without_receipt_does_not_block_admission(self):
        with closing(repair.database()) as db, db:
            db.execute("DELETE FROM deliveries")
        repair.initialize()
        with patch.object(repair, "MAX_ACTIVE", 1):
            self.assertTrue(repair.admit("sonarr", "new-download", NEXT_EVENT, OCCURRENCE))
            self.assertFalse(repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE))
            with closing(repair.database()) as db, db:
                db.execute("UPDATE alerts SET state = 'done' WHERE download_id = 'new-download'")
            self.assertTrue(repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE))
        with closing(repair.database()) as db:
            old = db.execute("SELECT * FROM alerts WHERE download_id = ?", (DOWNLOAD,)).fetchone()
        self.assertIsNone(old["retired_at"])
        self.assertEqual(OCCURRENCE, old["occurrence"])
        self.assertEqual("inspect", old["state"])

    def test_retired_case_reactivation_does_not_exceed_active_capacity(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}):
            self.assertTrue(repair.run_once(self.arr, ALERT))
        with patch.object(repair, "MAX_ACTIVE", 1):
            self.assertTrue(repair.admit("sonarr", "other-id", NEXT_EVENT, "next-occurrence"))
            self.assertFalse(repair.admit("sonarr", DOWNLOAD, EVENT, "next-occurrence"))
        with closing(repair.database()) as db:
            rows = db.execute("SELECT download_id, retired_at FROM alerts ORDER BY download_id").fetchall()
        self.assertIsNotNone(rows[0]["retired_at"])
        self.assertIsNone(rows[1]["retired_at"])

    def test_migration_preserves_existing_pending_and_ambiguous_action_states(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(repair, "STATE", Path(temp) / "legacy.sqlite3"):
            with closing(repair.database()) as db, db:
                db.executescript("""
                    CREATE TABLE alerts (
                        app TEXT NOT NULL,
                        download_id TEXT NOT NULL COLLATE NOCASE,
                        created REAL NOT NULL,
                        due REAL NOT NULL,
                        state TEXT NOT NULL,
                        title TEXT NOT NULL DEFAULT '',
                        note TEXT NOT NULL DEFAULT '',
                        path TEXT NOT NULL DEFAULT '',
                        action_at REAL,
                        review_signature TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY (app, download_id)
                    );
                    INSERT INTO alerts (app, download_id, created, due, state, action_at)
                    VALUES ('sonarr', 'case-a', 1, 2, 'inspect', NULL),
                           ('sonarr', 'case-b', 1, 2, 'verify-blocklist', 3);
                """)
            repair.initialize()
            with closing(repair.database()) as db:
                rows = db.execute("SELECT state, action_at, retired_at FROM alerts ORDER BY download_id").fetchall()
            self.assertEqual(("inspect", None), (rows[0]["state"], rows[0]["action_at"]))
            self.assertIsNotNone(rows[0]["retired_at"])
            self.assertEqual(("verify-blocklist", 3, None), tuple(rows[1]))

    def test_discovery_cursor_survives_independent_ticks(self):
        with patch.object(repair, "discover_blocked", side_effect=[3, 1, 1]) as discover:
            repair.discover(self.arr, OCCURRENCE)
            repair.discover(self.arr, OCCURRENCE)
            repair.discover(self.arr, "next-occurrence")
        self.assertEqual([1, 3, 1], [item.args[-1] for item in discover.call_args_list])

    def test_app_lock_does_not_wait_for_another_job(self):
        with repair.app_lock("sonarr") as first:
            self.assertTrue(first)
            with repair.app_lock("sonarr") as second:
                self.assertFalse(second)
            with repair.app_lock("radarr") as other_app:
                self.assertTrue(other_app)

    def test_review_closes_when_download_leaves_queue(self):
        repair.update(self.job(), "review")
        self.arr.call.return_value = []
        repair.reconcile_reviews(self.arr)
        self.assertEqual("done", self.job()["state"])

    def test_new_blocker_reenters_inspection_before_operator_alert(self):
        repair.update(self.job(), "review", review_signature=repair.queue_signature([self.row]))
        self.row["statusMessages"][1]["messages"] = ["Not enough free space"]
        self.arr.call.return_value = [self.row]
        repair.reconcile_reviews(self.arr)
        self.assertEqual("inspect", self.job()["state"])

    def test_review_keeps_prior_repair_attempt_when_error_changes(self):
        repair.update(
            self.job(), "review", action_at=repair.time(),
            review_signature=repair.queue_signature([self.row]),
        )
        self.row["statusMessages"][1]["messages"] = ["Not enough free space"]
        self.arr.call.return_value = [self.row]
        repair.reconcile_reviews(self.arr)
        self.assertEqual("review", self.job()["state"])
        self.assertIn("repair was already requested", self.job()["note"])
        self.assertIn("free space", self.job()["note"])

    def test_repeated_alert_does_not_enqueue_twice(self):
        self.assertTrue(repair.admit("sonarr", DOWNLOAD.lower(), EVENT))
        with closing(repair.database()) as db:
            self.assertEqual(1, db.execute("SELECT count(*) FROM alerts").fetchone()[0])

    def test_one_apps_pending_jobs_do_not_prevent_other_app_admission(self):
        with patch.object(repair, "MAX_ACTIVE", 1):
            self.assertFalse(repair.admit("sonarr", "second-download", NEXT_EVENT))
            self.assertTrue(repair.admit("radarr", "second-download", NEXT_EVENT))

    def test_new_alert_for_completed_download_is_inspected_again(self):
        repair.update(self.job(), "done")
        repair.admit("sonarr", DOWNLOAD, EVENT)
        self.assertEqual("done", self.job()["state"])
        repair.admit("sonarr", DOWNLOAD, NEXT_EVENT)
        self.assertEqual("inspect", self.job()["state"])

    def test_blocklist_when_sample_and_search_checks_pass(self):
        repair.inspect(self.arr, self.job())
        self.arr.blocklist.assert_called_once_with(self.row)
        self.assertEqual("verify-blocklist", self.job()["state"])

    def test_do_not_blocklist_samples_with_another_rejection(self):
        self.row["statusMessages"][1]["messages"].append("Episode has a TBA title and recently aired")
        repair.inspect(self.arr, self.job())
        self.arr.blocklist.assert_not_called()
        self.arr.retry_import.assert_not_called()
        self.assertEqual("review", self.job()["state"])

    def test_silence_during_inspection_prevents_blocklist(self):
        self.arr.queue_alert_active.return_value = False
        repair.inspect(self.arr, self.job())
        self.assertEqual("inspect", self.job()["state"])
        self.arr.blocklist.assert_not_called()

    def test_silence_during_inspection_prevents_retry(self):
        self.row["statusMessages"] = [
            {"title": "Example release", "messages": [f"No files found are eligible for import in {FOLDER}"]}
        ]
        self.arr.import_candidates.return_value = [self.approved_video()]
        self.arr.queue_alert_active.return_value = False
        repair.inspect(self.arr, self.job())
        self.assertEqual("inspect", self.job()["state"])
        self.arr.retry_import.assert_not_called()

    def test_do_not_blocklist_if_queue_changes_during_checks(self):
        self.arr.queue.side_effect = [[self.row], []]
        repair.inspect(self.arr, self.job())
        self.arr.blocklist.assert_not_called()

    def test_retry_when_video_appears_at_previously_inaccessible_path(self):
        self.row["statusMessages"] = [
            {"title": "Example release", "messages": [f"No files found are eligible for import in {FOLDER}/"]}
        ]
        self.arr.videos.return_value = set()
        repair.inspect(self.arr, self.job())
        self.arr.retry_import.assert_not_called()
        self.assertEqual(FOLDER, self.job()["path"])

        self.arr.videos.return_value = {VIDEO}
        self.arr.import_candidates.return_value = [self.approved_video()]
        repair.inspect(self.arr, self.job())
        self.arr.retry_import.assert_called_once()
        self.assertEqual("verify-retry", self.job()["state"])

    def test_already_restored_path_requires_an_importable_video(self):
        self.row["statusMessages"] = [
            {"title": "Example release", "messages": [f"No files found are eligible for import in {FOLDER}"]}
        ]
        self.arr.import_candidates.return_value = [{"path": VIDEO, "rejections": [{"reason": "Title mismatch"}]}]
        repair.inspect(self.arr, self.job())
        self.arr.retry_import.assert_not_called()
        self.assertEqual("review", self.job()["state"])

    def approved_video(self):
        return {"path": VIDEO, "rejections": [], "series": {"id": 7}, "episodes": [{"id": 8}]}

    def test_sample_with_archive_waits_and_closes_after_native_import(self):
        self.arr.inventory.return_value = ({SAMPLE, ARCHIVE}, True)
        self.arr.videos.return_value = {SAMPLE}
        self.arr.import_candidates.return_value = [{"path": SAMPLE, "rejections": [{"reason": "Sample"}]}]
        repair.inspect(self.arr, self.job())
        self.assertEqual("inspect", self.job()["state"])
        self.arr.blocklist.assert_not_called()
        self.arr.retry_import.assert_not_called()

        self.arr.queue.return_value = []
        self.arr.history.return_value = [{
            "eventType": "downloadFolderImported",
            "date": repair.datetime.fromtimestamp(repair.time()).astimezone().isoformat(),
        }]
        repair.inspect(self.arr, self.job())
        self.assertEqual("done", self.job()["state"])

    def test_archive_retries_when_exact_extracted_episode_is_ready(self):
        self.arr.inventory.return_value = ({SAMPLE, ARCHIVE, VIDEO}, True)
        self.arr.videos.return_value = {SAMPLE, VIDEO}
        self.arr.import_candidates.return_value = [self.approved_video()]
        repair.inspect(self.arr, self.job())
        self.arr.blocklist.assert_not_called()
        self.arr.retry_import.assert_called_once()

    def test_archive_with_extracted_video_reports_disk_space_failure(self):
        self.arr.inventory.return_value = ({ARCHIVE, VIDEO}, True)
        self.arr.import_candidates.return_value = [{
            **self.approved_video(), "rejections": [{"reason": "Not enough free space"}]
        }]
        repair.inspect(self.arr, self.job())
        self.assertEqual("review", self.job()["state"])
        self.assertIn("free space", self.job()["note"])
        self.arr.retry_import.assert_not_called()

    def test_newly_visible_video_waits_for_temporary_title_rejection(self):
        self.row["statusMessages"] = [
            {"title": "Example release", "messages": [f"No files found are eligible for import in {FOLDER}"]}
        ]
        self.arr.import_candidates.return_value = [{
            **self.approved_video(), "rejections": [{"reason": "Episode has a TBA title and recently aired"}]
        }]
        self.arr.metadata_deadline.return_value = repair.time() + 600
        repair.inspect(self.arr, self.job())
        self.assertEqual("inspect", self.job()["state"])

        self.arr.import_candidates.return_value = [self.approved_video()]
        repair.inspect(self.arr, self.job())
        self.arr.retry_import.assert_called_once()

    def test_archive_does_not_retry_extracted_video_for_wrong_episode(self):
        self.arr.inventory.return_value = ({ARCHIVE, VIDEO}, True)
        self.arr.import_candidates.return_value = [{**self.approved_video(), "episodes": [{"id": 9}]}]
        repair.inspect(self.arr, self.job())
        self.arr.blocklist.assert_not_called()
        self.arr.retry_import.assert_not_called()
        self.assertEqual("inspect", self.job()["state"])

    def test_metadata_only_waits_for_sonarr_title_deadline(self):
        self.row["statusMessages"] = [
            {"title": "Example", "messages": ["Episode has a TBA title and recently aired"]}
        ]
        self.arr.metadata_deadline.return_value = repair.time() + 600
        repair.inspect(self.arr, self.job())
        self.assertEqual("inspect", self.job()["state"])
        self.assertGreater(self.job()["due"], repair.time() + 290)
        self.arr.retry_import.assert_not_called()

    def test_sample_without_search_reports_which_check_failed(self):
        self.arr.search_blocker.return_value = "The app has no matching grab in its history."
        repair.inspect(self.arr, self.job())
        self.assertIn("no matching grab", self.job()["note"])
        self.arr.blocklist.assert_not_called()

    def test_malformed_path_goes_to_review(self):
        self.row["outputPath"] = "/data/downloads/../library/Release"
        repair.inspect(self.arr, self.job())
        self.arr.path_type.assert_not_called()
        self.assertEqual("review", self.job()["state"])

    def test_verification_review_keeps_attempt_and_current_rejection(self):
        repair.update(self.job(), "verify-blocklist", action_at=repair.time() - repair.VERIFY_WAIT - 1)
        repair.verify(self.arr, self.job())
        self.assertEqual("review", self.job()["state"])
        self.assertIn("blocklisted", self.job()["note"])
        self.assertIn("sample-only check", self.job()["note"])

    def test_failed_write_request_stays_in_verification_on_the_next_tick(self):
        repair.admit("sonarr", DOWNLOAD, EVENT, OCCURRENCE)
        self.arr.blocklist.side_effect = OSError("transport interrupted")
        with patch.object(repair, "_alert_state", return_value={"status": "active"}), \
                patch.object(repair, "discover"), self.assertLogs(level="WARNING"):
            self.assertFalse(repair.run_once(self.arr, ALERT))
        self.assertEqual("verify-blocklist", self.job()["state"])
        self.assertIsNotNone(self.job()["action_at"])

        started = self.job()["action_at"]
        self.arr.queue.return_value = []
        self.arr.history.return_value = [{
            "eventType": "downloadFailed",
            "date": repair.datetime.fromtimestamp(started).astimezone().isoformat(),
        }]
        with patch.object(repair, "_alert_state", return_value={"status": "not listed"}), \
                patch.object(repair, "time", return_value=started + repair.RECHECK + 2), \
                patch("builtins.print") as output:
            self.assertTrue(repair.run_once(self.arr, ALERT))
            output.assert_not_called()
        self.assertEqual("done", self.job()["state"])
        self.arr.history.assert_called_once_with(DOWNLOAD)
        self.arr.blocklist.assert_called_once()

    def test_old_history_cannot_confirm_a_retry(self):
        repair.update(self.job(), "verify-retry", action_at=repair.time())
        self.arr.queue.return_value = []
        self.arr.history.return_value = [{"eventType": "downloadFolderImported", "date": "2020-01-01T00:00:00Z"}]
        repair.verify(self.arr, self.job())
        self.assertEqual("verify-retry", self.job()["state"])


class NativeEntryTests(unittest.TestCase):
    def test_credential_lookup_failure_does_not_start_repair_work(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch = root / "alertmanager-inbox" / ("a" * 32)
            batch.mkdir(parents=True)
            (batch / "alerts.json").write_text(json.dumps([ALERT]))
            with patch.object(repair, "HERMES_HOME", root), \
                    patch.object(repair, "STATE", root / "arr-repair" / "alerts.sqlite3"), \
                    patch.object(repair, "owned_repair_job", return_value={"id": "safe-job"}), \
                    patch.object(repair, "_alert_state", return_value={"status": "active"}), \
                    patch.object(repair, "get_arr_key", side_effect=repair.EvidenceUnavailable("unavailable")) as key, \
                    patch.object(repair, "request") as request, patch.object(repair, "pause_repair") as pause, \
                    self.assertLogs(level="WARNING"):
                repair.main(batch)
            key.assert_called_once_with("sonarr")
            request.assert_not_called()
            pause.assert_not_called()

    def test_pending_clearance_notice_retries_without_arr_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch = root / "alertmanager-inbox" / ("a" * 32)
            batch.mkdir(parents=True)
            (batch / "alerts.json").write_text(json.dumps([ALERT]))
            order = Mock()
            order.send.return_value = False
            order.key.side_effect = repair.EvidenceUnavailable("unavailable")
            with patch.object(repair, "HERMES_HOME", root), \
                    patch.object(repair, "STATE", root / "arr-repair" / "alerts.sqlite3"), \
                    patch.object(repair, "owned_repair_job", return_value={"id": "safe-job"}), \
                    patch.object(repair, "_alert_state", return_value={"status": "active"}), \
                    patch.object(repair, "get_arr_key", order.key), \
                    patch.object(repair, "send_clearance_notice", order.send), \
                    patch.object(repair, "pause_repair") as pause, self.assertLogs(level="WARNING"):
                repair.initialize()
                with closing(repair.database()) as db, db:
                    db.execute(
                        "INSERT INTO clearance_notices (app, occurrence, cases_json) VALUES (?, ?, ?)",
                        ("sonarr", OCCURRENCE, json.dumps([[DOWNLOAD, 1]])),
                    )
                repair.main(batch)
            notice, job = order.send.call_args.args
            self.assertEqual(OCCURRENCE, notice["occurrence"])
            self.assertEqual("safe-job", job)
            self.assertEqual([call.send(notice, job), call.key("sonarr")], order.mock_calls)
            pause.assert_not_called()

    def test_native_entry_reads_only_its_apps_key_after_validating_ownership(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch = root / "alertmanager-inbox" / ("a" * 32)
            batch.mkdir(parents=True)
            (batch / "alerts.json").write_text(json.dumps([ALERT]))
            order = Mock()
            order.owned.return_value = {"id": "safe-job"}
            order.key.return_value = "fixture-key"

            def run_repair(arr, alert, job_id):
                arr.call("queue")
                arr.call("history")
                return True

            with patch.object(repair, "HERMES_HOME", root), \
                    patch.object(repair, "STATE", root / "arr-repair" / "alerts.sqlite3"), \
                    patch.object(repair, "owned_repair_job", order.owned), patch.object(repair, "get_arr_key", order.key), \
                    patch.object(repair, "run_once", side_effect=run_repair) as run, \
                    patch.object(repair, "request", return_value=[]) as request, \
                    patch.object(repair, "pause_repair") as pause:
                repair.main(batch)
            self.assertEqual([call.owned(ALERT, batch), call.key("sonarr")], order.mock_calls)
            arr, payload, job = run.call_args.args
            self.assertEqual("fixture-key", arr.key)
            self.assertEqual(ALERT, payload)
            self.assertEqual("safe-job", job)
            self.assertEqual([{"X-Api-Key": "fixture-key"}] * 2, [item.args[3] for item in request.call_args_list])
            pause.assert_called_once_with(ALERT, batch, "safe-job")

    def test_wrong_job_cannot_read_credentials_for_a_valid_saved_alert(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch = root / "alertmanager-inbox" / ("a" * 32)
            batch.mkdir(parents=True)
            (batch / "alerts.json").write_text(json.dumps([ALERT]))

            entry = self.repair_job_record(batch)
            cron = ModuleType("cron")
            cron_jobs = ModuleType("cron.jobs")
            with patch.object(repair, "HERMES_HOME", root), patch.object(repair, "get_arr_key") as key, \
                    patch.object(repair, "initialize") as initialize, \
                    patch.dict(sys.modules, {"cron": cron, "cron.jobs": cron_jobs}), \
                    patch.object(sys, "path", list(sys.path)), patch.dict(repair.os.environ):
                for change in ({"no_agent": False}, {"workdir": str(batch.parent / ("b" * 32))}):
                    with self.subTest(change=change):
                        cron_jobs.list_jobs = Mock(return_value=[{**entry, **change}])
                        repair.main(batch)
                        cron_jobs.list_jobs.assert_called_once()
                key.assert_not_called()
                initialize.assert_not_called()

    @staticmethod
    def repair_job_record(batch):
        from arr_alert_evidence import HERMES_PYTHON, ARR_REPAIR_INTERVAL, ARR_REPAIR_SCRIPT, arr_job_name

        return {
            "id": "safe-job",
            "name": arr_job_name(ALERT),
            "script": ARR_REPAIR_SCRIPT,
            "interpreter": HERMES_PYTHON,
            "workdir": str(batch),
            "no_agent": True,
            "deliver": "signal",
            "failure_deliver": "local",
            "wrap_response": False,
            "schedule": {"kind": "interval", "minutes": ARR_REPAIR_INTERVAL},
            "repeat": {"times": None},
            "enabled_toolsets": [],
            "enabled": True,
        }
    def test_ownership_requires_the_exact_script_only_job(self):
        batch = Path("/opt/data/alertmanager-inbox") / ("a" * 32)
        entry = self.repair_job_record(batch)
        cron = ModuleType("cron")
        cron_jobs = ModuleType("cron.jobs")
        cron_jobs.list_jobs = Mock(return_value=[entry])
        with patch.dict(sys.modules, {"cron": cron, "cron.jobs": cron_jobs}), \
                patch.object(sys, "path", list(sys.path)), patch.dict(repair.os.environ):
            self.assertEqual(entry, repair.owned_repair_job(ALERT, batch))
            for change in ({"no_agent": False}, {"interpreter": "/usr/bin/python3"}, {"enabled_toolsets": ["terminal"]},
                           {"repeat": {"times": 5}}, {"workdir": str(batch.parent)}, {"enabled": False},
                           {"deliver": "local"}, {"failure_deliver": "signal"}, {"wrap_response": True}):
                with self.subTest(change=change):
                    cron_jobs.list_jobs.return_value = [{**entry, **change}]
                    self.assertIsNone(repair.owned_repair_job(ALERT, batch))
            cron_jobs.list_jobs.return_value = [entry, {**entry, "id": "duplicate"}]
            self.assertIsNone(repair.owned_repair_job(ALERT, batch))


class SampleEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.arr = repair.Arr("radarr", key="fixture")
        self.samples = [{"path": VIDEO, "rejections": [{"reason": "Sample"}]}]
        self.disk = [{"path": VIDEO}]
        self.listing = {"files": [{"path": VIDEO}, {"path": f"{FOLDER}/release.nfo"}], "directories": []}
        self.arr.call = Mock(side_effect=lambda route, *_args: {
            "manualimport": self.samples, "filesystem/mediafiles": self.disk, "filesystem": self.listing,
        }[route])

    def test_sample_only_requires_complete_video_inventory(self):
        path = repair.PurePosixPath(FOLDER)
        files, complete = self.arr.inventory(path, "folder")
        self.assertIsNone(repair.sample_blocker(files, complete, self.arr.videos(path, "folder"), self.samples))
        self.disk.append({"path": f"{FOLDER}/movie.mkv"})
        self.assertIn("2 on disk", repair.sample_blocker(files, complete, self.arr.videos(path, "folder"), self.samples))

    def test_only_episodes_missing_titles_contribute_to_deadline(self):
        self.arr.call = Mock(side_effect=lambda route: {
            "episode/1": {"title": "TBA", "airDateUtc": "2026-12-07T08:00:00Z"},
            "episode/2": {"title": "A published title"},
        }[route])
        self.assertEqual(
            repair.datetime.fromisoformat("2026-12-09T08:00:00Z").timestamp(),
            self.arr.metadata_deadline([{"episodeId": 1}, {"episodeId": 2}]),
        )

    def test_replacement_search_requires_grab_and_a_matching_indexer(self):
        history = [{"eventType": "grabbed", "movieId": 1}]
        indexers = [{"name": "Test provider", "enableAutomaticSearch": True, "tags": [4]}]
        alerts = []
        tags = [4]
        self.arr.call = Mock(side_effect=lambda route, *_args: {
            "config/downloadclient": {
                "autoRedownloadFailed": True, "autoRedownloadFailedFromInteractiveSearch": True,
            },
            "history": {"records": history},
            "indexer": indexers,
            "health": alerts,
            "movie/1": {"tags": tags},
        }[route])
        row = {"downloadId": DOWNLOAD, "movieId": 1}
        self.assertIsNone(self.arr.search_blocker(row))
        alerts.append({"source": "IndexerLongTermStatusCheck", "message": "Indexers unavailable: Test provider"})
        self.assertIn("outage warning", self.arr.search_blocker(row))
        alerts[:] = [{"source": "IndexerStatusCheck", "type": "error", "message": "Indexeurs indisponibles"}]
        self.assertIn("all indexers", self.arr.search_blocker(row))
        alerts.clear()
        tags.clear()
        self.assertIn("no eligible", self.arr.search_blocker(row))
        indexers[:] = [{"name": "Test provider", "enableAutomaticSearch": False, "tags": []}]
        self.assertIn("no eligible", self.arr.search_blocker(row))
        indexers[0]["enableAutomaticSearch"] = True
        history.clear()
        self.assertIn("no matching grab", self.arr.search_blocker(row))


if __name__ == "__main__":
    unittest.main()
