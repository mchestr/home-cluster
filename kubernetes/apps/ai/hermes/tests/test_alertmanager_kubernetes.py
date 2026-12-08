import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
import alertmanager_evidence as evidence


def pod(namespace="default", name="frigate-7d99-abc", labels=None):
    return {
        "metadata": {
            "namespace": namespace, "name": name, "uid": "pod-id",
            "labels": labels or {"app.kubernetes.io/instance": "frigate"},
            "ownerReferences": [{"kind": "ReplicaSet", "name": "frigate-7d99", "controller": True}],
        },
        "spec": {"containers": [{"env": [{"name": "CREDENTIAL", "value": "private-data"}]}]},
        "status": {
            "phase": "Running",
            "conditions": [{"type": "Ready", "status": "True", "lastTransitionTime": "2026-12-06T20:16:25Z"}],
            "containerStatuses": [{
                "name": "frigate", "ready": True, "restartCount": 2,
                "lastState": {"terminated": {"reason": "OOMKilled", "message": "private-data",
                                              "finishedAt": "2026-12-06T20:16:24Z"}},
            }],
        },
    }


class KubernetesEvidenceTest(unittest.TestCase):
    def test_app_only_notification_uses_matching_log_pod_and_preserves_incident_times(self):
        alert = {"labels": {"app": "frigate"}, "startsAt": "2026-12-06T20:16:23Z"}
        source = {"namespace": "default", "pod": "frigate-7d99-abc"}
        event = {
            "type": "Warning", "reason": "Unhealthy", "message": "private-data", "lastTimestamp": "2026-12-06T20:16:21Z",
            "involvedObject": {"kind": "Pod", "name": source["pod"], "uid": "pod-id"},
        }
        with patch.object(evidence, "_kubernetes_get", side_effect=[pod(), {"items": [event]}]) as get:
            result = evidence.collect_kubernetes(alert, [source, source, {"namespace": "invalid/ns", "pod": "p"}])
        self.assertEqual(get.call_args_list[0].args, ("/api/v1/namespaces/default/pods/frigate-7d99-abc",))
        self.assertEqual(get.call_count, 2)
        obj, = result["resources"]
        self.assertEqual(obj["controller"], {"kind": "ReplicaSet", "name": "frigate-7d99"})
        self.assertEqual(obj["status"]["containers"][0]["lastTerminationTime"], "2026-12-06T20:16:24Z")
        self.assertEqual(obj["status"]["conditions"][0]["lastTransitionTime"], "2026-12-06T20:16:25Z")
        self.assertEqual(obj["events"]["warnings"][0]["secondsFromAlertStart"], -2)
        self.assertIn("previous frigate container", result["nextCheck"])
        self.assertNotIn("private-data", json.dumps(result))

    def test_named_workload_is_followed_even_if_logs_come_from_other_pods(self):
        with patch.object(evidence, "_kubernetes_get", return_value={"spec": {"replicas": 3}}) as get:
            result = evidence.collect_kubernetes({"labels": {"namespace": "ai", "deployment": "hermes"}},
                                                 [{"namespace": "other", "pod": "other-pod"}])
        get.assert_called_once_with("/apis/apps/v1/namespaces/ai/deployments/hermes")
        self.assertEqual(result["resources"][0]["status"], {"desiredReplicas": 3})

    def test_deployment_reports_availability_only_for_current_generation(self):
        alert = {"labels": {"namespace": "ai", "deployment": "hermes"}}
        for status, expected in (
            ({"observedGeneration": 2}, 0),
            ({"observedGeneration": 1}, None),
            ({"observedGeneration": 1, "availableReplicas": 2}, None),
            ({"availableReplicas": 2}, None),
            ({"observedGeneration": 2, "availableReplicas": None}, None),
            ({"observedGeneration": 2, "availableReplicas": 2}, 2),
        ):
            resource = {"metadata": {"generation": 2}, "spec": {"replicas": 3}, "status": status}
            with self.subTest(status=status), patch.object(evidence, "_kubernetes_get", return_value=resource):
                result = evidence.collect_kubernetes(alert, [])
                self.assertEqual(result["resources"][0]["status"].get("availableReplicas"), expected)

    def test_cluster_label_lookup_reports_ambiguous_matches_and_preserves_limit(self):
        def get(path):
            parsed = urlsplit(path)
            query = parse_qs(parsed.query)
            if parsed.path.endswith("/events"):
                return {"items": []}
            self.assertEqual(parsed.path, "/api/v1/pods")
            self.assertEqual(int(query["limit"][0]), evidence.MAX_PODS + 1)
            key, app = query["labelSelector"][0].split("=")
            self.assertIn(key, evidence.POD_LABELS)
            self.assertEqual(app, "frigate")
            if key == "app":
                return {"items": [pod(ns, labels={key: app}) for ns in ("a", "b", "c")],
                        "metadata": {"continue": "private-data"}}
            return {"items": []}

        with patch.object(evidence, "_kubernetes_get", side_effect=get):
            result = evidence.collect_kubernetes({"labels": {"app": "frigate"}}, [])
        self.assertEqual(len(result["resources"]), evidence.MAX_PODS)
        self.assertTrue(result["partial"])
        self.assertIn("ambiguous", result["attribution"])
        self.assertNotIn("private-data", json.dumps(result))

    def test_scope_mismatch_does_not_expand_namespace_or_copy_unmatched_pods(self):
        with patch.object(evidence, "_kubernetes_get", return_value={"items": [pod("other")]}) as get:
            result = evidence.collect_kubernetes({"labels": {"app": "frigate", "namespace": "media"}},
                                                 [{"namespace": "other", "pod": "test"}])
        self.assertEqual(result["resources"], [])
        self.assertTrue(all(call.args[0].startswith("/api/v1/namespaces/media/pods?labelSelector=")
                            for call in get.call_args_list))

    def test_missing_or_invalid_identity_never_lists_unfiltered_resources(self):
        with patch.object(evidence, "_kubernetes_get") as get:
            for labels in ({}, {"app": "bad,app"}, {"namespace": "../all", "app": "valid"}):
                self.assertEqual(evidence.collect_kubernetes({"labels": labels}, [])["resources"], [])
            get.assert_not_called()

    def test_deleted_log_source_keeps_its_404_and_samples_current_same_namespace_candidate(self):
        def get(path):
            parsed = urlsplit(path)
            if parsed.path.endswith("/pods/old-pod"):
                raise evidence.EvidenceUnavailable("HTTP 404")
            if parsed.path.endswith("/events"):
                return {"items": []}
            self.assertEqual(parsed.path, "/api/v1/namespaces/default/pods")
            key, value = parse_qs(parsed.query)["labelSelector"][0].split("=")
            self.assertEqual(value, "frigate")
            return {"items": [pod(name=name, labels={key: value}) for name in ("new-1", "new-2")]}

        with patch.object(evidence, "_kubernetes_get", side_effect=get) as read:
            result = evidence.collect_kubernetes({"labels": {"app": "frigate"}}, [{"namespace": "default", "pod": "old-pod"}])
        old, candidate = result["resources"]
        self.assertEqual((old["resource"]["name"], old["status"]), ("old-pod", "HTTP 404"))
        self.assertIn("candidate", candidate["matchedBy"])
        self.assertEqual(candidate["resource"]["name"], "new-1")
        self.assertTrue(result["currentCandidateLookup"]["partial"])
        self.assertEqual(read.call_count, 5)

    def test_source_access_failure_does_not_trigger_replacement_discovery(self):
        with patch.object(evidence, "_kubernetes_get", side_effect=evidence.EvidenceUnavailable("HTTP 403")) as read:
            result = evidence.collect_kubernetes({"labels": {"app": "frigate"}}, [{"namespace": "default", "pod": "p"}])
        self.assertNotIn("currentCandidateLookup", result)
        self.assertEqual(read.call_count, 1)
