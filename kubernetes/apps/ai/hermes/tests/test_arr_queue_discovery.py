from pathlib import Path, PurePosixPath
from unittest import TestCase
from unittest.mock import Mock
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "resources"))
from arr_queue_discovery import MAX_PAGES, PAGE_SIZE, discover_blocked, path_warning


PATH = PurePosixPath("/data/downloads/Example")
WARNING = f"No files found are eligible for import in {PATH}"


class PathDiscoveryTests(TestCase):
    def discover(self, arr, admit, start_page=1):
        return discover_blocked(
            arr,
            admit,
            lambda rows: all(row["status"] == "completed" and row["reasons"] for row in rows),
            start_page,
        )

    def test_scan_admits_one_job_for_a_season_pack(self):
        arr = Mock()
        arr.name = "sonarr"
        row = {
            "downloadId": "aBc",
            "added": "2026-12-07T02:00:00Z",
            "status": "completed",
            "outputPath": str(PATH),
            "reasons": [f"{WARNING}/"],
        }
        conflicting = [
            {**row, "downloadId": "older", "reasons": ["Sample"]},
            {**row, "downloadId": "healthy", "reasons": []},
            {**row, "downloadId": "bad/id"},
            {**row, "downloadId": "running", "status": "downloading"},
            {**row, "downloadId": "mixed"},
            {**row, "downloadId": "mixed", "reasons": ["Another error"]},
        ]
        arr.call.return_value = {
            "records": [row, {**row, "downloadId": "ABC"}, *conflicting],
            "totalRecords": 2 + len(conflicting),
        }
        admit = Mock(return_value=True)
        self.discover(arr, admit)
        first = admit.call_args_list[0]
        self.assertEqual(first.args[:2], ("sonarr", "aBc"))
        self.assertEqual([entry.args[1] for entry in admit.call_args_list], ["aBc", "older", "mixed"])
        self.assertEqual(arr.call.call_args.args[1]["status"], "completed")
        self.assertEqual(arr.call.call_args.args[1]["includeUnknownSeriesItems"], "true")

        admit.reset_mock()
        self.discover(arr, admit)
        self.assertEqual(admit.call_args_list[0], first)
        row["added"] = "2026-12-07T03:00:00Z"
        admit.reset_mock()
        self.discover(arr, admit)
        self.assertNotEqual(admit.call_args_list[0], first)

    def test_large_queue_uses_at_most_two_pages(self):
        arr = Mock()
        arr.name = "radarr"
        arr.call.return_value = {"records": [], "totalRecords": PAGE_SIZE * 100}
        admit = Mock()
        self.discover(arr, admit)
        self.assertEqual(arr.call.call_count, MAX_PAGES)
        self.assertEqual(arr.call.call_args.args[1]["includeUnknownMovieItems"], "true")
        admit.assert_not_called()

    def test_scans_older_pages_and_then_returns_to_page_one(self):
        arr = Mock()
        arr.name = "sonarr"
        arr.call.return_value = {"records": [], "totalRecords": PAGE_SIZE * (MAX_PAGES + 1)}
        admit = Mock()
        next_page = self.discover(arr, admit)
        self.assertEqual(next_page, MAX_PAGES + 1)
        arr.call.reset_mock()
        self.assertEqual(self.discover(arr, admit, next_page), 1)
        self.assertEqual(arr.call.call_args.args[1]["page"], MAX_PAGES + 1)

    def test_only_a_warning_for_the_same_path_matches(self):
        self.assertTrue(path_warning({WARNING}, PATH))
        self.assertFalse(path_warning({WARNING}, None))
        self.assertFalse(path_warning({WARNING}, PurePosixPath("/data/downloads/Different")))
        self.assertFalse(path_warning({WARNING, "Sample"}, PATH))
