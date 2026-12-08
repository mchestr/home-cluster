"""Read the current evaluation from the alert's Prometheus or VictoriaLogs rule evaluator."""

import http.client
import math
from urllib.parse import urlencode

from alertmanager_evidence import EvidenceUnavailable, IDENTIFIER, TIMEOUT, _get_json, _timestamp
from alertmanager_logs import MQTT_RULES


PROMETHEUS = "prometheus-operated.observability.svc.cluster.local"
VMALERT = "vmalert-logs.observability.svc.cluster.local"
LOG_RULE_NAMES = {name for name, _app in MQTT_RULES}
MAX_GROUPS = 2
MAX_RULES = 32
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
    vmalert = name in LOG_RULE_NAMES
    evaluator = "vmalert-logs" if vmalert else "Prometheus"
    host, port = (VMALERT, 8080) if vmalert else (PROMETHEUS, 9090)
    query = urlencode({"type": "alert", "rule_name[]": name, "group_limit": MAX_GROUPS})
    connection = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
    try:
        response = _get_json(connection, f"/api/v1/rules?{query}")
    except EvidenceUnavailable as error:
        return {"evaluator": evaluator, "status": str(error)}
    return {"evaluator": evaluator, **_rule_result(response, name, labels, evaluator)}


def _rule_result(response, name, labels, evaluator):
    if not isinstance(response, dict) or response.get("status") != "success":
        return {"status": "rule lookup failed"}
    data = response.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        return {"status": "invalid rule response"}
    if len(data["groups"]) > MAX_GROUPS or data.get("groupNextToken") or response.get("total_pages", 1) != 1:
        return {"status": "rule group response exceeds lookup limit"}
    rules = []
    inspected = 0
    for group in data["groups"]:
        if not isinstance(group, dict) or not isinstance(group.get("rules"), list):
            return {"status": "invalid rule group"}
        inspected += len(group["rules"])
        if inspected > MAX_RULES:
            return {"status": "rule response exceeds lookup limit"}
        for rule in group["rules"]:
            if isinstance(rule, dict) and rule.get("type") == "alerting" and rule.get("name") == name:
                rules.append((group, rule))
    if len(rules) > 1:
        return {"status": "multiple candidate rule groups"}
    if not rules:
        return {"status": f"no rule with this name in {evaluator}"}
    group, rule = rules[0]
    result = {"status": "rule found"}
    if rule.get("state") in ("inactive", "pending", "firing"):
        result["ruleState"] = rule["state"]
    if rule.get("health") in ("unknown", "ok", "err"):
        result["ruleHealth"] = rule["health"]
    evaluated = _timestamp(rule.get("lastEvaluation"))
    if evaluated and evaluated.year > 1:
        result["lastEvaluation"] = rule["lastEvaluation"]
    elif evaluator == "vmalert-logs":
        # vmalert may return Go's zero time on the rule while its group carries the real evaluation.
        group_evaluated = _timestamp(group.get("lastEvaluation"))
        if group_evaluated and group_evaluated.year > 1:
            result["groupLastEvaluation"] = group["lastEvaluation"]
    instances = rule.get("alerts", [] if evaluator == "vmalert-logs" and rule.get("state") == "inactive" else None)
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
