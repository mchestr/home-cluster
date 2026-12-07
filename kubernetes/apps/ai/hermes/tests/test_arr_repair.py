import importlib.util
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch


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

    def test_worker_uses_only_active_queue_alerts(self):
        sonarr = {"alertname": "SonarrQueueNotEmpty", "app": "sonarr", "namespace": "media"}
        radarr = {"alertname": "RadarrQueueNotEmpty", "app": "radarr", "namespace": "media"}
        active = {"state": "active"}
        payload = [
            {"labels": sonarr, "status": active},
            {"labels": radarr, "status": {**active, "silencedBy": ["silence"]}},
            {"labels": {**radarr, "namespace": "ai"}, "status": active},
            {"labels": {**radarr, "app": "sonarr"}, "status": active},
            {"labels": {**radarr, "alertname": "UnrelatedAlert"}, "status": active},
        ]
        with patch.object(repair, "request", return_value=payload):
            self.assertEqual({"sonarr"}, repair.active_queue_apps())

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

    def test_old_history_cannot_confirm_a_retry(self):
        repair.update(self.job(), "verify-retry", action_at=repair.time())
        self.arr.queue.return_value = []
        self.arr.history.return_value = [{"eventType": "downloadFolderImported", "date": "2020-01-01T00:00:00Z"}]
        repair.verify(self.arr, self.job())
        self.assertEqual("verify-retry", self.job()["state"])


class SampleEvidenceTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(repair.os.environ, {"RADARR_API_KEY": "fixture"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.arr = repair.Arr("radarr")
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
