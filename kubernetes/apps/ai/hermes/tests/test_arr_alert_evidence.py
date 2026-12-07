import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from time import time
from unittest.mock import patch


RESOURCES = Path(__file__).resolve().parents[1] / "app" / "resources"
sys.path.insert(0, str(RESOURCES))
import alertmanager_investigation as investigation
import arr_alert_evidence as evidence
from alertmanager_evidence import normalize_notifications


spec = importlib.util.spec_from_file_location("arr_test_alertmanager_receiver", RESOURCES / "alertmanager-receiver.py")
receiver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receiver)
START = "2026-12-06T20:16:23.123456789Z"
ACTIVE = {"status": "active"}


def alert_labels(app="sonarr"):
    return {
        "alertname": f"{app.capitalize()}QueueNotEmpty",
        "namespace": "media",
        "app": app,
    }


class ArrReviewFixture:
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(self.directory) / "alerts.sqlite3"
        self.enterContext(patch.object(evidence, "DATABASE", self.database))
        self.write(
            "CREATE TABLE alerts (app TEXT, download_id TEXT, state TEXT, title TEXT, note TEXT, created REAL, due REAL)", ()
        )

    def write(self, sql, values):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(sql, values)

    def add(self, app, download_id, *, state="review", title="Example.S01E01",
            note="Check the unpacker.", created=0, due=None):
        self.write("INSERT INTO alerts VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (app, download_id, state, title, note, created, time() if due is None else due))

    def collect(self, labels=None, starts_at=START, state=ACTIVE):
        return evidence.collect_arr_review(labels or alert_labels(), starts_at, state)



class ArrReviewEvidenceTest(ArrReviewFixture, unittest.TestCase):
    def test_selects_only_the_apps_reviews_without_exposing_raw_values(self):
        self.add("sonarr", "FIXTURE-ID", title="Example.S01E01\nSecond line", note=(
            "One sample, one archive. Check /downloads/private/file with token: internal-value and "
            "owner@example.test for Fixture-Id."
        ))
        self.add("radarr", "fixture-id", title="Unrelated movie")
        self.add("sonarr", "unrelated", state="inspect", title="Pending episode")
        result = self.collect()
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
        result = self.collect(alert_labels("radarr"))
        self.assertEqual(result["status"], "no recorded review")
        self.assertNotIn("cases", result)
        self.assertIn("import remains unknown", result["finding"])

    def test_missing_database_is_unknown_and_remains_absent(self):
        non_existent = Path(self.directory) / "missing.sqlite3"
        with patch.object(evidence, "DATABASE", non_existent):
            result = self.collect()
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(non_existent.exists())

    def test_invalid_identity_skips_database_and_link(self):
        with patch.object(evidence.sqlite3, "connect") as connect:
            for label in (
                {**alert_labels(), "alertname": "OtherAlert"},
                {**alert_labels(), "app": "radarr"},
                {**alert_labels(), "namespace": "elsewhere"},
            ):
                result = self.collect(label)
                self.assertEqual(result["status"], "unknown")
                self.assertNotIn("queue", result)
            connect.assert_not_called()

    def test_shows_a_few_oldest_reviews_with_the_full_count(self):
        for number in range(5):
            self.add("sonarr", f"fixture-{number}", title=f"Episode {number}", created=4-number)
        result = self.collect()
        self.assertEqual(result["reviewCount"], 5)
        self.assertEqual([case["title"] for case in result["cases"]], ["Episode 4", "Episode 3", "Episode 2"])
        with patch.object(evidence, "MAX_REVIEWS", 4):
            self.assertEqual(self.collect()["status"], "unknown")

    def test_normalized_queue_alert_uses_the_reviews_instead_of_general_log_collection(self):
        self.add("sonarr", "fixture-id")
        labels = {**alert_labels(), "severity": "critical"}
        normalized, = normalize_notifications({"alerts": [{
            "labels": labels,
            "status": "firing",
            "fingerprint": "abcdef9876543210",
            "startsAt": START,
        }]})
        self.assertEqual(normalized["labels"], labels)
        with patch.object(investigation, "_alert_state", return_value={"status": "active"}):
            with patch.object(investigation, "collect_logs") as logs:
                result = investigation.collect_investigation(normalized)
        logs.assert_not_called()
        self.assertEqual(result["arrReview"]["cases"][0]["finding"], "Check the unpacker.")
        self.assertEqual(result["alertmanager"]["status"], "active")


    def test_old_retirement_receipt_does_not_hide_a_current_review(self):
        self.add("sonarr", "retired", title="Retired release")
        self.add("sonarr", "fresh", title="Current release")
        self.write("ALTER TABLE alerts ADD COLUMN retired_at REAL", ())
        self.write("UPDATE alerts SET retired_at = ? WHERE download_id = 'retired'", (time(),))
        result = self.collect()
        self.assertEqual(result["reviewCount"], 1)
        self.assertEqual(result["cases"][0]["title"], "Current release")

    def test_freshness_and_alert_state_gate_the_current_reviews(self):
        self.add("sonarr", "stale", due=time() - evidence.REVIEW_FRESHNESS_SECONDS - 1)
        self.assertEqual(self.collect()["status"], "unknown")
        self.add("sonarr", "fresh")
        self.assertEqual(self.collect()["reviewCount"], 1)
        self.assertEqual(self.collect(state={"status": "not listed"})["status"], "unknown")
        self.assertEqual(self.collect(state={"status": "suppressed"})["status"], "unknown")
        self.assertEqual(self.collect(starts_at="2099-01-01T00:00:00Z")["status"], "unknown")

    def test_current_state_accepts_unique_alertmanager_millisecond_representation(self):
        alert = {
            "labels": alert_labels(), "fingerprint": "abcdef9876543210", "startsAt": START,
        }
        row = {**alert, "startsAt": "2026-12-06T20:16:23.123Z", "status": {"state": "active"}}
        with patch.object(investigation, "_get_json", return_value=[row]):
            self.assertEqual(investigation._alert_state(alert)["status"], "active")
        with patch.object(investigation, "_get_json", return_value=[row, row]):
            self.assertEqual(investigation._alert_state(alert)["status"], "unknown")


class ArrDeliveryRevisionTest(ArrReviewFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.alert = {
            "labels": {**alert_labels(), "severity": "critical"},
            "fingerprint": "abcdef9876543210",
            "startsAt": START,
        }
        self.inbox = Path(self.directory) / "inbox"
        self.receipts = self.enterContext(closing(receiver.open_inbox(self.inbox)))

    def record(self):
        return receiver.record_notifications(self.receipts, [self.alert], "model")

    def test_initial_receipt_can_show_a_review_found_after_admission(self):
        initial, = self.record()
        self.add("sonarr", "fixture-id")
        preferred = evidence.preferred_reviews(self.inbox, initial, self.alert)
        result = evidence.collect_arr_review(self.alert["labels"], START, ACTIVE, preferred)
        self.assertEqual(result["reviewCount"], 1)
        self.assertEqual(self.record(), [initial])
        self.assertEqual(self.receipts.execute("SELECT count(*) FROM batches").fetchone()[0], 1)
        saved, = evidence.preferred_reviews(self.inbox, initial, self.alert)
        self.assertEqual(evidence.review_revisions(self.alert), (saved,))

        self.write("UPDATE alerts SET note = ?", ("A different blocker.",))
        result = evidence.collect_arr_review(self.alert["labels"], START, ACTIVE, preferred)
        self.assertNotIn("cases", result)
        later, = self.record()
        self.assertNotEqual(later, initial)

    def test_initial_binding_does_not_take_revisions_already_assigned_to_a_followup(self):
        initial, = self.record()
        preferred = evidence.preferred_reviews(self.inbox, initial, self.alert)
        self.add("sonarr", "first", title="Assigned to follow-up")
        followup, = self.record()
        self.assertNotEqual(followup, initial)
        self.add("sonarr", "second", title="Reported by initial brief")

        initial_report = evidence.collect_arr_review(self.alert["labels"], START, ACTIVE, preferred)
        followup_report = evidence.collect_arr_review(
            self.alert["labels"], START, ACTIVE,
            evidence.preferred_reviews(self.inbox, followup, self.alert),
        )
        self.assertEqual([case["title"] for case in initial_report["cases"]], ["Reported by initial brief"])
        self.assertEqual([case["title"] for case in followup_report["cases"]], ["Assigned to follow-up"])
        self.assertCountEqual(self.record(), [initial, followup])
        self.assertEqual(self.receipts.execute("SELECT count(*) FROM batches").fetchone()[0], 2)

    def test_inactive_alert_does_not_bind_an_initial_snapshot(self):
        initial, = self.record()
        self.add("sonarr", "fixture-id")
        preferred = evidence.preferred_reviews(self.inbox, initial, self.alert)
        with patch.object(evidence, "_bind_empty_receipt") as bind:
            result = evidence.collect_arr_review(self.alert["labels"], START, {"status": "suppressed"}, preferred)
        bind.assert_not_called()
        self.assertEqual(result["status"], "unknown")
        later, = self.record()
        self.assertNotEqual(later, initial)

    def test_failed_initial_binding_leaves_the_case_available_for_the_next_webhook(self):
        initial, = self.record()
        self.add("sonarr", "fixture-id")
        preferred = evidence.preferred_reviews(self.inbox, initial, self.alert)
        with patch.object(evidence, "_bind_empty_receipt", side_effect=sqlite3.OperationalError):
            result = evidence.collect_arr_review(self.alert["labels"], START, ACTIVE, preferred)
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("cases", result)
        later, = self.record()
        self.assertNotEqual(later, initial)

    def test_late_and_changed_cases_create_exactly_one_followup(self):
        initial, = self.record()
        self.assertEqual(self.record(), [initial])
        self.add("sonarr", "fixture-id")
        review, = self.record()
        self.assertNotEqual(review, initial)
        self.assertEqual(self.record(), [review])

        self.add("sonarr", "fixture-two", title="New release")
        known, followup = self.record()
        self.assertEqual(known, review)
        self.assertNotEqual(followup, review)
        stored = self.receipts.execute("SELECT alerts_json FROM batches WHERE id = ?", (followup,)).fetchone()[0]
        self.assertEqual(json.loads(stored), [self.alert])

        preferred = evidence.preferred_reviews(self.inbox, followup, self.alert)
        report = evidence.collect_arr_review(self.alert["labels"], START, ACTIVE, preferred)
        self.assertEqual([case["title"] for case in report["cases"]], ["New release"])

        self.write("DELETE FROM alerts WHERE download_id = ?", ("fixture-two",))
        self.assertEqual(self.record(), [review])
        self.write("UPDATE alerts SET note = ?", ("A new blocker.",))
        changed, = self.record()
        self.assertNotEqual(changed, review)
        self.assertEqual(self.record(), [changed])
        self.assertEqual(self.receipts.execute("SELECT count(*) FROM batches").fetchone()[0], 4)

    def test_cutover_allows_a_new_arr_aware_receipt_but_database_outage_does_not_replay(self):
        with patch.object(receiver, "queue_alert_app", return_value=None):
            old, = self.record()
        self.add("sonarr", "fixture-id")
        arr, = self.record()
        self.assertNotEqual(arr, old)
        self.assertEqual(self.record(), [arr])
        with patch.object(evidence, "DATABASE", Path(self.directory) / "missing.sqlite3"):
            self.assertEqual(self.record(), [arr])
        self.assertEqual(self.receipts.execute("SELECT count(*) FROM batches").fetchone()[0], 2)
