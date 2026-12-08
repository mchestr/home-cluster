# Flux resource readiness

Use this reference for `FluxResourceNotReady`.

1. Match the resource to `exported_namespace`, `kind`, and `name` in the alert.
2. Check the resource's `Ready` condition and reason in `kubernetes.resources`.
3. Use `trace_kubernetes_resource` when the resource's GitOps owner or source is unclear.
4. Read the resource's `spec.dependsOn` in an interactive session when the condition points to a dependency.
5. Check the named dependency's `Ready` condition in its specified namespace or the resource's namespace by default.
6. Report missing dependency evidence when you cannot check the named dependency.
7. Compare the condition's transition time and warning events with the alert start time.
8. Report the current condition at `kubernetes.observedAt` and any separate evidence from the incident.
9. Report the missing check if the evidence cannot explain the failure.

[Flux troubleshooting](https://github.com/mchestr/home-cluster/blob/main/docs/src/notes/troubleshooting.md#flux-issues)
