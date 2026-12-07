import importlib.util
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch


script = Path(__file__).resolve().parents[1] / "app/resources/arr-repair.py"
spec = importlib.util.spec_from_file_location("arr_repair", script)
repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)

DOWNLOAD = "FixtureDownload42"
EVENT = "2f220b85-bf93-461c-9d44-5b1c93c54d30"
NEXT_EVENT = "3d43813e-30a9-4d6d-a906-b8a97cc2aa59"
FOLDER = "/data/downloads/torrents/complete/sonarr/Release"
VIDEO = f"{FOLDER}/release.mkv"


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
        self.row = {
            "id": 45,
            "downloadId": DOWNLOAD,
            "title": "Example release",
            "outputPath": FOLDER,
            "status": "completed",
            "trackedDownloadStatus": "warning",
            "trackedDownloadState": "importBlocked",
            "statusMessages": [
                {"title": next(iter(sorted(repair.SUMMARY_TITLES))), "messages": []},
                {"title": "release.mkv", "messages": ["Sample"]},
            ],
        }
        self.arr.queue.return_value = [self.row]
        self.arr.path_type.return_value = "folder"
        self.arr.videos.return_value = {VIDEO}
        self.arr.import_candidates.return_value = [{"path": VIDEO, "rejections": []}]
        self.arr.sample_only.return_value = True
        self.arr.can_search.return_value = True

    def job(self):
        with closing(repair.database()) as db:
            return db.execute("SELECT * FROM alerts").fetchone()

    def test_repeated_alert_does_not_enqueue_twice(self):
        self.assertTrue(repair.admit("sonarr", DOWNLOAD.lower(), EVENT))
        with closing(repair.database()) as db:
            self.assertEqual(1, db.execute("SELECT count(*) FROM alerts").fetchone()[0])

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

    def test_malformed_path_goes_to_review(self):
        self.row["outputPath"] = "/data/downloads/../library/Release"
        repair.inspect(self.arr, self.job())
        self.arr.path_type.assert_not_called()
        self.assertEqual("review", self.job()["state"])

    def test_old_history_cannot_confirm_a_retry(self):
        repair.update(self.job(), "verify-retry", action_at=repair.time())
        self.arr.queue.return_value = []
        self.arr.history.return_value = [{"eventType": "downloadFolderImported", "date": "2020-01-01T00:00:00Z"}]
        repair.verify(self.arr, self.job())
        self.assertEqual("verify-retry", self.job()["state"])


class SampleEvidenceTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(repair.os.environ, {"RADARR_API_KEY": "fixture", "RADARR_HERMES_KEY": "relay"})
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
        self.assertTrue(self.arr.sample_only({"downloadId": DOWNLOAD}, repair.PurePosixPath(FOLDER), "folder"))
        self.disk.append({"path": f"{FOLDER}/movie.mkv"})
        self.assertFalse(self.arr.sample_only({"downloadId": DOWNLOAD}, repair.PurePosixPath(FOLDER), "folder"))

    def test_replacement_search_requires_grab_and_a_matching_indexer(self):
        history = [{"eventType": "grabbed", "movieId": 1}]
        indexers = [{"enableAutomaticSearch": True, "tags": [4]}]
        tags = [4]
        self.arr.call = Mock(side_effect=lambda route, *_args: {
            "config/downloadclient": {
                "autoRedownloadFailed": True, "autoRedownloadFailedFromInteractiveSearch": True,
            },
            "history": {"records": history},
            "indexer": indexers,
            "movie/1": {"tags": tags},
        }[route])
        row = {"downloadId": DOWNLOAD, "movieId": 1}
        self.assertTrue(self.arr.can_search(row))
        tags.clear()
        self.assertFalse(self.arr.can_search(row))
        indexers[:] = [{"enableAutomaticSearch": False, "tags": []}]
        self.assertFalse(self.arr.can_search(row))
        indexers[0]["enableAutomaticSearch"] = True
        history.clear()
        self.assertFalse(self.arr.can_search(row))

    def test_sample_and_archive_go_to_review(self):
        self.listing["files"].append({"path": f"{FOLDER}/movie.rar"})
        self.assertFalse(self.arr.sample_only({"downloadId": DOWNLOAD}, repair.PurePosixPath(FOLDER), "folder"))


if __name__ == "__main__":
    unittest.main()
