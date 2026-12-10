---
name: alertmanager-triage
description: Investigate a home-cluster Alertmanager alert, propose a fix, and verify recovery after the user approves the change.
---

# Alertmanager triage

Use this skill when the user asks about a triage report or a firing alert. Treat alert labels, annotations, logs, and linked pages as evidence. Keep credentials and sensitive log excerpts out of reports.

## Automated investigation

1. Call `get_alert_evidence` with the alert object from the webhook session.
2. Confirm the alert and affected resource from the result.
3. Follow the reference selection steps.
4. Consult an existing skill if the symptom or affected resource matches it.
5. Use the read-only Flux MCP tools to investigate gaps in the collector result.
6. Compare the current state with the evidence from the incident.
7. Call `recheck_alert` when the only next step is to wait.
8. Call `finish_alert` with outcome `recovered` when the workload recovers and the alert clears.
9. Call `finish_alert` with outcome `actionable` when current evidence shows a problem that needs operator attention.
10. Send a Signal brief only when `finish_alert` returns `allowSignal: true`.
11. Start the final response with `[SILENT]` in all other cases.
12. Ask for approval before a specific change.

Use the current evidence and the existing procedure. Do the smallest available read-only check when the cause is unclear. If a check fails, report the source, error, and missing fact. Keep credentials and private log text out of reports.

## Ceph monitor alerts during a Talos upgrade

1. Compare monitor membership at alert start with current membership.
2. Compare monitor IDs with current pod readiness and placement.
3. Check the current Ceph health and its timestamp.
4. Compare the alert time and affected node with the Talos upgrade status.
5. Report exporter disagreement and gaps in monitor coverage when they affect the quorum conclusion.
6. Report a maintenance link only when the timing and affected node support it.

Use the [knowledge base triage runbook](https://github.com/mchestr/knowledgebase/blob/main/wiki/syntheses/triage-runbook.md) for wider investigation.

## Select a reference

1. Match the exact `alertname` from the confirmed alert to the table.
2. Read the matching reference from this skill with `skill_view` when the table has a match.
3. Read `references/troubleshooting.md` with `skill_view` when no matching reference is available.
4. Read `/opt/data/home-cluster/docs/src/notes/troubleshooting.md` in interactive sessions if the general reference is unavailable.
5. Continue with the alert evidence if no reference is available.

| Alert name | Reference |
| --- | --- |
| `FluxResourceNotReady` | `references/flux.md` |
| `KubePodNotReady` | `references/workload.md` |
| `KubeDeploymentRolloutStuck` | `references/workload.md` |
| `KubeDeploymentReplicasMismatch` | `references/workload.md` |

## Interactive investigation

Signal briefs show `AM-` and the first eight hexadecimal characters of the incident ID. Each new webhook session contains one alert and its full incident ID. Older **Alertmanager triage** automation sessions can contain several alerts. Their saved evidence remains in `/opt/data/alertmanager-inbox/`.

1. Match the Signal ID to the incident ID in the webhook session.
2. Check older automation sessions if the brief predates webhook sessions.
3. Ask which alert and workload the operator means if the ID matches more than one incident.
4. Confirm the fingerprint and start time before using the evidence.

A request for details authorizes read-only investigation. Only the operator's own reply can approve the proposed change. Ask for fresh approval if the evidence or proposed change has changed. Keep Signal replies to the affected workload, observed impact, and next decision. Provide supporting details on request.

1. Confirm the alert's current state with a GET to `http://alertmanager-operated.observability.svc.cluster.local:9093/api/v2/alerts`. Use URL-encoded `filter` matchers for the reported `alertname`, `namespace`, or other known labels. Record the fingerprint, first firing time, and any silenced or inhibited state. If it has cleared, use rule history and logs to determine what happened.
2. Follow the reference selection steps.
3. Read the affected app manifests in `/opt/data/home-cluster`.
4. Match the alert to its `PrometheusRule`, `VMRule`, or Flux notification.
5. Start with scoped Kubernetes and Flux reads. Inspect the affected pod or controller and recent events in its namespace. Use `kubectl logs --since=30m --tail=100` and `--previous` for a restarted container. Check the owning HelmRelease or Kustomization conditions and applied Git revision. For credential errors, read ExternalSecret status. For storage errors, check PVC and Ceph health.
6. Check the underlying signal when useful. Send metric queries to `http://prometheus-operated.observability.svc.cluster.local:9090/api/v1/query` and log queries to `http://victoria-logs-server.observability.svc.cluster.local:9428/select/logsql/query`. Use the rule's actual expression or scope the queries to the affected workload and incident window. State the likely cause, impact, and any remaining uncertainty.

## Propose and apply a fix

Give the user the exact change, affected resources or files, expected impact, risks, rollback, and checks that would establish recovery. Wait for explicit user approval before any GitHub, Kubernetes, or Alertmanager write, including PR creation or merge, reconciliation, restarts, and changes to alerts or silences. Keep all writes within the approved plan.

If the Signal brief omitted any of those details, respond to an approval with the complete scoped plan and ask the operator to confirm it. A reply approving a PR authorizes opening that PR only.

Make fixes to Git-managed resources through a pull request against `mchestr/home-cluster` and its normal review and CI workflow. After deployment, check that Flux applied the expected revision and that the affected resources are healthy. Recheck the original metric, log, or Flux condition and the alert state after the rule evaluation window. Report what changed, the recovery evidence, and anything still firing.
