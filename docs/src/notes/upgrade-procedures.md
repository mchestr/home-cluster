# Upgrade Procedures

Prepare for automated Talos and Kubernetes upgrades, check their progress, and recover a failed upgrade or Helm release.

## Before You Upgrade

Always a good idea to check things are healthy first. There's no Ceph toolbox pod, so run `ceph` through the `rook-ceph` kubectl plugin:

```bash
kubectl get nodes
kubectl rook-ceph ceph status
```

And maybe take a manual backup of anything critical:

```bash
task volsync:snapshot APP=<app> NS=<ns>
```

## Talos & Kubernetes (tuppr)

Talos and Kubernetes upgrades are automated by [tuppr](https://github.com/home-operations/tuppr). The target versions live in:

- `kubernetes/apps/system-upgrade/tuppr/upgrades/talos.yaml`
- `kubernetes/apps/system-upgrade/tuppr/upgrades/kubernetes.yaml`

Renovate opens PRs to bump them. Merging the PR is the upgrade: tuppr rolls through the nodes one at a time and, before each node, waits for:

- Ceph to be `HEALTH_OK`
- no VolSync backups to be in progress

Talos upgrades power-cycle each node, so expect Ceph to go briefly degraded while a node is down. Watch progress with:

```bash
kubectl get talosupgrade,kubernetesupgrade
kubectl -n system-upgrade get jobs,pods
```

### Things to check first

- **Version compatibility.** Each Talos minor version only supports a range of Kubernetes versions (e.g. Talos 1.13 supports Kubernetes 1.31–1.36; 1.37 needs Talos 1.14). The cluster runs Talos 1.14 and Kubernetes 1.37 (see `tuppr/upgrades/talos.yaml` and `kubernetes.yaml`). Upgrade Talos first, then Kubernetes. The ranges are in Talos's [support matrix](https://docs.siderolabs.com/talos/latest/getting-started/support-matrix).
- **Pending Talos config changes.** Changes to `talos/controlplane.yaml` (including Renovate bumps to the `extraManifests` URLs) are not applied automatically. Apply them before upgrading, because `upgrade-k8s` re-applies each node's own `extraManifests` and fails on stale ones:

  ```bash
  task talos:apply-node NODE=m0   # repeat for m1, m2; dry-run first to see if a reboot is needed
  ```

### Retrying a failed upgrade

When tuppr runs out of retries it marks the upgrade `Failed` and stops. Fix the cause, then reset it:

```bash
kubectl annotate kubernetesupgrade kubernetes tuppr.home-operations.com/reset="$(date)"
kubectl annotate talosupgrade talos tuppr.home-operations.com/reset="$(date)"
```

### Manual upgrades

If tuppr isn't an option, the old manual tasks still work. Do one node at a time and wait for it to rejoin, and for Ceph to be healthy, before moving on:

```bash
task talos:upgrade-node NODE=m0 VERSION=v1.14.3   # version from tuppr/upgrades/talos.yaml
task talos:upgrade-k8s   # version comes from tuppr/upgrades/kubernetes.yaml
```

## Flux and Helm Charts

Renovate opens pull requests for dependency updates. Eligible minor, patch and digest updates can automerge after CI passes.
Most eligible updates must be two days old. GitHub Actions updates must be three days old.
Images and OCI charts outside Docker Hub have no minimum age.

Major updates, `0.x` minor updates, core infrastructure and apps with risky database migrations usually require a manual merge.
Renovate major updates and Grafana dashboard revisions can automerge. The package rules in `.renovaterc.json5` define the exceptions.

Kritika publishes `Kritika / Review` on the current commit. For in-repo Renovate PRs, a completed review must score at least 4/5 to pass. Kritika can carry a score forward for an unchanged patch. It can also report success for skipped reviews, including reviews capped by account limits. [Kritika status behavior](https://github.com/home-operations/kritika/blob/main/docs/src/content/docs/reviews.md#the-commit-status)

### Roll out the Kritika gate

Once Kritika is publishing statuses for this repository, require `Kritika / Review` alongside `CI Success` in the main branch ruleset. Apply the rule before removing the Codex wait job so Renovate remains gated during the transition. An open PR missing the new status can request a fresh review of its current commit. [Main CI Success ruleset](https://github.com/mchestr/home-cluster/rules/28702630)

### Retry a Kritika review

1. Check the `Kritika / Review` commit status and the [Kritika dashboard](https://kritika.chestr.dev) for review failures or exhausted plan usage.
2. Comment `@bortybot review` to request a fresh review of the current commit.
3. Check for the updated `Kritika / Review` status. Rerun CI if `CI Success` itself is stale or failed.

To force a reconcile after merging:

```bash
task kubernetes:reconcile
```

### Merge Renovate PRs

```bash
# List open PRs
task github:pr:list

# Merge one
task github:pr:merge ID=123

# Merge all of them
task github:pr:merge:all
```

## ARC Upgrade

Actions Runner Controller needs a special upgrade process because of CRD stuff:

```bash
task kubernetes:upgrade-arc
```

This uninstalls the runner and controller, waits a bit, then reconciles them back via Flux.

## Rollback

### Talos

Talos keeps the previous install around. Reboot and pick the old one from the boot menu:

```bash
task talos:reboot-node NODE=<node> MODE=powercycle
```

### Flux/Helm

Under this cluster’s default remediation policy, Flux rolls back a failed Helm upgrade to the last successful release. An upgrade can fail when a workload stays unready until Helm times out. [Helm release failure policy](application-deployment.md#2-the-helmrelease)

WARNING: The previous app version can fail against a migrated schema. Apps that migrate data use `RetryOnFailure`. [Why these releases retry](faq.md#why-do-some-helm-releases-retry-after-an-upgrade-fails)

1. For an app that runs database migrations, fix the failed upgrade in a new revision.
2. For a release that permits rollback, revert its change in Git.

   ```bash
   git revert <commit>
   git push
   task kubernetes:reconcile
   ```

## If Things Go Wrong

### Node Stuck During Upgrade

Check whats happening:

```bash
talosctl -n <node> dmesg | tail -100
```

Force a reboot if needed:

```bash
task talos:reboot-node NODE=<node> MODE=powercycle
```

### Can't Connect After Upgrade

Regenerate kubeconfig:

```bash
task talos:kubeconfig
```

### Helm Releases Failing

Restart failed releases:

```bash
task kubernetes:hr:restart
```

If an upgrade is stuck waiting on pods that will never become ready, scaling the app's deployments to 0 lets Flux finish the Helm upgrade. Force another reconcile afterwards if the replicas stay at 0:

```bash
flux reconcile hr -n <ns> <app> --force
```

## Related runbooks

[Node Management](node-management.md) · [Troubleshooting](troubleshooting.md#flux-issues)
