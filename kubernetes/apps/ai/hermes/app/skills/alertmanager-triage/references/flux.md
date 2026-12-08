# Flux resource readiness

Use this reference for `FluxResourceNotReady`.

1. Match the resource to `exported_namespace`, `kind`, and `name` in the alert.
2. Check the resource's `Ready` condition and reason in `kubernetes.resources`.
3. Use `trace_kubernetes_resource` when the resource's GitOps owner or source is unclear.
4. Read the resource's `spec.dependsOn` in an interactive session when the condition points to a dependency.
5. Read the named dependency in its specified namespace or use the resource's namespace by default.
6. Evaluate the dependency entry's `readyExpr` when set.
7. Check `Ready=True` and matching `status.observedGeneration` and `metadata.generation` when built-in readiness checks apply.
8. Compare `status.lastAppliedRevision` with the artifact revision for the built-in checks on Kustomizations that share a source.
9. Report missing dependency evidence when you cannot check the named dependency.
10. Compare the condition's transition time and warning events with the alert start time.
11. Report the current condition at `kubernetes.observedAt` and any separate evidence from the incident.
12. Report the missing check if the evidence cannot explain the failure.

With `readyExpr`, Flux runs the built-in checks only when `AdditiveCELDependencyCheck` is enabled.

[Flux troubleshooting](https://github.com/mchestr/home-cluster/blob/main/docs/src/notes/troubleshooting.md#flux-issues)
