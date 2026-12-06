"""Read aggregate VictoriaLogs evidence for the incident window and recent activity.

MQTT predicates match the managed VMRules. Other workloads use diagnostic
phrases, which may overlap and cannot identify a root cause alone. Counts cover
the returned time windows, not necessarily one vmalert evaluation. Absence of
a connection message (debug level in Frigate) does not establish an outage.
"""
import http.client
import json
import re
import signal
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from alertmanager_evidence import EvidenceUnavailable, NAMESPACE, _name, _request_timed_out, _timestamp, _valid

HOST = "victoria-logs-server.observability.svc.cluster.local"
SECONDS = 2
MAX_BYTES = 16 * 1024
POD_LIMIT = 4
FRIGATE = {"mqttDisconnected": '"MQTT disconnected"', "mqttConnectFailed": '"Unable to connect to MQTT server"'}
MQTT_RULES = {
    ("FrigateMQTTUnreachable", "frigate"): FRIGATE,
    ("ZigbeeMQTTUnreachable", "zigbee2mqtt"): {"mqttNotConnected": '"Not connected to MQTT server"'},
    ("zWaveMQTTUnreachable", "zwave-js-ui"): {"mqttClientError": '"Mqtt client error"'},
}
# Fixed Frigate/s6 lifecycle messages. A supervisor stopping another service is unrelated.
FRIGATE_MARKERS = {
    "lastConnected": '"MQTT connected"',
    "lastStopRequested": '"service frigate: stopping"',
    "lastCleanExit": '"Frigate exited with code 0"',
    "lastServiceStopped": '"service frigate successfully stopped"',
    "lastStartRequested": '"service frigate: starting"',
}
GENERIC = {
    "networkErrors": '"connection refused" or "no route to host" or "i/o timeout" or "connection reset by peer"',
    "memoryErrors": '"out of memory" or "OOMKilled"',
    "accessErrors": '"permission denied" or "unauthorized"',
    "errorMessages": '"error" or "fatal"',
}


def _scope(labels):
    app, pod = labels.get("app"), labels.get("pod")
    ns = labels.get("exported_namespace") or labels.get("namespace")
    if isinstance(app, str) and isinstance(labels.get("alertname"), str):
        rule = MQTT_RULES.get((labels["alertname"], app))
        if rule:
            return f'{{app="{app}"}}', rule
    if ns is not None and not _valid(NAMESPACE, ns):
        return None
    selector = [f'k_namespace_name="{ns}"'] if ns else []
    if ns and _name(pod):
        selector.append(f'k_pod_name="{pod}"')
    elif _name(app):
        selector.append(f'app="{app}"')
    else:
        return None
    return "{" + ",".join(selector) + "}", GENERIC


def _query(selector, predicates):
    match = " or ".join(predicates.values())
    search = match
    stats = [f"count() if ({match}) matches", f"min(_time) if ({match}) firstMatch",
             f"max(_time) if ({match}) lastMatch"]
    stats.extend(f"count() if ({phrase}) {key}" for key, phrase in predicates.items())
    if predicates is FRIGATE:
        search += " or " + " or ".join(FRIGATE_MARKERS.values())
        stats.extend(f"max(_time) if ({phrase}) {key}" for key, phrase in FRIGATE_MARKERS.items())
        stats.extend(f"count() if ({FRIGATE_MARKERS[key]}) {count}"
                     for key, count in (("lastStopRequested", "stops"), ("lastCleanExit", "cleanExits")))
    return (f"{selector} ({search}) | stats by (k_namespace_name,k_pod_name) "
            + ", ".join(stats) + f" | sort by (matches desc,k_namespace_name,k_pod_name) limit {POD_LIMIT + 1}")


def _read(query, start, end):
    params = urlencode({"query": query, "start": start.isoformat(), "end": end.isoformat(), "timeout": f"{SECONDS}s"})
    conn = http.client.HTTPConnection(HOST, 9428, timeout=SECONDS)
    previous = signal.signal(signal.SIGALRM, _request_timed_out)
    try:
        signal.setitimer(signal.ITIMER_REAL, SECONDS)
        conn.request("GET", "/select/logsql/query?" + params)
        with conn.getresponse() as response:
            if response.status != 200:
                raise EvidenceUnavailable(f"HTTP {response.status}")
            body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise EvidenceUnavailable("log aggregates exceeded byte limit")
        lines = body.splitlines()
        if len(lines) > POD_LIMIT + 1:
            raise EvidenceUnavailable("too many log aggregates")
        return [json.loads(line) for line in lines]
    except (ValueError, RecursionError):
        raise EvidenceUnavailable("invalid log aggregates") from None
    except (OSError, http.client.HTTPException):
        raise EvidenceUnavailable("log service unavailable") from None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        conn.close()


def _count(row, key):
    count = row.get(key)
    if not isinstance(count, str) or not re.fullmatch(r"[0-9]{1,16}", count):
        raise EvidenceUnavailable("invalid log count")
    return int(count)


def _observation(row, predicates, start, end):
    if not isinstance(row, dict) or not _valid(NAMESPACE, row.get("k_namespace_name")) or not _name(row.get("k_pod_name")):
        raise EvidenceUnavailable("invalid log stream identity")
    observed = {"namespace": row["k_namespace_name"], "pod": row["k_pod_name"], "matches": _count(row, "matches")}
    observed["counts"] = {key: n for key in predicates if (n := _count(row, key)) > 0}
    keys = ["firstMatch", "lastMatch"] if observed["matches"] else []
    if predicates is FRIGATE:
        keys.extend(key for key in FRIGATE_MARKERS if row.get(key))
        observed["stops"] = _count(row, "stops")
        observed["cleanExits"] = _count(row, "cleanExits")
    for key in keys:
        ts = _timestamp(row.get(key))
        if ts is None or not start <= ts <= end:
            raise EvidenceUnavailable("invalid log timestamp")
        observed[key] = ts.isoformat()
    return observed


def _shutdown_evidence(observations):
    """Match the entire observed disconnect range to one short, successful shutdown."""
    correlations = []
    for pod in observations:
        if (not pod["matches"] or pod["stops"] != 1 or pod["cleanExits"] != 1
                or pod["counts"].get("mqttDisconnected") != pod["matches"]
                or pod["counts"].get("mqttConnectFailed") or "lastStopRequested" not in pod or "lastCleanExit" not in pod):
            continue
        stop, first, last, exit_time = (datetime.fromisoformat(pod[key]) for key in
                                        ("lastStopRequested", "firstMatch", "lastMatch", "lastCleanExit"))
        if not (stop < first <= last < exit_time and exit_time - stop <= timedelta(minutes=2)):
            continue
        correlation = {"namespace": pod["namespace"], "pod": pod["pod"], "disconnectsDuringCleanShutdown": pod["matches"]}
        for other in observations:
            if other["namespace"] != pod["namespace"] or other["pod"] == pod["pod"] or "lastStartRequested" not in other:
                continue
            started = datetime.fromisoformat(other["lastStartRequested"])
            if exit_time <= started <= exit_time + timedelta(minutes=2):
                correlation.setdefault("otherPodsStartingAfterExit", []).append(other["pod"])
        correlations.append(correlation)
    return correlations


def collect_logs(alert):
    """At most two short GETs per alert. Return only bounded counts, times and resource identities."""
    labels = alert.get("labels")
    scope = _scope(labels) if isinstance(labels, dict) else None
    if scope is None:
        return {"status": "no pod or app log selector", "hasIncidentMatches": False, "sources": []}
    selector, predicates = scope
    query = _query(selector, predicates)
    now = datetime.now(timezone.utc)
    started = _timestamp(alert.get("startsAt"))
    windows = []
    if started and now - timedelta(days=14) <= started <= now:
        # Cover the rule evaluation before startsAt and the next two five-minute evaluations.
        windows.append(("incident", started - timedelta(minutes=10), min(now, started + timedelta(minutes=10))))
    windows.append(("recent", now - timedelta(minutes=5), now))
    result = {"basis": "diagnostic error phrases" if predicates is GENERIC else "MQTT alert rule phrases",
              "hasIncidentMatches": False, "windows": [], "sources": []}
    for kind, start, end in windows:
        window = {"kind": kind, "start": start.isoformat(), "end": end.isoformat()}
        result["windows"].append(window)
        try:
            rows = _read(query, start, end)
            observations = [_observation(row, predicates, start, end) for row in rows[:POD_LIMIT]]
        except EvidenceUnavailable as error:
            window["unavailable"] = str(error)
            continue
        matches = sum(entry["matches"] for entry in observations)
        window.update(matches=matches, streams=observations, partial=len(rows) > POD_LIMIT)
        if kind == "incident" and matches:
            result["hasIncidentMatches"] = True
        if predicates is FRIGATE and (correlations := _shutdown_evidence(observations)):
            window["shutdownEvidence"] = correlations
        for entry in observations:
            source = {"namespace": entry["namespace"], "pod": entry["pod"]}
            if source not in result["sources"] and len(result["sources"]) < POD_LIMIT:
                result["sources"].append(source)
    return result
