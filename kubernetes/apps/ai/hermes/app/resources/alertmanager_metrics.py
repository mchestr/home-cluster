"""Read the current evaluation of the named alerting rule from Prometheus."""

import http.client
import math
from urllib.parse import urlencode

from alertmanager_evidence import EvidenceUnavailable, IDENTIFIER, TIMEOUT, _get_json, _timestamp


PROMETHEUS = "prometheus-operated.observability.svc.cluster.local"
MAX_INSTANCES = 128
MAX_SAMPLES = 3


def _observation(instance):
    result = {"state": instance["state"]}
    if _timestamp(instance.get("activeAt")):
        result["activeAt"] = instance["activeAt"]
    raw = instance.get("value")
    if isinstance(raw, str) and len(raw) <= 64:
        try:
            value = float(raw)
        except ValueError:
            pass
        else:
            if math.isfinite(value):
                result["value"] = value
    return result


def collect_metrics(alert):
    labels = alert.get("labels")
    name = labels.get("alertname") if isinstance(labels, dict) else None
    if not isinstance(name, str) or not IDENTIFIER.fullmatch(name):
        return {"status": "invalid alert name"}
    query = urlencode({"type": "alert", "rule_name[]": name, "group_limit": 2})
    connection = http.client.HTTPConnection(PROMETHEUS, 9090, timeout=TIMEOUT)
    try:
        response = _get_json(connection, f"/api/v1/rules?{query}")
    except EvidenceUnavailable as error:
        return {"status": str(error)}
    if not isinstance(response, dict) or response.get("status") != "success":
        return {"status": "Prometheus rule lookup failed"}
    data = response.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        return {"status": "invalid rule response"}
    rules = []
    for group in data["groups"]:
        if not isinstance(group, dict) or not isinstance(group.get("rules"), list):
            return {"status": "invalid rule group"}
        for rule in group["rules"]:
            if isinstance(rule, dict) and rule.get("type") == "alerting" and rule.get("name") == name:
                rules.append(rule)
    if data.get("groupNextToken") or len(rules) > 1:
        return {"status": "multiple candidate rule groups"}
    if not rules:
        return {"status": "no rule with this name in Prometheus"}
    rule = rules[0]
    result = {"status": "rule found"}
    if rule.get("state") in ("inactive", "pending", "firing"):
        result["ruleState"] = rule["state"]
    if rule.get("health") in ("unknown", "ok", "err"):
        result["ruleHealth"] = rule["health"]
    if _timestamp(rule.get("lastEvaluation")):
        result["lastEvaluation"] = rule["lastEvaluation"]
    instances = rule.get("alerts")
    if not isinstance(instances, list):
        result["instanceStatus"] = "active instances unavailable"
        return result
    # Only match the retained alert labels. Prometheus-only dimensions can
    # distinguish several instances, and external labels may prevent a match.
    matches = []
    for instance in instances[:MAX_INSTANCES]:
        if not isinstance(instance, dict) or instance.get("state") not in ("pending", "firing"):
            continue
        actual = instance.get("labels")
        if isinstance(actual, dict) and all(actual.get(key) == value for key, value in labels.items()):
            matches.append(_observation(instance))
    result["matchingInstancesExamined"] = len(matches)
    result["samples"] = matches[:MAX_SAMPLES]
    result["partial"] = len(instances) > MAX_INSTANCES or len(matches) > MAX_SAMPLES
    return result
