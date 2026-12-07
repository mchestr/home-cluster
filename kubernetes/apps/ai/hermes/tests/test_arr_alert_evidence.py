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


def alert_labels(app="sonarr", download_id="fixture-id"):
    case = hashlib.sha256(f"{app}:{download_id.casefold()}".encode()).hexdigest()[:16]
    return {
        "alertname": "ArrImportNeedsReview",
        "namespace": "media",
        "app": app,
        "name": case,
    }


class ArrReviewEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(self.directory) / "alerts.sqlite3"
        self.enterContext(patch.object(evidence, "DATABASE", self.database))
        self.write(
            "CREATE TABLE alerts (app TEXT, download_id TEXT, state TEXT, title TEXT, note TEXT)", ()
        )

    def write(self, sql, values):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(sql, values)

    def add(self, app, download_id, *, state="review", title="Example.S01E01", note="Check the unpacker."):
        self.write("INSERT INTO alerts VALUES (?, ?, ?, ?, ?)", (app, download_id, state, title, note))

    def test_matches_the_exact_case_insensitively_without_exposing_raw_values(self):
        self.add("sonarr", "FIXTURE-ID", title="Example.S01E01\nSecond line", note=(
            "One sample, one archive. Check /downloads/private/file with token: internal-value and "
            "owner@example.test for Fixture-Id."
        ))
        self.add("radarr", "fixture-id", title="Unrelated movie")
        self.add("sonarr", "unrelated", title="Unrelated episode")
        result = evidence.collect_arr_review(alert_labels())
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["title"], "Example.S01E01 Second line")
        self.assertEqual(result["queue"], "https://sonarr.chestr.dev/activity/queue")
        self.assertIn("One sample, one archive.", result["finding"])
        for value in ("internal-value", "owner", "private", "fixture-id", "Unrelated"):
            with self.subTest(value=value):
                self.assertNotIn(value.lower(), str(result).lower())

    def test_completed_review_is_cleared_without_claiming_import_succeeded(self):
        self.add("radarr", "fixture-id", state="done")
        result = evidence.collect_arr_review(alert_labels("radarr"))
        self.assertEqual(result["status"], "cleared")
        self.assertNotIn("title", result)
        self.assertIn("import outcome", result["finding"])

    def test_missing_database_is_unknown_and_remains_absent(self):
        non_existent = Path(self.directory) / "missing.sqlite3"
        with patch.object(evidence, "DATABASE", non_existent):
            result = evidence.collect_arr_review(alert_labels())
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(non_existent.exists())

    def test_invalid_identity_skips_database_and_link(self):
        with patch.object(evidence.sqlite3, "connect") as connect:
            for label in (
                {**alert_labels(), "name": "x"},
                {**alert_labels(), "app": "example.net"},
                {**alert_labels(), "namespace": "elsewhere"},
            ):
                result = evidence.collect_arr_review(label)
                self.assertEqual(result["status"], "unknown")
                self.assertNotIn("queue", result)
        connect.assert_not_called()

    def test_incomplete_results_and_collisions_are_unknown(self):
        self.add("sonarr", "fixture-id")
        self.add("sonarr", "FIXTURE-ID")
        self.assertEqual(evidence.collect_arr_review(alert_labels())["status"], "unknown")
        with patch.object(evidence, "MAX_REVIEWS", 1):
            self.assertEqual(evidence.collect_arr_review(alert_labels())["status"], "unknown")

    def test_normalized_alert_uses_the_receipt_instead_of_general_log_collection(self):
        self.add("sonarr", "fixture-id")
        labels = {**alert_labels(), "severity": "warning"}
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
        self.assertEqual(result["arrReview"]["finding"], "Check the unpacker.")
        self.assertEqual(result["alertmanager"]["status"], "active")
