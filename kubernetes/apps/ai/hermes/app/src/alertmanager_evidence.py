"""Normalize Alertmanager notifications and collect read-only Kubernetes evidence."""

import hashlib
import http.client
import json
import os
import re
import signal
import ssl
import stat
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode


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
NAMESPACE_LABELS = ("namespace", "exported_namespace", "obj_namespace")
NAME_LABELS = (
    "app", "name", "obj_name", "pod", "node", "container", "deployment", "statefulset", "daemonset", "replicaset",
    "job_name", "persistentvolumeclaim", "service",
)
STATUS_COUNTS = ("replicas", "readyReplicas", "availableReplicas", "unavailableReplicas", "desiredNumberScheduled",
                 "numberReady", "numberUnavailable", "active", "succeeded", "failed")
POD_LABELS = ("app.kubernetes.io/instance", "app.kubernetes.io/name", "app")
MAX_PODS = 2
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
    # The collector installs this deadline in its own process.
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


def _instant(value):
    # Keep nanosecond precision when comparing occurrences with different UTC offsets.
    parsed = _timestamp(value)
    if parsed is None:
        return None
    fraction = value[19:].lstrip(".").split("Z")[0].split("+")[0].split("-")[0]
    return parsed, fraction.ljust(9, "0")[6:]


BATCH_ID = re.compile(r"[a-f0-9]{32}")
BATCH_SIZE = 6
MAX_BATCH_BYTES = 64 * 1024


def incident_id(alert, revision=""):
    occurrence = [alert["fingerprint"], alert["startsAt"], revision]
    return hashlib.sha256(json.dumps(occurrence, separators=(",", ":")).encode()).hexdigest()[:32]


def normalize_notifications(payload):
    """Return actionable firing alerts from a grouped Alertmanager webhook."""
    if not isinstance(payload, dict) or not isinstance(payload.get("alerts"), list):
        raise ValueError("expected an Alertmanager notification with an alerts array")

    alerts = []
    for item in map(_object, payload["alerts"]):
        labels = _object(item.get("labels"))
        severity, alertname = labels.get("severity"), labels.get("alertname")
        fingerprint, starts_at = item.get("fingerprint"), item.get("startsAt")
        start = _timestamp(starts_at)
        if (item.get("status") != "firing"
                or not isinstance(severity, str) or severity not in SEVERITY_ORDER
                or not _valid(IDENTIFIER, alertname) or alertname in IGNORED_ALERTS
                or not _valid(FINGERPRINT, fingerprint) or start is None):
            continue
        safe_labels = {"alertname": alertname, "severity": severity}
        safe_labels.update({key: labels[key] for key in NAMESPACE_LABELS if _valid(NAMESPACE, labels.get(key))})
        safe_labels.update({key: labels[key] for key in NAME_LABELS if _name(labels.get(key))})
        for key in ("cluster", "group", "job", "kind", "name", "reason"):
            if _valid(IDENTIFIER, labels.get(key)):
                safe_labels[key] = labels[key]
        if labels.get("role") in ("source", "destination"):
            safe_labels["role"] = labels["role"]
        alerts.append((SEVERITY_ORDER[severity], start, fingerprint,
            {"fingerprint": fingerprint, "startsAt": starts_at, "labels": safe_labels}))
    return [row[3] for row in sorted(alerts, key=lambda row: row[:3])]


def read_batch(inbox, batch_id):
    if not BATCH_ID.fullmatch(batch_id):
        raise ValueError("Invalid alert batch ID")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as files:
        inbox_fd = os.open(inbox, directory_flags)
        files.callback(os.close, inbox_fd)
        batch_fd = os.open(batch_id, directory_flags, dir_fd=inbox_fd)
        files.callback(os.close, batch_fd)
        descriptor = os.open("alerts.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=batch_fd)
        with os.fdopen(descriptor, "rb") as evidence:
            if not stat.S_ISREG(os.fstat(evidence.fileno()).st_mode):
                raise ValueError("Expected a regular alert evidence file")
            body = evidence.read(MAX_BATCH_BYTES + 1)
    return decode_batch(body)


def decode_batch(body):
    if len(body) > MAX_BATCH_BYTES:
        raise ValueError("Alert evidence is too large")
    alerts = json.loads(body)
    if not isinstance(alerts, list) or not 1 <= len(alerts) <= BATCH_SIZE or not all(isinstance(alert, dict) for alert in alerts):
        raise ValueError("Expected a batch of one to six pushed alerts")
    normalized = normalize_notifications({"alerts": [{**alert, "status": "firing"} for alert in alerts]})
    if normalized != alerts:
        raise ValueError("The alert evidence does not match the normalized schema")
    return normalized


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
    if _timestamp(condition.get("lastTransitionTime")):
        result["lastTransitionTime"] = condition["lastTransitionTime"]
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
    statuses = [(item, False) for item in _array(status.get("containerStatuses"))[:6]]
    statuses.extend((item, True) for item in _array(status.get("initContainerStatuses"))[:4])
    for item, init in statuses:
        item = _object(item)
        if not _name(item.get("name")):
            continue
        container = {"name": item["name"]}
        if init:
            container["init"] = True
        if isinstance(item.get("ready"), bool):
            container["ready"] = item["ready"]
        if type(count := item.get("restartCount")) is int and 0 <= count <= 1000000:
            container["restartCount"] = count
        for key, state, stage in (("waitingReason", "state", "waiting"), ("terminatedReason", "state", "terminated"),
                                  ("lastTerminatedReason", "lastState", "terminated")):
            details = _object(_object(item.get(state)).get(stage))
            reason = details.get("reason")
            if _valid(REASON, reason):
                container[key] = reason
            if stage == "terminated" and _timestamp(details.get("finishedAt")):
                container["lastTerminationTime" if state == "lastState" else "terminationTime"] = details["finishedAt"]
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
    events.sort(key=lambda event: (_timestamp(event.get("lastSeen")) or datetime.min.replace(tzinfo=timezone.utc)),
                reverse=True)
    return {"warnings": events[:5], "partial": bool(_object(response.get("metadata")).get("continue"))}


def _controller(metadata):
    for owner in map(_object, _array(metadata.get("ownerReferences"))):
        if owner.get("controller") is True and _valid(REASON, owner.get("kind")) and _name(owner.get("name")):
            return {"kind": owner["kind"], "name": owner["name"]}
    return None


def _resource_evidence(target, resource=None):
    kind, namespace, name, path = target
    result = {"resource": {"kind": kind, "namespace": namespace, "name": name}}
    if resource is None:
        try:
            resource = _kubernetes_get(path)
        except EvidenceUnavailable as error:
            result["status"] = str(error)
            return result
    metadata = _object(resource.get("metadata"))
    status = _object(resource.get("status"))
    result["status"] = _status_summary(status)
    if kind == "Pod" and _name(node := _object(resource.get("spec")).get("nodeName")):
        result["node"] = node
    if kind == "Deployment":
        observed = status.get("observedGeneration")
        current = type(observed) is int and observed > 0 and observed == metadata.get("generation")
        if not current:
            result["status"].pop("availableReplicas", None)
        elif "availableReplicas" not in status:
            # Kubernetes can omit a zero availability count from Deployment status.
            result["status"]["availableReplicas"] = 0
    if kind in ("Deployment", "StatefulSet", "ReplicaSet"):
        desired = _object(resource.get("spec")).get("replicas")
        if type(desired) is int and 0 <= desired <= 1000000:
            result["status"]["desiredReplicas"] = desired
    if controller := _controller(metadata):
        result["controller"] = controller
    if _timestamp(metadata.get("creationTimestamp")):
        result["createdAt"] = metadata["creationTimestamp"]
    uid = metadata.get("uid")
    if not _valid(UID, uid):
        result["events"] = "resource UID unavailable"
        return result
    try:
        result["events"] = _event_summary(kind, namespace, name, uid)
    except EvidenceUnavailable as error:
        result["events"] = str(error)
    return result


def _pod_candidates(app, namespace):
    """Sample exact label matches. Preserve ambiguity across labels and namespaces."""
    base = f"/api/v1/namespaces/{namespace}/pods" if namespace else "/api/v1/pods"
    candidates, partial, errors = {}, False, []
    for key in POD_LABELS:
        query = urlencode({"labelSelector": f"{key}={app}", "limit": MAX_PODS + 1})
        try:
            page = _kubernetes_get(f"{base}?{query}")
            if not isinstance(page.get("items"), list):
                raise EvidenceUnavailable("expected a pod list")
        except EvidenceUnavailable as error:
            errors.append(f"{key}: {error}")
            continue
        partial |= bool(_object(page.get("metadata")).get("continue"))
        for pod in map(_object, page["items"][:MAX_PODS + 1]):
            meta = _object(pod.get("metadata"))
            ns, name = meta.get("namespace"), meta.get("name")
            if (_valid(NAMESPACE, ns) and (not namespace or namespace == ns) and _name(name)
                    and _object(meta.get("labels")).get(key) == app):
                candidates[(ns, name)] = pod
    return dict(sorted(candidates.items())), partial, errors


def _kube_next_check(resources):
    for resource in resources:
        identity = resource["resource"]
        target = "/".join(filter(None, [identity["namespace"], identity["name"]]))
        for container in _object(resource.get("status")).get("containers", []):
            if container.get("restartCount", 0) > 0:
                return f"Check the previous {container['name']} container logs for {target} around the alert time."
            if container.get("ready") is False and not container.get("init"):
                return f"Check the {container['name']} container status and readiness events for {target} around the alert time."
        if isinstance(resource.get("status"), str):
            return f"Check historical logs and events for {identity['kind']} {target} at the alert time."
    return None


def _find_current_candidate(result, app):
    # A log stream outlives its pod. Keep that lookup result and look up current
    # label matches only where the missing pod actually ran. Sample one namespace
    # and one additional candidate (three label selectors and one events request).
    if not _valid(NAMESPACE, app):
        return
    observed = result["resources"]
    missing = [r["resource"]["namespace"] for r in observed if r.get("status") == "HTTP 404"]
    if not missing:
        return
    current = {r["resource"]["namespace"] for r in observed if isinstance(r.get("status"), dict)}
    namespaces = [ns for ns in dict.fromkeys(missing) if ns not in current]
    if not namespaces:
        return
    namespace = namespaces[0]
    pods, partial, errors = _pod_candidates(app, namespace)
    seen = {(r["resource"]["namespace"], r["resource"]["name"]) for r in observed}
    candidates = [(identity, pod) for identity, pod in pods.items() if identity not in seen]
    lookup = {"namespace": namespace, "app": app, "sampledCandidates": min(1, len(candidates)),
              "partial": partial or bool(errors) or len(candidates) > 1 or len(namespaces) > 1}
    result["currentCandidateLookup"] = lookup
    if errors:
        lookup["lookupErrors"] = errors
    for (ns, name), pod in candidates[:1]:
        target = ("Pod", ns, name, f"/api/v1/namespaces/{ns}/pods/{name}")
        candidate = _resource_evidence(target, pod)
        candidate["matchedBy"] = "current app-label candidate; historical pod identity differs"
        observed.append(candidate)


def collect_kubernetes(alert, sources):
    """Join current Kubernetes status to the alert, matching logs, or scoped label lookup."""
    labels = _object(alert.get("labels"))
    result = {"observedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "resources": []}
    named = _target(labels)
    namespace = labels.get("exported_namespace") or labels.get("namespace")
    if named:
        result["matchedBy"] = "alert resource labels"
        result["resources"].append(_resource_evidence(named))
    else:
        pods = {}
        for source in map(_object, _array(sources)[:8]):
            ns, name = source.get("namespace"), source.get("pod")
            if _valid(NAMESPACE, ns) and (not namespace or ns == namespace) and _name(name):
                pods[(ns, name)] = None
        if pods:
            result["matchedBy"] = "matching log sources"
        else:
            app = labels.get("app")
            if not _valid(NAMESPACE, app) or (namespace is not None and not _valid(NAMESPACE, namespace)):
                result["status"] = "no scoped pod or supported resource identified"
                return result
            result["matchedBy"] = f"exact Kubernetes app label matching {app}"
            pods, partial, errors = _pod_candidates(app, namespace)
            if partial:
                result["partial"] = True
            if errors:
                result["lookupErrors"] = errors
            if partial or len(pods) > 1 or errors:
                result["attribution"] = "label lookup is incomplete or ambiguous; sampled pods are candidates"
            if not pods:
                result["status"] = "no matching pod observed"
                return result
        if len(pods) > MAX_PODS:
            result["partial"] = True
        # Log sources arrive in incident-window order, ahead of recent samples.
        for (ns, name), pod in list(pods.items())[:MAX_PODS]:
            target = ("Pod", ns, name, f"/api/v1/namespaces/{ns}/pods/{name}")
            result["resources"].append(_resource_evidence(target, pod))
        if result["matchedBy"] == "matching log sources":
            _find_current_candidate(result, labels.get("app"))
    alert_start = _timestamp(alert.get("startsAt"))
    if alert_start:
        for resource in result["resources"]:
            for event in _object(resource.get("events")).get("warnings", []):
                if seen := _timestamp(event.get("lastSeen")):
                    event["secondsFromAlertStart"] = int((seen - alert_start).total_seconds())
    if check := _kube_next_check(result["resources"]):
        result["nextCheck"] = check
    return result
