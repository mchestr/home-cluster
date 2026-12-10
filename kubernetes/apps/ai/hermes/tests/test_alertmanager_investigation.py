import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
import alertmanager_investigation as investigation
import alertmanager_ceph as ceph


ALERT = {"labels": {"alertname": "FrigateMQTTUnreachable", "app": "frigate"},
         "fingerprint": "abcdef9876543210", "startsAt": "2026-12-06T20:16:23.123456789Z"}
SOURCE = {"namespace": "default", "pod": "frigate-7d-abc"}


class AlertStateTest(unittest.TestCase):
    def test_only_matches_exact_occurrence_with_equivalent_offsets(self):
        row = {**ALERT, "startsAt": "2026-12-06T12:16:23.123456789-08:00",
               "status": {"state": "suppressed", "silencedBy": ["private-id"], "inhibitedBy": []}}
        with patch.object(investigation, "_get_json", return_value=[row]) as read:
            result = investigation._alert_state(ALERT)
        self.assertEqual(result["status"], "suppressed")
        self.assertTrue(result["silenced"])
        self.assertFalse(result["inhibited"])
        self.assertNotIn("private-id", json.dumps(result))
        conn, path = read.call_args.args
        self.assertEqual(conn.host, "alertmanager-operated.observability.svc.cluster.local")
        self.assertEqual(parse_qs(urlsplit(path).query)["filter"], ['alertname="FrigateMQTTUnreachable"'])

    def test_new_occurrence_does_not_establish_original_recovery(self):
        newer = {**ALERT, "startsAt": "2026-12-06T20:16:24Z", "status": {"state": "active"}}
        with patch.object(investigation, "_get_json", return_value=[newer]):
            result = investigation._alert_state(ALERT)
        self.assertEqual(result["status"], "not listed")
        self.assertIn("does not establish", result["interpretation"])
        self.assertEqual(result["newerOccurrence"], {"status": "active", "startsAt": newer["startsAt"],
                                                     "silenced": False, "inhibited": False})

    def test_unrelated_alert_and_older_matching_fingerprint_do_not_count_as_recurrence(self):
        rows = [{**ALERT, "fingerprint": "0000000000000000", "startsAt": "2026-12-06T20:16:24Z"},
                {**ALERT, "startsAt": "2026-12-06T20:16:22Z"}]
        with patch.object(investigation, "_get_json", return_value=rows):
            result = investigation._alert_state(ALERT)
        self.assertNotIn("newerOccurrence", result)

    def test_same_fingerprint_with_api_time_truncated_to_milliseconds_is_unknown(self):
        with patch.object(investigation, "_get_json", return_value=[{**ALERT, "startsAt": "2026-12-06T20:16:23.123Z"}]):
            result = investigation._alert_state(ALERT)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("precision", result["error"])
        self.assertNotIn("newerOccurrence", result)

    def test_failed_source_and_partial_data_are_unknown(self):
        for raw in (investigation.EvidenceUnavailable("HTTP 503"), [ALERT] * 257, [{}], {**ALERT}):
            with self.subTest(raw=type(raw)), patch.object(investigation, "_get_json") as read:
                if isinstance(raw, Exception):
                    read.side_effect = raw
                else:
                    read.return_value = raw
                result = investigation._alert_state(ALERT)
                self.assertEqual(result["status"], "unknown")


class InvestigationTest(unittest.TestCase):
    def setUp(self):
        self.state = self.enterContext(patch.object(investigation, "_alert_state", return_value={"status": "active"}))
        self.logs = self.enterContext(patch.object(investigation, "collect_logs", return_value={"sources": [SOURCE], "hasIncidentMatches": True}))
        self.kube = self.enterContext(patch.object(investigation, "collect_kubernetes",
                                                   return_value={"resources": [{"status": {"phase": "Running"}}]}))
        self.prom = self.enterContext(patch.object(investigation, "collect_metrics", return_value={"status": "rule found"}))

    def test_links_exact_log_sources_and_actual_mqtt_service_without_exposing_addresses(self):
        def endpoint(name, ready, namespace="default"):
            return {"addresses": ["private-address"], "conditions": {"ready": ready},
                    "targetRef": {"kind": "Pod", "namespace": namespace, "name": name}}

        slices = {"items": [{"metadata": {"namespace": "default", "labels": {"kubernetes.io/service-name": "mosquitto"}},
                             "ports": [{"port": 1883, "protocol": "TCP"}],
                             "endpoints": [endpoint("broker-0", True), endpoint("broker-1", False),
                                           endpoint("broker-2", None, "elsewhere")]}]}
        with patch.object(investigation, "_kubernetes_get", return_value=slices) as read:
            result = investigation.collect_investigation(ALERT)
        self.kube.assert_any_call(ALERT, [SOURCE])
        broker_pods = [{"namespace": "default", "pod": name} for name in ("broker-0", "broker-1")]
        self.kube.assert_called_with({"labels": {"namespace": "default", "app": "mosquitto"},
                                      "startsAt": ALERT["startsAt"]}, broker_pods)
        path, = read.call_args.args
        self.assertEqual(urlsplit(path).path, "/apis/discovery.k8s.io/v1/namespaces/default/endpointslices")
        self.assertEqual(parse_qs(urlsplit(path).query)["labelSelector"], ["kubernetes.io/service-name=mosquitto"])
        self.assertEqual(result["mqttBroker"]["endpoints"]["mqttEndpointEntries"],
                         {"ready": 1, "notReady": 1, "unknown": 1})
        self.assertNotIn("private-address", json.dumps(result))
        self.prom.assert_not_called()

    def test_missing_kubernetes_or_missing_logs_collects_metrics_and_does_not_invent_broker(self):
        alert = {**ALERT, "labels": {"alertname": "SomeOtherAlert", "app": "frigate"}}
        self.kube.return_value = {"resources": [{"status": "HTTP 404"}]}
        with patch.object(investigation, "_kubernetes_get") as read:
            self.assertIn("ruleEvaluation", investigation.collect_investigation(alert))
            self.kube.return_value = {"resources": [{"status": {"phase": "Running"}}]}
            self.logs.return_value = {"sources": [SOURCE], "hasIncidentMatches": False}
            self.assertIn("ruleEvaluation", investigation.collect_investigation(alert))
            read.assert_not_called()
        self.assertEqual(self.prom.call_count, 2)

    def test_zigbee_broker_endpoint_failure_is_separate_from_pod_health(self):
        alert = {**ALERT, "labels": {"app": "zigbee2mqtt", "alertname": "ZigbeeMQTTUnreachable"}}
        with patch.object(investigation, "_kubernetes_get", side_effect=investigation.EvidenceUnavailable("HTTP 403")):
            result = investigation.collect_investigation(alert)
        self.assertEqual(result["mqttBroker"]["endpoints"], {"error": "HTTP 403"})
        self.assertIn("pods", result["mqttBroker"])

    def test_cluster_wide_monitor_alert_queries_quorum_and_does_not_guess_a_pod(self):
        alert = {**ALERT, "labels": {"alertname": "CephMonDown", "cluster": "rook-ceph"}}
        series = [{"metric": {"ceph_daemon": daemon, "pod": "manager-scrape-target"}, "value": [1, value]}
                  for daemon, value in (("mon.a", "1"), ("mon.b", "1"), ("mon.c", "0"), ("mon.c", "1"))]
        response = {"status": "success", "data": {"resultType": "vector", "result": series}}
        pods = {"items": [{"metadata": {"name": "rook-ceph-mon-c-123", "namespace": "rook-ceph",
                                        "labels": {"app": "rook-ceph-mon", "ceph_daemon_id": "c"}},
                           "spec": {"nodeName": "m0"}, "status": {"phase": "Running"}}]}
        health = ceph.EvidenceUnavailable("HTTP 503")
        upgrade = {"status": {"phase": "Upgrading", "currentNodes": ["m0"],
                              "rebootingNodes": [{"nodeName": "m0"}], "failedNodes": [{"nodeName": "m1"}]}}
        with (patch.object(ceph, "_get_json", return_value=response) as query,
              patch.object(ceph, "_kubernetes_get", side_effect=[pods, health, upgrade])):
            result = investigation.collect_investigation(alert)
        self.logs.assert_not_called()
        self.kube.assert_not_called()
        self.assertEqual(result["talosUpgrade"]["currentNodes"], ["m0"])
        self.assertEqual(result["talosUpgrade"]["rebootingNodes"], ["m0"])
        self.assertEqual(result["talosUpgrade"]["failedNodes"], ["m1"])
        monitors = result["cephMonitors"]
        self.assertEqual(monitors["cephCluster"], {"error": "HTTP 503"})
        self.assertEqual(monitors["monitorPods"]["pods"][0]["node"], "m0")
        self.assertEqual(monitors["quorumAtAlertStart"]["members"],
                         {"mon.a": "in", "mon.b": "in", "mon.c": "exporters disagree"})
        self.assertEqual(query.call_count, 2)
        self.assertEqual(parse_qs(urlsplit(query.call_args_list[0].args[1]).query)["time"], [alert["startsAt"]])
        self.assertNotIn("manager-scrape-target", json.dumps(result))
