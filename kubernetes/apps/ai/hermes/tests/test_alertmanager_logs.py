import json
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/resources"))
import alertmanager_logs as logs


NOW = datetime(2026, 12, 6, 20, 25, tzinfo=timezone.utc)
FRIGATE_ALERT = {"labels": {"alertname": "FrigateMQTTUnreachable", "app": "frigate"},
                 "startsAt": "2026-12-06T20:20:00Z"}


def stream(pod="frigate-1"):
    return {"k_namespace_name": "default", "k_pod_name": pod,
            "firstMatch": "2026-12-06T20:16:23Z", "lastMatch": "2026-12-06T20:18:23Z",
            "matches": "2", "mqttDisconnected": "1", "mqttConnectFailed": "1", "stops": "0", "cleanExits": "0"}


class LogEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(logs, "datetime", wraps=datetime)).now.return_value = NOW

    def test_rule_matches_before_starts_at_join_to_the_source_pod(self):
        row = {**stream(), "lastConnected": "2026-12-06T20:19:00Z", "_msg": "untrusted raw free text"}
        with patch.object(logs, "_read", side_effect=[[row], []]) as read:
            result = logs.collect_logs(FRIGATE_ALERT)
        query, start, end = read.call_args_list[0].args
        self.assertIn('{app="frigate"}', query)
        self.assertIn('"MQTT disconnected" or "Unable to connect to MQTT server"', query)
        self.assertLess(start, datetime.fromisoformat(row["firstMatch"].replace("Z", "+00:00")))
        self.assertEqual(end, NOW)
        self.assertEqual([w["kind"] for w in result["windows"]], ["incident", "recent"])
        self.assertEqual([w["matches"] for w in result["windows"]], [2, 0])
        self.assertEqual(read.call_args_list[1].args[1], NOW - timedelta(minutes=5))
        self.assertTrue(result["hasIncidentMatches"])
        self.assertEqual(result["sources"], [{"namespace": "default", "pod": "frigate-1"}])
        observation = result["windows"][0]["streams"][0]
        self.assertEqual(observation["matches"], 2)
        self.assertGreater(observation["lastConnected"], observation["lastMatch"])
        self.assertNotIn(row["_msg"], str(result))

    def test_distinguishes_shutdown_disconnects_from_failures_before_the_stop(self):
        old = {**stream(), "mqttDisconnected": "2", "mqttConnectFailed": "0", "stops": "1", "cleanExits": "1",
               "firstMatch": "2026-12-06T20:16:23Z", "lastMatch": "2026-12-06T20:16:24Z",
               "lastStopRequested": "2026-12-06T20:16:21Z", "lastCleanExit": "2026-12-06T20:16:25Z"}
        new = {"k_namespace_name": "default", "k_pod_name": "frigate-2", "matches": "0",
               "mqttDisconnected": "0", "mqttConnectFailed": "0", "stops": "0", "cleanExits": "0",
               "lastStartRequested": "2026-12-06T20:16:30Z"}
        with patch.object(logs, "_read", return_value=[old, new]):
            window = logs.collect_logs(FRIGATE_ALERT)["windows"][0]
        self.assertEqual(window["shutdownEvidence"], [{
            "namespace": "default", "pod": "frigate-1", "disconnectsDuringCleanShutdown": 2,
            "otherPodsStartingAfterExit": ["frigate-2"]}])
        with patch.object(logs, "_read", return_value=[{**old, "firstMatch": "2026-12-06T20:16:19Z"}, new]):
            self.assertNotIn("shutdownEvidence", logs.collect_logs(FRIGATE_ALERT)["windows"][0])
        with patch.object(logs, "_read", return_value=[{**old, "stops": "2"}, new]):
            self.assertNotIn("shutdownEvidence", logs.collect_logs(FRIGATE_ALERT)["windows"][0])

    def test_recent_failure_and_incident_start_marker_do_not_establish_an_incident_match(self):
        marker = {**stream("replacement"), "matches": "0", "mqttConnectFailed": "0", "mqttDisconnected": "0",
                  "lastStartRequested": "2026-12-06T20:16:30Z"}
        current = {**stream(), "firstMatch": "2026-12-06T20:22:30Z", "lastMatch": "2026-12-06T20:23:30Z"}
        with patch.object(logs, "_read", side_effect=[[marker], [current]]):
            result = logs.collect_logs(FRIGATE_ALERT)
        self.assertEqual([w["matches"] for w in result["windows"]], [0, 2])
        self.assertFalse(result["hasIncidentMatches"])
        self.assertIn({"namespace": "default", "pod": "replacement"}, result["sources"])

    def test_zigbee_uses_its_own_mqtt_rule(self):
        labels = {"alertname": "ZigbeeMQTTUnreachable", "app": "zigbee2mqtt"}
        with patch.object(logs, "_read", return_value=[]) as read:
            logs.collect_logs({"labels": labels})
        query = read.call_args.args[0]
        self.assertIn('{app="zigbee2mqtt"}', query)
        self.assertIn('"Not connected to MQTT server"', query)
        self.assertNotIn("service frigate", query)

    def test_old_alert_queries_discrete_short_windows_and_preserves_partial_results(self):
        old = {**FRIGATE_ALERT, "startsAt": (NOW - timedelta(days=2)).isoformat()}
        with patch.object(logs, "_read", side_effect=[logs.EvidenceUnavailable("HTTP 503"), []]) as read:
            result = logs.collect_logs(old)
        self.assertEqual(read.call_count, 2)
        self.assertLess(read.call_args_list[0].args[2], read.call_args_list[1].args[1])
        self.assertEqual(result["windows"][0]["unavailable"], "HTTP 503")
        self.assertEqual(result["windows"][1]["streams"], [])
        self.assertNotIn("recovered", str(result).lower())

    def test_unscoped_or_invalid_labels_never_form_a_query(self):
        with patch.object(logs, "_read") as read:
            for labels in ({"pod": "unscoped"}, {"namespace": "default"}, {"app": 'a"} | stats count()'},
                           {"app": "valid", "namespace": "../x"}):
                self.assertEqual(logs.collect_logs({"labels": labels})["sources"], [])
            read.assert_not_called()

    def test_generic_pod_query_uses_validated_namespace_and_error_categories(self):
        labels = {"alertname": "KubePodNotReady", "namespace": "ai", "pod": "hermes-1"}
        with patch.object(logs, "_read", return_value=[]) as read:
            logs.collect_logs({"labels": labels})
        query = read.call_args.args[0]
        self.assertIn('k_namespace_name="ai",k_pod_name="hermes-1"', query)
        self.assertIn("connection refused", query)
        self.assertNotIn("MQTT", query)

    def test_malformed_counts_or_source_are_reported_as_evidence_gaps(self):
        for override in ({"matches": "-1"}, {"k_pod_name": "bad name"}, {"firstMatch": "not a timestamp"}):
            with patch.object(logs, "_read", return_value=[{**stream(), **override}]):
                result = logs.collect_logs(FRIGATE_ALERT)
            self.assertIn("unavailable", result["windows"][0])
            self.assertEqual(result["sources"], [])

    def test_limits_rows_and_sources(self):
        with patch.object(logs, "_read", return_value=[stream(f"frigate-{i}") for i in range(logs.POD_LIMIT + 1)]):
            result = logs.collect_logs(FRIGATE_ALERT)
        self.assertTrue(result["windows"][0]["partial"])
        self.assertEqual(len(result["sources"]), logs.POD_LIMIT)

    def test_http_reader_only_transports_bounded_aggregates(self):
        connection = MagicMock()
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = (json.dumps(stream()) + "\n").encode()
        with patch.object(logs.http.client, "HTTPConnection", return_value=connection) as factory:
            self.assertEqual(logs._read("fixed query", NOW, NOW), [stream()])
            response.read.return_value = b"x" * (logs.MAX_BYTES + 1)
            with self.assertRaisesRegex(logs.EvidenceUnavailable, "byte limit"):
                logs._read("fixed query", NOW, NOW)
            factory.assert_called_with(logs.HOST, 9428, timeout=logs.SECONDS)
        args = connection.request.call_args.args
        self.assertEqual(args[0], "GET")
        self.assertEqual(urlsplit(args[1]).path, "/select/logsql/query")
        self.assertEqual(parse_qs(urlsplit(args[1]).query)["query"], ["fixed query"])
        response.read.assert_called_with(logs.MAX_BYTES + 1)

    def test_deadline_covers_slow_headers(self):
        connection = MagicMock()
        connection.getresponse.side_effect = lambda: time.sleep(1)
        with patch.object(logs.http.client, "HTTPConnection", return_value=connection), patch.object(logs, "SECONDS", .02):
            with self.assertRaisesRegex(logs.EvidenceUnavailable, "timed out"):
                logs._read("fixed query", NOW, NOW)
        connection.close.assert_called_once()
