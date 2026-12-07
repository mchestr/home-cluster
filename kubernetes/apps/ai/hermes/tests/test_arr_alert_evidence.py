import hashlib
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "resources"))
import alertmanager_investigation as investigation
import arr_alert_evidence as evidence
from alertmanager_evidence import normalize_notifications


def alert_labels(app="sonarr"):
    return {
        "alertname": f"{app.capitalize()}QueueNotEmpty",
        "namespace": "media",
        "app": app,
    }


class ArrReviewEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(self.directory) / "alerts.sqlite3"
        self.enterContext(patch.object(evidence, "DATABASE", self.database))
        self.write(
            "CREATE TABLE alerts (app TEXT, download_id TEXT, state TEXT, title TEXT, note TEXT, created REAL)", ()
        )

    def write(self, sql, values):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(sql, values)

    def add(self, app, download_id, *, state="review", title="Example.S01E01", note="Check the unpacker.", created=0):
        self.write("INSERT INTO alerts VALUES (?, ?, ?, ?, ?, ?)", (app, download_id, state, title, note, created))

    def test_selects_only_the_apps_reviews_without_exposing_raw_values(self):
        self.add("sonarr", "FIXTURE-ID", title="Example.S01E01\nSecond line", note=(
            "One sample, one archive. Check /downloads/private/file with token: internal-value and "
            "owner@example.test for Fixture-Id."
        ))
        self.add("radarr", "fixture-id", title="Unrelated movie")
        self.add("sonarr", "unrelated", state="inspect", title="Pending episode")
        result = evidence.collect_arr_review(alert_labels())
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["reviewCount"], 1)
        case, = result["cases"]
        short_hash = hashlib.sha256(b"sonarr:fixture-id").hexdigest()[:8]
        self.assertEqual(case["case"], "ARR-" + short_hash)
        self.assertEqual(case["title"], "Example.S01E01 Second line")
        self.assertEqual(result["queue"], "https://sonarr.chestr.dev/activity/queue")
        self.assertIn("One sample, one archive.", case["finding"])
        for value in ("internal-value", "owner", "private", "fixture-id", "Unrelated", "Pending episode"):
            with self.subTest(value=value):
                self.assertNotIn(value.lower(), str(result).lower())

    def test_no_recorded_review_does_not_establish_import_outcome(self):
        self.add("radarr", "fixture-id", state="done")
        result = evidence.collect_arr_review(alert_labels("radarr"))
        self.assertEqual(result["status"], "no recorded review")
        self.assertNotIn("cases", result)
        self.assertIn("import remains unknown", result["finding"])

    def test_missing_database_is_unknown_and_remains_absent(self):
        non_existent = Path(self.directory) / "missing.sqlite3"
        with patch.object(evidence, "DATABASE", non_existent):
            result = evidence.collect_arr_review(alert_labels())
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(non_existent.exists())

    def test_invalid_identity_skips_database_and_link(self):
        with patch.object(evidence.sqlite3, "connect") as connect:
            for label in (
                {**alert_labels(), "alertname": "OtherAlert"},
                {**alert_labels(), "app": "radarr"},
                {**alert_labels(), "namespace": "elsewhere"},
            ):
                result = evidence.collect_arr_review(label)
                self.assertEqual(result["status"], "unknown")
                self.assertNotIn("queue", result)
            connect.assert_not_called()

    def test_shows_a_few_oldest_reviews_with_the_full_count(self):
        for number in range(5):
            self.add("sonarr", f"fixture-{number}", title=f"Episode {number}", created=4-number)
        result = evidence.collect_arr_review(alert_labels())
        self.assertEqual(result["reviewCount"], 5)
        self.assertEqual([case["title"] for case in result["cases"]], ["Episode 4", "Episode 3", "Episode 2"])
        with patch.object(evidence, "MAX_REVIEWS", 4):
            self.assertEqual(evidence.collect_arr_review(alert_labels())["status"], "unknown")

    def test_normalized_queue_alert_uses_the_reviews_instead_of_general_log_collection(self):
        self.add("sonarr", "fixture-id")
        labels = {**alert_labels(), "severity": "critical"}
        normalized, = normalize_notifications({"alerts": [{
            "labels": labels,
            "status": "firing",
            "fingerprint": "abcdef9876543210",
            "startsAt": "2026-12-06T20:16:23Z",
        }]})
        self.assertEqual(normalized["labels"], labels)
        with patch.object(investigation, "_alert_state", return_value={"status": "active"}):
            with patch.object(investigation, "collect_logs") as logs:
                result = investigation.collect_investigation(normalized)
        logs.assert_not_called()
        self.assertEqual(result["arrReview"]["cases"][0]["finding"], "Check the unpacker.")
        self.assertEqual(result["alertmanager"]["status"], "active")
