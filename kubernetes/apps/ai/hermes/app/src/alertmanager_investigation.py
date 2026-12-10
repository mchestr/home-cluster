"""Correlate one firing notification with current state and time-scoped observations."""

import http.client
from datetime import datetime, timezone
from urllib.parse import urlencode

from alertmanager_ceph import MONITOR_ALERTS, collect_ceph_monitors, collect_talos_upgrade
from alertmanager_evidence import (
    EvidenceUnavailable, FINGERPRINT, IDENTIFIER, TIMEOUT, _get_json, _kubernetes_get, _name, _object, _timestamp,
    _valid, collect_kubernetes,
)
from alertmanager_logs import collect_logs
from alertmanager_metrics import collect_metrics
from arr_alert_evidence import ALERT_APPS, collect_arr_review, queue_alert_app


ALERTMANAGER = "alertmanager-operated.observability.svc.cluster.local"
MAX_ALERTS = 256
MQTT_CLIENTS = {"FrigateMQTTUnreachable": "frigate", "ZigbeeMQTTUnreachable": "zigbee2mqtt"}
SLICE_LIMIT = 2
ENDPOINT_LIMIT = 16


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _instant(value):
    # datetime compares timezone offsets and up to six fractional digits. Preserve
    # the remaining digits so a new occurrence can never match the previous one.
    parsed = _timestamp(value)
    if parsed is None:
        return None
    fraction = value[19:].lstrip(".").split("Z")[0].split("+")[0].split("-")[0]
    return parsed, fraction.ljust(9, "0")[6:]


def _reported_state(row):
    status = _object(row.get("status"))
    if status.get("state") in ("active", "suppressed", "unprocessed"):
        return {"status": status["state"], "silenced": bool(status.get("silencedBy")),
                "inhibited": bool(status.get("inhibitedBy"))}
    return {"status": "unknown", "error": "missing occurrence state"}


def _alert_state(alert):
    result = {"observedAt": _now(), "status": "unknown"}
    labels = _object(alert.get("labels"))
    alertname = labels.get("alertname")
    arr_app = queue_alert_app(labels)
    started = _instant(alert.get("startsAt"))
    if not _valid(IDENTIFIER, alertname) or not _valid(FINGERPRINT, alert.get("fingerprint")) or started is None:
        return {**result, "error": "invalid alert identity"}
    query = urlencode({"filter": f'alertname="{alertname}"', "active": "true", "silenced": "true",
                       "inhibited": "true", "unprocessed": "true"})
    conn = http.client.HTTPConnection(ALERTMANAGER, 9093, timeout=TIMEOUT)
    try:
        rows = _get_json(conn, "/api/v2/alerts?" + query)
    except EvidenceUnavailable as error:
        return {**result, "error": str(error)}
    if not isinstance(rows, list) or len(rows) > MAX_ALERTS:
        return {**result, "error": "invalid or oversized Alertmanager result"}
    precision_mismatch = False
    arr_matches = []
    newest = None
    newer_row = None
    for row in rows:
        if not isinstance(row, dict) or not _valid(FINGERPRINT, row.get("fingerprint")):
            return {**result, "error": "invalid Alertmanager occurrence"}
        if row["fingerprint"] != alert["fingerprint"]:
            continue
        actual_start = _instant(row.get("startsAt"))
        if not actual_start:
            return {**result, "error": "missing occurrence start time"}
        current_labels = _object(row.get("labels"))
        if current_labels.get("alertname") != alertname or (arr_app and queue_alert_app(current_labels) != arr_app):
            continue
        if actual_start == started:
            return {**result, **_reported_state(row)}
        # Alertmanager's HTTP API can render its time to milliseconds, while
        # the original webhook supplies nanoseconds. Avoid claiming it cleared.
        if (actual_start[0].replace(microsecond=actual_start[0].microsecond // 1000 * 1000)
                == started[0].replace(microsecond=started[0].microsecond // 1000 * 1000)):
            precision_mismatch = True
            if arr_app and row["startsAt"][19:].startswith("."):
                fractional_part = row["startsAt"][20:].split("Z")[0].split("+")[0].split("-")[0]
                if len(fractional_part) <= 3:
                    arr_matches.append(row)
        elif actual_start > started and (newest is None or actual_start > newest):
            newest = actual_start
            newer_row = row
    if newer_row is not None:
        result["newerOccurrence"] = {"startsAt": newer_row["startsAt"], **_reported_state(newer_row)}
    if precision_mismatch:
        # Arr only needs the current state of this exact alert in addition to a
        # fresh receipt. A unique millisecond representation can supply that
        # state without claiming a previous occurrence recovered.
        if len(arr_matches) == 1 and newer_row is None:
            return {**result, **_reported_state(arr_matches[0]), "startPrecision": "milliseconds"}
        return {**result, "error": "fingerprint matched but occurrence start precision differs"}
    return {**result, "status": "not listed", "interpretation": "Absence does not establish workload recovery."}


def _broker_endpoints():
    """Read a bounded sample of the configured broker's MQTT port and pod refs."""
    query = urlencode({"labelSelector": "kubernetes.io/service-name=mosquitto", "limit": SLICE_LIMIT})
    page = _kubernetes_get("/apis/discovery.k8s.io/v1/namespaces/default/endpointslices?" + query)
    if not isinstance(page.get("items"), list):
        raise EvidenceUnavailable("invalid EndpointSlice list")
    counts = {"ready": 0, "notReady": 0, "unknown": 0}
    partial = bool(_object(page.get("metadata")).get("continue")) or len(page["items"]) > SLICE_LIMIT
    pods = []
    for item in page["items"][:SLICE_LIMIT]:
        item = _object(item)
        meta = _object(item.get("metadata"))
        if (meta.get("namespace") != "default" or
                _object(meta.get("labels")).get("kubernetes.io/service-name") != "mosquitto"):
            raise EvidenceUnavailable("unexpected EndpointSlice identity")
        ports, endpoints = item.get("ports"), item.get("endpoints")
        if not isinstance(ports, list) or not isinstance(endpoints, list):
            raise EvidenceUnavailable("invalid EndpointSlice")
        if not any(_object(p).get("port") == 1883 and p.get("protocol", "TCP") == "TCP" for p in ports):
            continue
        partial |= len(endpoints) > ENDPOINT_LIMIT
        for endpoint in endpoints[:ENDPOINT_LIMIT]:
            endpoint = _object(endpoint)
            ready = _object(endpoint.get("conditions")).get("ready")
            readiness = "unknown"
            if isinstance(ready, bool):
                readiness = "ready" if ready else "notReady"
            counts[readiness] += 1
            ref = _object(endpoint.get("targetRef"))
            if ref.get("kind") == "Pod" and ref.get("namespace", "default") == "default" and _name(ref.get("name")):
                source = {"namespace": "default", "pod": ref["name"]}
                if source not in pods:
                    pods.append(source)
    return {"mqttEndpointEntries": counts, "partial": partial}, pods


def _broker(alert):
    result = {"observedAt": _now(), "service": "default/mosquitto", "port": 1883,
              "scope": "Current Kubernetes endpoint readiness. Historical broker connectivity remains unverified."}
    try:
        result["endpoints"], pods = _broker_endpoints()
    except EvidenceUnavailable as error:
        result["endpoints"], pods = {"error": str(error)}, []
    scoped = {"labels": {"app": "mosquitto", "namespace": "default"}, "startsAt": alert.get("startsAt")}
    result["pods"] = collect_kubernetes(scoped, pods)
    return result


def collect_investigation(alert, *, arr_revisions=None):
    state = _alert_state(alert)
    labels = alert["labels"]
    if labels.get("alertname") in ALERT_APPS:
        return {
            "alertmanager": state,
            "arrReview": collect_arr_review(labels, alert["startsAt"], state, arr_revisions),
        }

    if labels.get("alertname") in MONITOR_ALERTS and labels.get("cluster") in (None, "rook-ceph"):
        return {
            "alertmanager": state,
            "cephMonitors": collect_ceph_monitors(alert),
            "talosUpgrade": collect_talos_upgrade(),
        }

    logs = collect_logs(alert)
    kube = collect_kubernetes(alert, logs["sources"])
    result = {"alertmanager": state, "logs": logs, "kubernetes": kube}
    # Consult the originating rule when either log or Kubernetes evidence
    # is missing. A healthy pod now cannot explain a historical alert on its own.
    has_kube_state = any(_object(resource.get("status")) for resource in kube["resources"])
    if not logs["hasIncidentMatches"] or not has_kube_state:
        result["ruleEvaluation"] = collect_metrics(alert)
    if labels.get("app") and MQTT_CLIENTS.get(labels.get("alertname")) == labels["app"]:
        result["mqttBroker"] = _broker(alert)
    if labels.get("node") or any(resource.get("node") for resource in kube["resources"]):
        result["talosUpgrade"] = collect_talos_upgrade()
    return result
