# Kubernetes workload readiness

## `KubePodNotReady`

1. Match the pod to `namespace` and `pod` in the alert.
2. Check pod scheduling, container readiness, restart counts, and warning reasons in `kubernetes.resources`.
3. Match warning times and incident log evidence to that pod.

## Deployment alerts

Use these checks for `KubeDeploymentRolloutStuck` and `KubeDeploymentReplicasMismatch`.

1. Match the Deployment to `namespace` and `deployment` in the alert.
2. Check the `Progressing`, `Available`, and `ReplicaFailure` conditions and their reasons.
3. Compare `desiredReplicas` with `availableReplicas` when the evidence includes both counts.
4. Use `trace_kubernetes_resource` on that Deployment when its Flux owner or source is unclear.

## Evidence for the brief

1. Report current state at `kubernetes.observedAt` and cite separate evidence from the incident.
2. State the next read-only check when the evidence leaves the cause unclear.

[Pod troubleshooting](https://github.com/mchestr/home-cluster/blob/main/docs/src/notes/troubleshooting.md#pods-not-starting)
