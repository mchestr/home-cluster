# Kubernetes workload readiness

## `KubePodNotReady`

1. Match the pod to `namespace` and `pod` in the alert.
2. Check the pod phase and its `Ready` and `PodScheduled` conditions in `kubernetes.resources`.
3. Check container readiness, restart counts, and waiting or termination reasons.
4. Match warning reasons, warning times, and incident log evidence to that pod.

## Deployment alerts

Use these checks for `KubeDeploymentRolloutStuck` and `KubeDeploymentReplicasMismatch`.

1. Match the Deployment to `namespace` and `deployment` in the alert.
2. Check the controller's `Progressing`, `Available`, and `ReplicaFailure` conditions and their reasons.
3. Compare `desiredReplicas` with `availableReplicas` when the evidence includes both counts.
4. Report zero available replicas when the evidence gives an available count of zero.
5. Report the available count as unknown when the read fails or the evidence omits `availableReplicas`.
6. Report the controller's state as unknown when only the target count in `desiredReplicas` is available.
7. Use `trace_kubernetes_resource` on that Deployment when its Flux owner or source is unclear.

## Evidence for the brief

1. Report current state at `kubernetes.observedAt` and cite separate evidence from the incident.
2. State the next read-only check when the evidence leaves the cause unclear.

[Pod troubleshooting](https://github.com/mchestr/home-cluster/blob/main/docs/src/notes/troubleshooting.md#pods-not-starting)
