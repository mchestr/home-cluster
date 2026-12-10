"""Read Ceph monitor membership and Talos upgrade state for alert triage."""

import http.client
from datetime import datetime, timezone
from urllib.parse import urlencode

from alertmanager_evidence import (
    EvidenceUnavailable, REASON, TIMEOUT, _array, _get_json, _kubernetes_get, _name,
    _object, _status_summary, _timestamp, _valid,
)
from alertmanager_metrics import PROMETHEUS


MONITOR_ALERTS = {"CephMonDown", "CephMonDownQuorumAtRisk"}
MONITOR_METRIC = 'ceph_mon_quorum_status{cluster="rook-ceph",namespace="rook-ceph"}'
POD_LIMIT = 12
SERIES_LIMIT = 32


def _monitor_quorum(at):
    # Keep each exporter's vote so disagreements cannot look like recovery.
    query = urlencode({
        "query": f"{MONITOR_METRIC} and (time() - timestamp({MONITOR_METRIC}) < 90)",
        "time": at,
        "limit": SERIES_LIMIT + 1,
    })
    result = {"evaluatedAt": at}
    try:
        conn = http.client.HTTPConnection(PROMETHEUS, 9090, timeout=TIMEOUT)
        response = _object(_get_json(conn, f"/api/v1/query?{query}"))
        data = _object(response.get("data"))
        series = data.get("result")
        if (response.get("status") != "success" or response.get("warnings")
                or data.get("resultType") != "vector" or not isinstance(series, list)
                or len(series) > SERIES_LIMIT):
            raise EvidenceUnavailable("invalid, partial or oversized Prometheus quorum result")
        votes = {}
        for row in map(_object, series):
            daemon = _object(row.get("metric")).get("ceph_daemon")
            value = _array(row.get("value"))
            if not _name(daemon) or not daemon.startswith("mon.") or len(value) != 2 or value[1] not in ("0", "1"):
                raise EvidenceUnavailable("invalid monitor membership sample")
            votes.setdefault(daemon, set()).add(value[1])
    except EvidenceUnavailable as error:
        return {**result, "error": str(error)}
    states = {"0": "out", "1": "in"}
    return {**result, "status": "samples found" if votes else "no fresh quorum samples",
            "members": {name: states[next(iter(values))] if len(values) == 1 else "exporters disagree"
                        for name, values in sorted(votes.items())}}


def _monitor_pods():
    query = urlencode({"labelSelector": "app=rook-ceph-mon", "limit": POD_LIMIT})
    page = _kubernetes_get(f"/api/v1/namespaces/rook-ceph/pods?{query}")
    items = page.get("items")
    if not isinstance(items, list):
        raise EvidenceUnavailable("expected a monitor pod list")
    pods = []
    for item in map(_object, items[:POD_LIMIT]):
        meta = _object(item.get("metadata"))
        labels = _object(meta.get("labels"))
        name, daemon = meta.get("name"), labels.get("ceph_daemon_id")
        if meta.get("namespace") != "rook-ceph" or labels.get("app") != "rook-ceph-mon" or not _name(name):
            raise EvidenceUnavailable("unexpected monitor pod identity")
        pod = {"name": name, "status": _status_summary(_object(item.get("status")))}
        if _name(daemon):
            pod["monitor"] = f"mon.{daemon}"
        node = _object(item.get("spec")).get("nodeName")
        if _name(node):
            pod["node"] = node
        if _timestamp(meta.get("creationTimestamp")):
            pod["createdAt"] = meta["creationTimestamp"]
        if _timestamp(meta.get("deletionTimestamp")):
            pod["deletingAt"] = meta["deletionTimestamp"]
        pods.append(pod)
    return {"pods": pods, "partial": len(items) > POD_LIMIT or bool(_object(page.get("metadata")).get("continue"))}


def _ceph_cluster():
    resource = _kubernetes_get("/apis/ceph.rook.io/v1/namespaces/rook-ceph/cephclusters/rook-ceph")
    status = _object(resource.get("status"))
    result = _status_summary(status)
    ceph = _object(status.get("ceph"))
    checked = ceph.get("lastChecked")
    if _timestamp(checked):
        result["lastChecked"] = checked
    if result.get("cephHealth") in ("HEALTH_WARN", "HEALTH_ERR"):
        result["healthChecks"] = sorted(
            key for key in _object(ceph.get("details")) if _valid(REASON, key)
        )[:POD_LIMIT]
    count = _object(_object(resource.get("spec")).get("mon")).get("count")
    if type(count) is int and 0 < count <= POD_LIMIT:
        result["configuredMonitors"] = count
    return result


def _talos_upgrade():
    resource = _kubernetes_get("/apis/tuppr.home-operations.com/v1alpha1/talosupgrades/talos")
    status = _object(resource.get("status"))
    result = {}
    for key in ("startedAt", "lastUpdated"):
        if _timestamp(status.get(key)):
            result[key] = status[key]
    if _valid(REASON, status.get("phase")):
        result["phase"] = status["phase"]
    for key in ("currentNodes", "rebootingNodes", "completedNodes", "failedNodes"):
        if isinstance(status.get(key), list):
            names = status[key][:POD_LIMIT]
            if key in ("rebootingNodes", "failedNodes"):
                names = [_object(entry).get("nodeName") for entry in names]
            result[key] = [name for name in names if _name(name)]
    if "currentNodes" not in result and _name(status.get("currentNode")):
        result["currentNodes"] = [status["currentNode"]]
    return result


def collect_talos_upgrade():
    try:
        return _talos_upgrade()
    except EvidenceUnavailable as error:
        return {"error": str(error)}


def collect_ceph_monitors(alert):
    observed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = {
        "observedAt": observed,
        "quorumAtAlertStart": _monitor_quorum(alert["startsAt"]),
        "currentQuorum": _monitor_quorum(observed),
    }
    for key, read in (("monitorPods", _monitor_pods), ("cephCluster", _ceph_cluster)):
        try:
            result[key] = read()
        except EvidenceUnavailable as error:
            result[key] = {"error": str(error)}
    return result
