import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "resources"))
import alertmanager_metrics as metrics


class AlertMetricsTest(unittest.TestCase):
    labels = {"alertname": "MQTTFailures", "severity": "warning", "app": "frigate"}

    def lookup(self, groups):
        payload = {"status": "success", "data": {"groups": groups}}
        with patch.object(metrics, "_get_json", return_value=payload) as get:
            result = metrics.collect_metrics({"labels": self.labels})
        connection, path = get.call_args.args
        self.assertEqual((connection.host, connection.port), (metrics.PROMETHEUS, 9090))
        self.assertEqual(urlsplit(path).path, "/api/v1/rules")
        self.assertEqual(parse_qs(urlsplit(path).query), {
            "type": ["alert"], "rule_name[]": ["MQTTFailures"], "group_limit": ["2"],
        })
        return result

    def rule(self, instances):
        return {"type": "alerting", "name": self.labels["alertname"], "state": "firing", "health": "ok",
                "lastEvaluation": "2026-12-06T20:20:00Z", "alerts": instances}

    def test_returns_only_values_from_instances_matching_all_retained_labels(self):
        first = {"labels": self.labels, "state": "firing", "value": "1.5e+01", "annotations": {"text": "private"}}
        other = {**first, "labels": {**self.labels, "app": "other"}, "value": "99"}
        result = self.lookup([{"rules": [self.rule([other, first])]}])
        self.assertEqual(result, {"status": "rule found", "ruleState": "firing", "ruleHealth": "ok",
                                  "lastEvaluation": "2026-12-06T20:20:00Z", "matchingInstancesExamined": 1,
                                  "samples": [{"state": "firing", "value": 15.0}], "partial": False})

    def test_distinguishes_firing_elsewhere_from_missing_rule_or_unavailable_source(self):
        result = self.lookup([{"rules": [self.rule([{"labels": {"alertname": "MQTTFailures"}, "state": "firing"}])]}])
        self.assertEqual(result["ruleState"], "firing")
        self.assertEqual(result["samples"], [])
        self.assertEqual(self.lookup([]), {"status": "no rule with this name in Prometheus"})
        with patch.object(metrics, "_get_json", side_effect=metrics.EvidenceUnavailable("request timed out")):
            self.assertEqual(metrics.collect_metrics({"labels": self.labels}), {"status": "request timed out"})

    def test_multiple_rules_cannot_be_attributed_to_this_alert(self):
        rule = self.rule([])
        self.assertEqual(self.lookup([{"rules": [rule, rule]}]), {"status": "multiple candidate rule groups"})

    def test_caps_instances_and_samples_and_omits_nonnumeric_or_nonfinite_values(self):
        instances = [{"labels": self.labels, "state": "pending", "value": value}
                     for value in ("NaN", "Inf", "private", "0", "1")]
        with patch.object(metrics, "MAX_INSTANCES", 4):
            result = self.lookup([{"rules": [self.rule(instances)]}])
        self.assertEqual(result["matchingInstancesExamined"], 4)
        self.assertEqual(result["samples"], [{"state": "pending"}] * 3)
        self.assertTrue(result["partial"])

    def test_missing_or_invalid_name_never_queries_all_rules(self):
        with patch.object(metrics, "_get_json") as get:
            for labels in ({}, {"alertname": 'a&query=up'}):
                self.assertEqual(metrics.collect_metrics({"labels": labels}), {"status": "invalid alert name"})
        get.assert_not_called()
