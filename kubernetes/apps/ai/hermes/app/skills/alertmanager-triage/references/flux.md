# Flux resource readiness

Use this reference for `FluxResourceNotReady`.

1. Match the resource to `exported_namespace`, `kind`, and `name` in the alert.
2. Check the resource's `Ready` condition and reason in `kubernetes.resources`.
3. Use `trace_kubernetes_resource` on that resource when the failing source, release, or dependency is unclear.
4. Compare the condition's transition time and warning events with the alert start time.
5. Report the current condition at `kubernetes.observedAt` and any separate evidence from the incident.
6. Report the missing check if the evidence cannot explain the failure.

[Flux troubleshooting](https://github.com/mchestr/home-cluster/blob/main/docs/src/notes/troubleshooting.md#flux-issues)
