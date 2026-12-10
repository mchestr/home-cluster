import base64
import asyncio
import hashlib
import hmac
import importlib.util
import io
import json
import sqlite3
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit


SRC_DIR = Path(__file__).resolve().parents[1] / "app" / "src"
sys.path.insert(0, str(SRC_DIR))
import alertmanager_evidence as evidence
import alert_evidence_mcp


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, SRC_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


class WebhookReceiverTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(receiver.partial_deliveries, clear=True))
        self.enterContext(patch.object(receiver, "completed_receipts", set()))
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(receiver.followups, "DATABASE", Path(directory) / "followups.db"))

    def post(self, payload, *, headers=None, path="/alerts", method="POST"):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        if headers is None:
            headers = f"Content-Type: application/json\r\nContent-Length: {len(raw)}\r\n"
        wire = Mock()
        wire.makefile.return_value = io.BytesIO(
            f"{method} {path} HTTP/1.1\r\nHost: hermes-alerts\r\n{headers}\r\n".encode() + raw
        )
        receiver.Handler(wire, ("alertmanager", 12345), Mock())
        reply = b"".join(call.args[0] for call in wire.sendall.call_args_list)
        return int(reply.split()[1])

    def test_general_delivery_is_stable_across_group_retries(self):
        first = {**alert(), "annotations": {"summary": "private"}, "endsAt": "2026-12-05T09:00:00Z"}
        group = {"alerts": [first, alert(2), alert(3, status="resolved")]}
        deliveries = list(receiver.deliveries(group))
        self.assertEqual(len(deliveries), 2)
        route, message = deliveries[0]
        self.assertEqual(route, "alertmanager")
        normalized = evidence.normalize_notifications(group)[0]
        identity = json.dumps([normalized["fingerprint"], normalized["startsAt"], ""], separators=(",", ":"))
        reference = hashlib.sha256(identity.encode()).hexdigest()[:32]
        self.assertEqual(json.loads(message["alert_json"]), normalized)
        self.assertEqual(message, {"alert_json": json.dumps(normalized, sort_keys=True, separators=(",", ":")),
                                   "incident": reference, "revision": "", "repair": False})
        repeated = {**first, "annotations": {"summary": "different"}, "endsAt": "2026-12-05T12:00:00Z"}
        self.assertEqual(list(receiver.deliveries({"alerts": [repeated]})), [deliveries[0]])
        refired = {**first, "startsAt": "2026-12-05T09:00:00Z"}
        _, new_message = next(receiver.deliveries({"alerts": [refired]}))
        self.assertNotEqual(new_message["incident"], reference)

    def test_singleton_queue_sends_only_current_review_revisions(self):
        for name in ("sonarr", "radarr"):
            with self.subTest(app=name), patch.object(receiver, "review_revisions", return_value=("a"*64, "b"*64)):
                message = {"alerts": [arr_alert(name)]}
                deliveries = list(receiver.deliveries(message))
                self.assertEqual([item["revision"] for _, item in deliveries], ["a"*64, "b"*64])
                self.assertEqual({route for route, _ in deliveries}, {"arr-queue"})
                self.assertTrue(all(item["repair"] for _, item in deliveries))
                self.assertEqual(len({item["incident"] for _, item in deliveries}), 2)
                self.assertEqual(list(receiver.deliveries(message)), deliveries)

    def test_singleton_queue_starts_repair_and_reports_queue_without_reviews(self):
        for name in ("sonarr", "radarr"):
            with self.subTest(app=name), patch.object(receiver, "review_revisions", return_value=()):
                (route, delivery), = receiver.deliveries({"alerts": [arr_alert(name)]})
                self.assertEqual(route, "arr-queue")
                self.assertEqual(delivery["revision"], "")
                self.assertTrue(delivery["repair"])

    def test_mixed_truncated_or_wrong_scope_queue_cannot_start_repairs(self):
        notifications = [
            {"alerts": [arr_alert(), alert(2)]},
            {"alerts": [arr_alert(), alert(2, status="resolved")]},
            {"alerts": [arr_alert()], "truncatedAlerts": 1},
            {"alerts": [arr_alert(namespace="default")]},
        ]
        with patch.object(receiver, "review_revisions") as reviews:
            for group in notifications:
                with self.subTest(group=group):
                    self.assertTrue(all(route == "alertmanager" and not item["repair"]
                                        for route, item in receiver.deliveries(group)))
        reviews.assert_not_called()

    def test_retry_resumes_a_partially_accepted_group(self):
        group = {"alerts": [alert(), alert(2)]}
        persisted = {}
        attempts = []

        def admit(route, message, secret):
            attempts.append(message["incident"])
            if len(attempts) == 2:
                raise ConnectionError("second connection failed")
            self.assertEqual(secret, b"key")
            self.assertEqual(persisted.setdefault(message["incident"], message), message)

        with (
            patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key\n"}),
            patch.object(receiver, "deliver", side_effect=admit),
        ):
            with self.assertLogs(level="WARNING"):
                self.assertEqual(self.post(group), 503)
            self.assertEqual(self.post(group), 202)
            self.assertEqual(self.post(group), 202)
        self.assertEqual(attempts, [attempts[0], attempts[1], attempts[1], attempts[0], attempts[1]])
        self.assertFalse(receiver.partial_deliveries)
        self.assertEqual(len(persisted), 2)

    def test_wait_only_alert_can_escalate_once_after_restart(self):
        group = {"alerts": [alert()]}
        _, initial = next(receiver.deliveries(group))
        normalized = json.loads(initial["alert_json"])
        clock = Mock(return_value=1000)
        with (patch.object(receiver, "time", clock), patch.object(receiver, "deliver") as deliver,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"})):
            self.assertEqual(self.post(group), 202)
            deliver.assert_called_once_with("alertmanager", initial, b"key")
            # The first session stays silent. A fresh receiver claims the later check from disk.
            restarted = load_script("restarted_receiver", "alertmanager-receiver.py")
            clock.return_value += receiver.followups.INTERVAL
            with (patch.object(restarted, "time", clock), patch.object(restarted, "deliver", deliver),
                  patch.object(restarted, "WEBHOOK_KEY", receiver.WEBHOOK_KEY)):
                restarted.dispatch_followup()
            followup = deliver.call_args
            self.assertEqual(followup.args, ("alertmanager", initial, b"key"))
            self.assertNotEqual(followup.kwargs["delivery_id"], initial["incident"])

            with patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"}):
                result = asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))
                self.assertTrue(result["queued"])
                result = asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))
                self.assertFalse(result["queued"])
            clock.return_value += receiver.followups.INTERVAL
            receiver.dispatch_followup()
            self.assertEqual(deliver.call_count, 3)

    def test_verified_recovery_cancels_followups_for_the_same_occurrence(self):
        group = {"alerts": [alert()]}
        _, initial = next(receiver.deliveries(group))
        normalized = json.loads(initial["alert_json"])
        with (patch.object(receiver, "time", return_value=1000), patch.object(receiver, "deliver") as deliver,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"})):
            self.assertEqual(self.post(group), 202)
            self.assertEqual(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "recovered")),
                             {"recorded": True, "queued": False})
            self.assertEqual(self.post(group), 202)
            receiver.time.return_value += receiver.followups.INTERVAL
            receiver.dispatch_followup()
            self.assertEqual(deliver.call_count, 2)

    def test_followup_retries_keep_the_same_id_and_stop_after_the_attempt_limit(self):
        group = {"alerts": [alert()]}
        clock = Mock(return_value=1000)
        with (patch.object(receiver, "time", clock), patch.object(receiver, "deliver") as deliver,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"})):
            self.assertEqual(self.post(group), 202)
            clock.return_value += receiver.followups.INTERVAL
            deliver.side_effect = ConnectionError
            with self.assertRaises(ConnectionError):
                receiver.dispatch_followup()
            failed_id = deliver.call_args.kwargs["delivery_id"]
            deliver.side_effect = None
            clock.return_value += receiver.followups.RETRY_INTERVAL
            receiver.dispatch_followup()
            self.assertEqual(deliver.call_args.kwargs["delivery_id"], failed_id)
            for _ in range(receiver.followups.MAX_FOLLOWUPS):
                clock.return_value += receiver.followups.INTERVAL
                receiver.dispatch_followup()
            self.assertEqual(deliver.call_count, receiver.followups.MAX_FOLLOWUPS + 2)

    def test_only_the_new_alert_occurrence_can_queue_a_brief(self):
        old = alert()
        new = {**old, "startsAt": "2026-12-05T08:05:00Z"}
        group = {"alerts": [old, new]}
        old, new = evidence.normalize_notifications(group)
        with (patch.object(receiver, "deliver"), patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(alert_evidence_mcp, "_run_collector", side_effect=[
                  {"status": "not listed", "newerOccurrence": {"startsAt": new["startsAt"], "status": "active"}},
                  {"status": "active"},
              ])):
            self.assertEqual(self.post(group), 202)
            older = asyncio.run(alert_evidence_mcp.finish_alert(old, "actionable", "Workload unavailable."))
            newer = asyncio.run(alert_evidence_mcp.finish_alert(new, "actionable", "Workload unavailable."))
        self.assertFalse(older["queued"])
        self.assertTrue(newer["queued"])
        pending = receiver.followups.due_signal(receiver.followups.DATABASE, time.time())
        self.assertEqual(pending[0], evidence.incident_id(new))

    def test_pending_signal_survives_restart_and_retries_a_failed_send(self):
        group = {"alerts": [alert()]}
        _, initial = next(receiver.deliveries(group))
        normalized = json.loads(initial["alert_json"])
        clock = Mock(return_value=1000)
        with (patch.object(receiver, "deliver"), patch.object(receiver, "time", clock),
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"}),
              patch.object(alert_evidence_mcp, "time", clock)):
            self.assertEqual(self.post(group), 202)
            result = asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))
            self.assertTrue(result["queued"])
            restarted = load_script("restarted_signal_receiver", "alertmanager-receiver.py")

            attempts = []

            @receiver.contextmanager
            def signed_post(route, body, secret, delivery_id, *, timeout):
                self.assertEqual(route, "alertmanager-signal")
                self.assertEqual(secret, b"key")
                self.assertEqual(timeout, receiver.SIGNAL_CONFIRMATION_SECONDS)
                self.assertGreater(timeout, 30)
                attempts.append((body["brief"], delivery_id))
                if len(attempts) == 1:
                    yield Mock(status=502)
                    return
                receipt = {"status": "delivered", "route": route, "target": "signal", "delivery_id": delivery_id}
                yield Mock(status=200, **{"read.return_value": json.dumps(receipt).encode()})

            with (patch.object(restarted, "time", clock), patch.object(restarted, "_signed_post", signed_post),
                  patch.object(restarted, "WEBHOOK_KEY", receiver.WEBHOOK_KEY),
                  patch.object(restarted.subprocess, "run", return_value=Mock(stdout='{"status":"active"}'))):
                with self.assertRaisesRegex(ValueError, "502"):
                    restarted.dispatch_signal()
                restarted.dispatch_signal()
                self.assertEqual(len(attempts), 1)
                clock.return_value += receiver.followups.SIGNAL_RETRY_INTERVAL
                restarted.dispatch_signal()
                clock.return_value += receiver.followups.SIGNAL_RETRY_INTERVAL
                restarted.dispatch_signal()
            self.assertEqual(len(attempts), 2)
            self.assertNotEqual(attempts[0][1], attempts[1][1])
            self.assertIn("Signal delivery retry", attempts[1][0])
            self.assertIsNone(receiver.followups.due_signal(receiver.followups.DATABASE, clock()))

    def test_verified_recovery_cancels_an_unsent_brief(self):
        group = {"alerts": [alert()]}
        _, initial = next(receiver.deliveries(group))
        normalized = json.loads(initial["alert_json"])
        with (patch.object(receiver, "deliver"), patch.object(receiver, "_signed_post") as post_signal,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"})):
            self.assertEqual(self.post(group), 202)
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))["queued"])
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "recovered"))["recorded"])
            receiver.dispatch_signal()
        post_signal.assert_not_called()

    def test_signal_waits_for_a_usable_state_and_cancels_when_superseded(self):
        group = {"alerts": [alert()]}
        normalized, = evidence.normalize_notifications(group)
        clock = Mock(return_value=1000)
        with (patch.object(receiver, "deliver") as deliver, patch.object(receiver, "time", clock),
              patch.object(alert_evidence_mcp, "time", clock), patch.object(receiver, "_signed_post") as post_signal,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"}),
              patch.object(receiver.subprocess, "run", side_effect=[
                  Mock(stdout='{"status":"unknown"}'),
                  Mock(stdout='{"status":"not listed","newerOccurrence":{"status":"active","startsAt":"2026-12-05T08:10:00Z"}}'),
              ])):
            self.assertEqual(self.post(group), 202)
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))["queued"])
            receiver.dispatch_signal()
            self.assertIsNone(receiver.followups.due_signal(receiver.followups.DATABASE, clock()))
            clock.return_value += receiver.followups.SIGNAL_RETRY_INTERVAL
            pending = receiver.followups.due_signal(receiver.followups.DATABASE, clock())
            self.assertEqual(pending[3], 0)
            receiver.dispatch_signal()
            clock.return_value += receiver.followups.INTERVAL
            self.assertIsNone(receiver.followups.due_signal(receiver.followups.DATABASE, clock()))
            self.assertIsNone(receiver.followups.due_followup(receiver.followups.DATABASE, clock()))
            delayed = {**alert(), "startsAt": "2026-12-05T08:05:00Z"}
            self.assertEqual(self.post({"alerts": [delayed]}), 202)
            deliver.assert_called_once()
        post_signal.assert_not_called()

    def test_newer_webhook_retires_an_older_brief_even_if_new_alert_has_cleared(self):
        old = alert()
        new = {**old, "startsAt": "2026-12-05T00:00:00.000000001-08:00"}
        normalized, = evidence.normalize_notifications({"alerts": [old]})
        with (patch.object(receiver, "deliver") as deliver, patch.object(receiver, "_signed_post") as post_signal,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(receiver.subprocess, "run", return_value=Mock(stdout='{"status":"not listed"}')),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"})):
            self.assertEqual(self.post({"alerts": [old]}), 202)
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))["queued"])
            self.assertEqual(self.post({"alerts": [new]}), 202)
            self.assertEqual(self.post({"alerts": [old]}), 202)
            receiver.dispatch_signal()
            self.assertEqual(deliver.call_count, 2)
            self.assertFalse(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))["queued"])
        post_signal.assert_not_called()

    def test_newer_arr_route_firing_retires_generic_signal_brief(self):
        old = arr_alert()
        group = {"alerts": [old, alert(2, status="resolved")]}
        normalized, = evidence.normalize_notifications(group)
        with (patch.object(receiver, "deliver") as deliver, patch.object(receiver, "_signed_post") as post_signal,
              patch.object(receiver, "review_revisions", return_value=()),
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(receiver.subprocess, "run", return_value=Mock(stdout='{"status":"not listed"}')),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"})):
            self.assertEqual(self.post(group), 202)
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Queue blocked."))["queued"])
            self.assertEqual(self.post({"alerts": [{**old, "startsAt": "2026-12-05T08:10:00Z"}]}), 202)
            self.assertEqual(deliver.call_args.args[0], "arr-queue")
            receiver.dispatch_signal()
        post_signal.assert_not_called()

    def test_signal_accepts_a_unique_millisecond_alertmanager_start(self):
        notice = {**alert(), "startsAt": "2026-12-05T08:00:00.123456789Z"}
        group = {"alerts": [notice]}
        normalized, = evidence.normalize_notifications(group)
        api_row = {**normalized, "startsAt": "2026-12-05T08:00:00.123Z", "status": {"state": "active"}}

        def read_state(*_args, **_kwargs):
            state = alert_evidence_mcp._alert_state(normalized, allow_truncated_start=True)
            self.assertEqual(state["startPrecision"], "milliseconds")
            return Mock(stdout=json.dumps(state))

        with (patch.object(receiver, "deliver"), patch.object(receiver, "_signed_post") as post_signal,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"}),
              patch("alertmanager_investigation._get_json", return_value=[api_row]),
              patch.object(receiver.subprocess, "run", side_effect=read_state)):
            self.assertEqual(self.post(group), 202)
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))["queued"])
            post_signal.return_value.__enter__.return_value = Mock(status=502)
            with self.assertRaisesRegex(ValueError, "502"):
                receiver.dispatch_signal()
        post_signal.assert_called_once()

    def test_database_upgrade_backfills_a_newer_firing_before_signal_dispatch(self):
        group = {"alerts": [alert()]}
        normalized, = evidence.normalize_notifications(group)
        with (patch.object(receiver, "deliver"), patch.object(receiver, "_signed_post") as post_signal,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(receiver.subprocess, "run", return_value=Mock(stdout='{"status":"not listed"}')),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"})):
            self.assertEqual(self.post(group), 202)
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))["queued"])
            newer = {**normalized, "startsAt": "2026-12-05T08:05:00Z"}
            with sqlite3.connect(receiver.followups.DATABASE) as legacy:
                legacy.execute("DROP TABLE latest_occurrences")
                legacy.execute("INSERT INTO followups(incident, alert_json, due, expires) VALUES (?, ?, ?, ?)",
                               (evidence.incident_id(newer), json.dumps(newer), time.time(), time.time() + 60))
            receiver.dispatch_signal()
            self.assertIsNone(receiver.followups.due_signal(receiver.followups.DATABASE, time.time()))
        post_signal.assert_not_called()

    def test_signal_expires_while_acquiring_the_database_lock(self):
        group = {"alerts": [alert()]}
        normalized, = evidence.normalize_notifications(group)
        clock = Mock(return_value=1000)

        store, begin_signal = receiver.followups._store, receiver.followups.begin_signal

        @receiver.contextmanager
        def store_after_wait(path):
            with store(path) as connection:
                clock.return_value += receiver.followups.MAX_AGE
                yield connection

        def begin_after_wait(*args):
            with patch.object(receiver.followups, "_store", store_after_wait):
                return begin_signal(*args)

        with (patch.object(receiver, "deliver"), patch.object(receiver, "time", clock),
              patch.object(alert_evidence_mcp, "time", clock), patch.object(receiver, "_signed_post") as post_signal,
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(alert_evidence_mcp, "_run_collector", return_value={"status": "active"}),
              patch.object(receiver.subprocess, "run", return_value=Mock(stdout='{"status":"active"}')),
              patch.object(receiver.followups, "begin_signal", side_effect=begin_after_wait)):
            self.assertEqual(self.post(group), 202)
            self.assertTrue(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable", "Workload unavailable."))["queued"])
            receiver.dispatch_signal()
        post_signal.assert_not_called()

    def test_old_webhook_prompt_gets_one_fresh_investigation_after_final_followup(self):
        group = {"alerts": [alert()]}
        _, initial = next(receiver.deliveries(group))
        normalized = json.loads(initial["alert_json"])
        clock = Mock(return_value=1000)
        with (patch.object(receiver, "time", clock), patch.object(receiver, "deliver") as deliver,
              patch.object(alert_evidence_mcp, "time", clock),
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"})):
            self.assertEqual(self.post(group), 202)
            recorded = asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable"))
            self.assertEqual(recorded, {"recorded": True, "queued": False, "allowSignal": False})
            receiver.dispatch_followup()
            self.assertEqual(deliver.call_count, 1)

            normal_attempts = []
            for _ in range(receiver.followups.MAX_FOLLOWUPS):
                clock.return_value += receiver.followups.INTERVAL
                receiver.dispatch_followup()
                normal_attempts.append(deliver.call_args.kwargs["delivery_id"])
            self.assertEqual(normal_attempts, [receiver.followups.delivery_id(initial["incident"], attempt)
                                               for attempt in range(1, receiver.followups.MAX_FOLLOWUPS + 1)])
            restarted = load_script("restarted_legacy_receiver", "alertmanager-receiver.py")
            with (patch.object(restarted, "time", clock), patch.object(restarted, "deliver", deliver),
                  patch.object(restarted, "WEBHOOK_KEY", receiver.WEBHOOK_KEY)):
                restarted.dispatch_followup()
            self.assertEqual(deliver.call_count, receiver.followups.MAX_FOLLOWUPS + 2)
            self.assertEqual(deliver.call_args.kwargs["delivery_id"],
                             receiver.followups.delivery_id(initial["incident"], receiver.followups.LEGACY_REFRESH))
            self.assertFalse(asyncio.run(alert_evidence_mcp.finish_alert(normalized, "actionable"))["recorded"])

    def test_completed_alert_under_old_prompt_survives_restart(self):
        exporter = load_script("exporter", "../bootstrap/export_webhook_receipts.py")
        group = {"alerts": [arr_alert()]}
        with patch.object(receiver, "review_revisions", return_value=()) as revisions:
            route, message = next(receiver.deliveries(group))
            incident = message["incident"]
            identity = json.dumps(["default", route, incident], separators=(",", ":")).encode()
            chat = "webhook:v2:" + base64.urlsafe_b64encode(identity).decode().rstrip("=")
            principal = "messaging:" + json.dumps([None, "webhook", chat, None, "webhook:" + route],
                                                   separators=(",", ":"))
            with TemporaryDirectory() as directory:
                database = Path(directory) / "state.db"
                connection = sqlite3.connect(database)
                with connection:
                    connection.execute("CREATE TABLE session_admissions(seq, request_id, principal_id, payload_json, status, outcome)")
                    old_prompt = "Previous route instructions\n" + message["alert_json"] + "\nPrevious brief"
                    for status, outcome in (("queued", None), ("unknown", None), ("terminal", "failed")):
                        connection.execute("INSERT INTO session_admissions VALUES (1, ?, ?, ?, ?, ?)",
                                           (incident, principal, json.dumps({"text": old_prompt}), status, outcome))
                    connection.commit()
                    self.assertEqual(list(exporter.receipts(database)), [])
                    connection.execute("INSERT INTO session_admissions VALUES (2, ?, ?, ?, 'terminal', 'completed')",
                                       (incident, principal, json.dumps({"text": old_prompt})))
                connection.close()
                snapshot = Path(directory) / "receipts.json"
                snapshot.write_text(json.dumps(list(exporter.receipts(database))))
                receiver.restore_receipts(snapshot)
            with (patch.object(receiver, "deliver") as deliver,
                  patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"})):
                self.assertEqual(self.post(group), 202)
                self.assertRegex(deliver.call_args.kwargs["repair_check"], r"^[a-f0-9]{32}$")
                revisions.return_value = ("b" * 64,)
                self.assertEqual(self.post(group), 202)
                self.assertEqual(deliver.call_args.args[1]["revision"], "b" * 64)
                self.assertFalse(deliver.call_args.kwargs)
                revisions.return_value = ()
                group["alerts"][0]["labels"]["job"] = "changed"
                self.assertEqual(self.post(group), 202)
                self.assertFalse(deliver.call_args.kwargs)

    def test_partial_group_eviction_preserves_restored_receipt(self):
        completed = {"alerts": [alert()]}
        route, message = next(receiver.deliveries(completed))
        digest = hashlib.sha256(message["alert_json"].encode()).hexdigest()
        receiver.completed_receipts.add((route, message["incident"], digest))
        with (patch.object(receiver, "MAX_CONFIRMED_DELIVERIES", 1),
              patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"key"}),
              patch.object(receiver, "deliver", side_effect=[None, None, ConnectionError]) as deliver):
            with self.assertLogs(level="WARNING"):
                self.assertEqual(self.post({"alerts": [alert(2), alert(3), alert(4)]}), 503)
            self.assertEqual(len(receiver.partial_deliveries), 1)
            self.assertEqual(self.post(completed), 202)
            self.assertEqual(deliver.call_count, 3)

    def test_unavailable_snapshot_falls_back_to_native_admission(self):
        exporter = load_script("exporter", "../bootstrap/export_webhook_receipts.py")
        with TemporaryDirectory() as directory, self.assertLogs(level="WARNING"):
            directory = Path(directory)
            snapshot = directory / "receipts.json"
            receiver.restore_receipts(snapshot)
            database = directory / "state.db"
            database.write_bytes(b"broken database")
            snapshot.write_text("old snapshot")
            exporter.export_snapshot(database, directory)
            self.assertEqual(json.loads(snapshot.read_text()), [])
            snapshot.write_text(json.dumps([None, ["arr-queue", "a"*32, "b"*64]]))
            receiver.restore_receipts(snapshot)
            self.assertFalse(receiver.completed_receipts)

    def test_cached_repair_requires_a_fresh_confirmation(self):
        message = next(receiver.deliveries({"alerts": [arr_alert()]}))[1]
        with TemporaryDirectory() as directory, patch.object(receiver.http.client, "HTTPConnection") as connect:
            key = Path(directory) / "key"
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"status":"ignored","reason":"script","route":"arr-queue"}'
            with patch.object(receiver, "WEBHOOK_KEY", key):
                key.with_name("repair-check").write_text("previous")
                with self.assertRaises(ValueError):
                    receiver.deliver("arr-queue", message, b"secret", repair_check="current")
                key.with_name("repair-check").write_text("current")
                receiver.deliver("arr-queue", message, b"secret", repair_check="current")

    def test_verified_native_receipt_required(self):
        message = next(receiver.deliveries({"alerts": [alert()]}))[1]
        delivery_id = message["incident"]
        for status, receipt, expected in (
            (202, {"status": "accepted", "delivery_id": delivery_id}, 202),
            (200, {"status": "duplicate", "delivery_id": delivery_id}, 202),
            (200, {"status": "ignored"}, 503),
            (202, {"status": "accepted", "delivery_id": "other"}, 503),
            (429, {}, 503), (503, {}, 503),
        ):
            with (
                self.subTest(status=status, receipt=receipt),
                patch.object(receiver, "WEBHOOK_KEY", **{"read_bytes.return_value": b"secret"}),
                patch.object(receiver.http.client, "HTTPConnection") as connect,
                patch.object(receiver, "time", return_value=12345),
                patch.object(receiver.logging, "warning"),
            ):
                response = Mock(status=status)
                response.__enter__ = Mock(return_value=response)
                response.__exit__ = Mock(return_value=False)
                response.read.return_value = json.dumps(receipt).encode()
                connect.return_value.getresponse.return_value = response
                self.assertEqual(self.post({"alerts": [alert()]}), expected)
                connect.assert_called_once_with("127.0.0.1", 8644, timeout=receiver.REQUEST_SECONDS)
                request = connect.return_value.request.call_args
                self.assertEqual(request.args, ("POST", "/webhooks/alertmanager"))
                body, headers = request.kwargs["body"], request.kwargs["headers"]
                self.assertEqual(json.loads(body), message)
                self.assertEqual(headers["X-Request-ID"], delivery_id)
                self.assertEqual(headers["X-Webhook-Timestamp"], "12345")
                signature = hmac.digest(b"secret", b"12345." + body, "sha256").hex()
                self.assertEqual(headers["X-Webhook-Signature-V2"], signature)

    def test_receiver_bounds_and_filters_requests(self):
        with patch.object(receiver, "deliver") as deliver:
            self.assertEqual(self.post({"alerts": [alert(status="resolved")]}), 202)
            self.assertEqual(self.post(b"", path="/health", method="GET"), 200)
            self.assertEqual(self.post(b"", path="/wrong"), 404)
            self.assertEqual(self.post(b"{"), 400)
            self.assertEqual(self.post({"alerts": "invalid"}), 400)
            self.assertEqual(self.post(b"", headers="Transfer-Encoding: chunked\r\n"), 400)
            self.assertEqual(self.post(b"", headers="Content-Length: 0\r\nContent-Length: 0\r\n"), 400)
            self.assertEqual(self.post(b"", headers="Content-Length: 2000000\r\n"), 413)
            self.assertEqual(self.post(b"", headers="Content-Length: 0\r\n"), 415)
        deliver.assert_not_called()
