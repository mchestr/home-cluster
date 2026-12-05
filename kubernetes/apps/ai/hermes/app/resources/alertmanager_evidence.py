"""Collect bounded, read-only alert evidence for the Hermes triage job."""

import http.client
import json
import re
import signal
import ssl
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode


ALERTMANAGER = "alertmanager-operated.observability.svc.cluster.local"
KUBERNETES = "kubernetes.default.svc"
SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
TIMEOUT = 4
MAX_BYTES = 1024 * 1024
SEVERITY_ORDER = {"critical": 0, "error": 1, "warning": 2}
IGNORED_ALERTS = {"InfoInhibitor", "Watchdog", "LogPipelineWatchdog"}

DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DNS_NAME = re.compile(rf"{DNS_LABEL}(?:\.{DNS_LABEL})*")
NAMESPACE = re.compile(DNS_LABEL)
IDENTIFIER = re.compile(r"[a-zA-Z_][a-zA-Z0-9_.:-]{0,127}")
REASON = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,79}")
FINGERPRINT = re.compile(r"[a-f0-9]{16}")
UID = re.compile(r"[a-zA-Z0-9-]{1,128}")
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)")
NAME_LABELS = (
    "namespace", "exported_namespace", "obj_namespace", "app", "name", "obj_name", "pod", "node", "container",
    "deployment", "statefulset", "daemonset", "replicaset", "job_name", "persistentvolumeclaim", "service",
)
STATUS_COUNTS = ("replicas", "readyReplicas", "availableReplicas", "unavailableReplicas", "active", "succeeded", "failed")
CONDITIONS = {
    "Available", "Bound", "Complete", "ContainersReady", "Degraded", "DiskPressure", "Failed", "FailureTarget",
    "Initialized", "MemoryPressure", "NetworkUnavailable", "PIDPressure", "PodReadyToStartContainers",
    "PodScheduled", "Progressing", "Ready", "Reconciling", "ReplicaFailure", "Resizing", "Stalled",
    "Suspended", "Synchronizing",
}

NAMESPACED_RESOURCES = {
    "Pod": ("/api/v1", "pods"),
    "PersistentVolumeClaim": ("/api/v1", "persistentvolumeclaims"),
    "Deployment": ("/apis/apps/v1", "deployments"),
    "StatefulSet": ("/apis/apps/v1", "statefulsets"),
    "DaemonSet": ("/apis/apps/v1", "daemonsets"),
    "ReplicaSet": ("/apis/apps/v1", "replicasets"),
    "Job": ("/apis/batch/v1", "jobs"),
    "ExternalSecret": ("/apis/external-secrets.io/v1", "externalsecrets"),
    "FluxInstance": ("/apis/fluxcd.controlplane.io/v1", "fluxinstances"),
    "HelmRelease": ("/apis/helm.toolkit.fluxcd.io/v2", "helmreleases"),
    "Kustomization": ("/apis/kustomize.toolkit.fluxcd.io/v1", "kustomizations"),
    "GitRepository": ("/apis/source.toolkit.fluxcd.io/v1", "gitrepositories"),
    "HelmRepository": ("/apis/source.toolkit.fluxcd.io/v1", "helmrepositories"),
    "OCIRepository": ("/apis/source.toolkit.fluxcd.io/v1", "ocirepositories"),
    "ReplicationSource": ("/apis/volsync.backube/v1alpha1", "replicationsources"),
    "ReplicationDestination": ("/apis/volsync.backube/v1alpha1", "replicationdestinations"),
    "CephCluster": ("/apis/ceph.rook.io/v1", "cephclusters"),
}
CLUSTER_RESOURCES = {
    "Node": "/api/v1/nodes",
    "ClusterSecretStore": "/apis/external-secrets.io/v1/clustersecretstores",
}
ALERT_KINDS = {
    "ClusterSecretStoreNotReady": "ClusterSecretStore",
    "ExternalSecretNotReady": "ExternalSecret",
    "FluxInstanceNotReady": "FluxInstance",
}
RESOURCE_LABELS = (
    ("pod", "Pod"), ("persistentvolumeclaim", "PersistentVolumeClaim"), ("deployment", "Deployment"),
    ("statefulset", "StatefulSet"), ("daemonset", "DaemonSet"), ("replicaset", "ReplicaSet"),
    ("job_name", "Job"), ("node", "Node"),
)


class EvidenceUnavailable(RuntimeError):
    """The source did not provide a usable response."""


def _request_timed_out(_signal, _frame):
    raise EvidenceUnavailable("request timed out")


def _get_json(connection, path, headers=None):
    """Read a single JSON response without redirects or proxy settings."""
    # The collector runs in the main thread of a dedicated Linux cron subprocess.
    # The socket timeout alone lets a slow stream of headers postpone the deadline.
    previous_handler = signal.signal(signal.SIGALRM, _request_timed_out)
    try:
        signal.setitimer(signal.ITIMER_REAL, TIMEOUT)
        connection.request("GET", path, headers={"Accept": "application/json", **(headers or {})})
        with connection.getresponse() as response:
            if response.status != 200:
                raise EvidenceUnavailable(f"HTTP {response.status}")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise EvidenceUnavailable("response too large")
            return json.loads(body)
    except TimeoutError:
        raise EvidenceUnavailable("request timed out") from None
    except (OSError, http.client.HTTPException):
        raise EvidenceUnavailable("connection failed") from None
    except (ValueError, RecursionError):
        raise EvidenceUnavailable("invalid JSON") from None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        connection.close()


def _object(value):
    return value if isinstance(value, dict) else {}


def _array(value):
    return value if isinstance(value, list) else []


def _valid(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _name(value):
    return isinstance(value, str) and len(value) <= 253 and _valid(DNS_NAME, value)


def _timestamp(value):
    if _valid(TIMESTAMP, value):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return None


def collect_alerts(*, include_suppressed=False):
    """Return firing alerts, optionally including suppressed alerts for history."""
    include = "true" if include_suppressed else "false"
    params = urlencode({
        "active": "true", "inhibited": include, "silenced": include, "unprocessed": "false",
        "filter": f'severity=~"{"|".join(SEVERITY_ORDER)}"',
    })
    try:
        response = _get_json(http.client.HTTPConnection(ALERTMANAGER, 9093, timeout=TIMEOUT),
            f"/api/v2/alerts?{params}")
    except EvidenceUnavailable as error:
        raise EvidenceUnavailable(f"Alertmanager: {error}") from None
    if not isinstance(response, list):
        raise EvidenceUnavailable("Alertmanager: expected an alert list")

    alerts = []
    for item in map(_object, response):
        status = _object(item.get("status"))
        state = status.get("state")
        labels = _object(item.get("labels"))
        severity, alertname = labels.get("severity"), labels.get("alertname")
        fingerprint, starts_at = item.get("fingerprint"), item.get("startsAt")
        start = _timestamp(starts_at)
        if (state not in ("active", "suppressed")
                or not isinstance(severity, str) or severity not in SEVERITY_ORDER
                or not _valid(IDENTIFIER, alertname) or alertname in IGNORED_ALERTS
                or not _valid(FINGERPRINT, fingerprint) or start is None):
            continue
        safe_labels = {"alertname": alertname, "severity": severity}
        safe_labels.update({key: labels[key] for key in NAME_LABELS if _name(labels.get(key))})
        for key in ("cluster", "group", "job", "kind", "name", "reason"):
            if _valid(IDENTIFIER, labels.get(key)):
                safe_labels[key] = labels[key]
        if labels.get("role") in ("source", "destination"):
            safe_labels["role"] = labels["role"]
        reportable = state == "active" and not (status.get("inhibitedBy") or status.get("silencedBy"))
        if reportable or include_suppressed:
            alerts.append((SEVERITY_ORDER[severity], start, fingerprint,
                {"fingerprint": fingerprint, "startsAt": starts_at, "labels": safe_labels, "reportable": reportable}))
    return [row[3] for row in sorted(alerts, key=lambda row: row[:3])]


def _target(labels):
    namespace = labels.get("exported_namespace") or labels.get("namespace")
    alertname = labels.get("alertname")
    alertname = alertname if isinstance(alertname, str) else ""
    kind, name = ALERT_KINDS.get(alertname, labels.get("kind")), labels.get("name")
    if alertname == "VolSyncVolumeOutOfSync":
        role = labels.get("role")
        if role not in ("source", "destination"):
            return None
        kind = "ReplicationSource" if role == "source" else "ReplicationDestination"
        namespace, name = labels.get("obj_namespace"), labels.get("obj_name")
    if not kind or not name:
        kind, name = next(((kind, labels[key]) for key, kind in RESOURCE_LABELS if _name(labels.get(key))), (None, None))
    if not _name(name) or not isinstance(kind, str):
        return None
    if kind in CLUSTER_RESOURCES:
        return kind, None, name, f"{CLUSTER_RESOURCES[kind]}/{name}"
    if kind not in NAMESPACED_RESOURCES or not _valid(NAMESPACE, namespace):
        return None
    base, resource = NAMESPACED_RESOURCES[kind]
    return kind, namespace, name, f"{base}/namespaces/{namespace}/{resource}/{name}"


def _kubernetes_get(path):
    try:
        context = ssl.create_default_context(cafile=str(SERVICE_ACCOUNT / "ca.crt"))
        token = (SERVICE_ACCOUNT / "token").read_text().strip()
    except (OSError, ValueError):
        raise EvidenceUnavailable("service account unavailable") from None
    if not token:
        raise EvidenceUnavailable("service account unavailable")
    connection = http.client.HTTPSConnection(KUBERNETES, timeout=TIMEOUT, context=context)
    response = _get_json(connection, path, {"Authorization": f"Bearer {token}"})
    if not isinstance(response, dict):
        raise EvidenceUnavailable("expected a Kubernetes object")
    return response


def _condition(condition):
    kind, value = condition.get("type"), condition.get("status")
    if not isinstance(kind, str) or kind not in CONDITIONS or value not in ("True", "False", "Unknown"):
        return None
    result = {"type": kind, "status": value}
    if _valid(REASON, condition.get("reason")):
        result["reason"] = condition["reason"]
    return result


def _status_summary(status):
    summary = {key: status[key] for key in ("phase", "reason") if _valid(REASON, status.get(key))}
    for key in STATUS_COUNTS:
        if type(value := status.get(key)) is int and 0 <= value <= 1000000:
            summary[key] = value
    conditions = [value for item in _array(status.get("conditions"))[:20]
                  if (value := _condition(_object(item))) is not None]
    if conditions:
        summary["conditions"] = conditions
    containers = []
    for item in map(_object, _array(status.get("containerStatuses"))[:6]):
        if not _name(item.get("name")):
            continue
        container = {"name": item["name"]}
        if isinstance(item.get("ready"), bool):
            container["ready"] = item["ready"]
        if type(count := item.get("restartCount")) is int and 0 <= count <= 1000000:
            container["restartCount"] = count
        for key, state, stage in (("waitingReason", "state", "waiting"), ("terminatedReason", "state", "terminated"),
                                  ("lastTerminatedReason", "lastState", "terminated")):
            reason = _object(_object(item.get(state)).get(stage)).get("reason")
            if _valid(REASON, reason):
                container[key] = reason
        containers.append(container)
    if containers:
        summary["containers"] = containers
    health = _object(status.get("ceph")).get("health")
    if health in ("HEALTH_OK", "HEALTH_WARN", "HEALTH_ERR"):
        summary["cephHealth"] = health
    return summary


def _event_summary(kind, namespace, name, uid):
    selector = f"involvedObject.kind={kind},involvedObject.name={name},involvedObject.uid={uid},type=Warning"
    base = f"/api/v1/namespaces/{namespace}" if namespace else "/api/v1"
    response = _kubernetes_get(f"{base}/events?{urlencode({'fieldSelector': selector, 'limit': 20})}")
    if not isinstance(response.get("items"), list):
        raise EvidenceUnavailable("expected an event list")
    events = []
    for item in map(_object, response["items"][:20]):
        reference = _object(item.get("involvedObject"))
        reason = item.get("reason")
        if (item.get("type") != "Warning" or reference.get("kind") != kind or reference.get("name") != name
                or reference.get("uid") != uid
                or not _valid(REASON, reason)):
            continue
        event = {"reason": reason}
        series = _object(item.get("series"))
        timestamp = series.get("lastObservedTime") or item.get("lastTimestamp") or item.get("eventTime")
        if _timestamp(timestamp):
            event["lastSeen"] = timestamp
        count = series.get("count") or item.get("count")
        if type(count) is int and 0 < count <= 1000000:
            event["count"] = count
        events.append(event)
    events.sort(key=lambda event: event.get("lastSeen", ""), reverse=True)
    return {"warnings": events[:5], "partial": bool(_object(response.get("metadata")).get("continue"))}


def collect_evidence(alert):
    """Read status and warnings for the known object named by safe alert labels."""
    target = _target(_object(alert.get("labels")))
    if target is None:
        return {"status": "no supported resource could be identified"}
    kind, namespace, name, path = target
    result = {"resource": {"kind": kind, "namespace": namespace, "name": name}}
    try:
        resource = _kubernetes_get(path)
    except EvidenceUnavailable as error:
        result["status"] = str(error)
        return result
    result["status"] = _status_summary(_object(resource.get("status")))
    uid = _object(resource.get("metadata")).get("uid")
    if not _valid(UID, uid):
        result["events"] = "resource UID unavailable"
        return result
    try:
        result["events"] = _event_summary(kind, namespace, name, uid)
    except EvidenceUnavailable as error:
        result["events"] = str(error)
    return result
