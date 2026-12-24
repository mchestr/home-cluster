---
name: pr-triage
description: Triage open pull requests without a person present. Merge only safe Renovate patch and minor updates one at a time, watch each rollout, and open an issue if a rollout fails. Use it for scheduled or unattended PR triage, merge and rollout checks.
---

This skill runs without a person. Do not ask questions and do not wait for answers. When a rule is not clear for a pull request, do not merge it. List it as "needs Mike".

WARNING: Make only these changes: merge pull requests that qualify, open a rollout-failure issue, and open a revert pull request. Do not change, delete, restart, suspend, annotate or silence anything. This includes cluster objects, Flux objects, alerts, branches, labels, comments and other pull requests.

## Check for a blocking issue

1. List open blocking issues.
   ```sh
   gh issue list --state open --search 'in:title "pr-triage: rollout failed for"' --json number,title,url
   ```
2. If the list is not empty, do not merge anything in this run. Do the triage below and report each blocking issue in the summary.

## Collect the open pull requests

1. List the open pull requests.
   ```sh
   gh pr list --state open --limit 100 --json number,title,author,labels,isDraft,headRefOid,mergeable,files
   ```
2. For each pull request, read the checks.
   ```sh
   gh pr checks <number> --json name,state,bucket,description
   ```
3. Read the Kritika score from the `description` of the `Kritika / Review` check, for example `kritika: confidence 5/5, no findings`.
4. Read the changed files with `gh pr diff <number> --name-only`, and the change with `gh pr diff <number>`.
5. Read the Kritika review comment and the Flux Diff comment with `gh pr view <number> --comments`.

## Decide which pull requests qualify

A pull request qualifies only if it passes all of these checks:

1. The author is the Renovate app (`pongobot[bot]`) and the pull request is not a draft.
2. It has the label `type/patch` or `type/minor`. The title has no `!` before the colon. A `!` marks a major or `0.x` minor update.
3. Every check has `bucket` `pass` or `skipping`. No check is pending, failing or cancelled. `CI Success` and `Kritika / Review` both pass.
4. The Kritika score is exactly `5/5` for the current head commit.
5. It is not a security fix. Skip it if any of these apply:
   - The title contains `[SECURITY]`.
   - A label contains `security`.
   - The body mentions a CVE or GHSA.
   - Kritika reports a finding in the `security` category.
6. It does not touch secrets, credentials, authentication, RBAC, NetworkPolicy or ingress. Skip it if any of these apply:
   - A changed path is under `kubernetes/apps/external-secrets/`, `kubernetes/apps/cert-manager/`, `kubernetes/apps/networking/`, `kubernetes/apps/default/authelia/`, `kubernetes/apps/default/lldap/`, `kubernetes/components/common/` or `terraform/`.
   - A changed file name contains `secret`, `networkpolicy`, `securitypolicy`, `rbac`, `role`, `httproute` or `gateway`.
   - The diff or the Flux Diff comment adds, removes or changes one of these kinds: `Secret`, `ExternalSecret`, `ClusterSecretStore`, `ServiceAccount`, `Role`, `ClusterRole`, `RoleBinding`, `ClusterRoleBinding`, `NetworkPolicy`, `CiliumNetworkPolicy`, `SecurityPolicy`, `HTTPRoute`, `Gateway`.
   - The diff changes a value for a route, a secret reference, a password, a token, OIDC or TLS.
7. It does not upgrade nodes. Skip any change to `kubernetes/apps/system-upgrade/tuppr/upgrades/`, which holds the Talos and Kubernetes versions. Its rollout takes hours and reboots nodes.
8. It is not part of a pair, or both pull requests of the pair qualify. Two open pull requests are a pair if any of these apply:
   - They change the same file or the same app directory, `kubernetes/apps/<namespace>/<app>/`.
   - They update the same dependency in different files.
   - The body or the Kritika review of one names the other as needed with it.

If a pull request fails a check, record the first reason in a few words, for example "major update", "CI pending", "Kritika 4/5", "touches NetworkPolicy" or "pair with #123 does not qualify".

List these pull requests as "needs Mike": security fixes, major or `0.x` minor updates, red or pending CI, and Kritika below 5/5. List all other skipped pull requests as "skipped".

## Merge one pull request

Merge the qualifying pull requests one at a time, lowest number first. Merge a pair back to back, then watch both as one rollout.

1. Read the merge methods that the repository allows.
   ```sh
   gh api repos/{owner}/{repo} --jq '{squash: .allow_squash_merge, rebase: .allow_rebase_merge}'
   ```
2. Read the pull request again with `gh pr view <number> --json headRefOid,mergeable,state`. Stop for this pull request if the head commit changed since the checks, or `mergeable` is not `MERGEABLE`.
3. Record the time and the current restart count of each pod of the affected apps. The section below shows how to find them.
4. Merge with squash. If the repository does not allow squash, use rebase.
   ```sh
   gh pr merge <number> --squash --match-head-commit <headRefOid>
   ```
5. Do not use `--admin` or `--auto`.

## Watch the rollout

Find what the merge affects:

1. For each changed path under `kubernetes/apps/<namespace>/<app>/`, read `ks.yaml` for the Flux Kustomization names and namespaces.
2. Read `app/helmrelease.yaml` for the HelmRelease names.
3. Find the pods with the label `app.kubernetes.io/name=<app>` or `app.kubernetes.io/instance=<app>` in that namespace.
4. If no changed path is under `kubernetes/`, no rollout occurs. Record "merged, no rollout" and go to the next pull request.

Watch for a maximum of 15 minutes after the merge:

1. Get the new revision.
   ```sh
   flux reconcile source git flux-system -n flux-system
   ```
2. Reconcile each affected Kustomization.
   ```sh
   flux reconcile ks <name> -n <namespace>
   ```
3. Wait until each affected Kustomization and HelmRelease is `Ready` on the merge commit. Check with `flux get ks <name> -n <namespace>` and `flux get hr <name> -n <namespace>`.
4. Wait until each Deployment, StatefulSet or DaemonSet has all replicas updated and ready.
   ```sh
   kubectl -n <namespace> rollout status <kind>/<name> --timeout=600s
   ```
5. Check that each affected pod is `Running` and `Ready`, with no `CrashLoopBackOff`, `ImagePullBackOff` or `Error`.
6. Compare restart counts with the counts that you recorded before the merge. A new restart is a failure.
7. Get the active alerts from Alertmanager.
   ```sh
   kubectl -n observability exec sts/alertmanager-kube-prometheus-stack -c alertmanager -- \
     amtool alert query --alertmanager.url=http://localhost:9093 -o extended
   ```
8. Find alerts that started after the merge and match the app. Use the namespace, pod, job, container, deployment or app labels. A matching alert is a failure. Ignore `Watchdog`, `InfoInhibitor` and `LogPipelineWatchdog`.

The rollout is healthy when all of these pass before 15 minutes. Then merge the next pull request.

## Handle a failed rollout

A rollout fails if a check above fails, or if the checks do not all pass within 15 minutes.

1. Do not merge more pull requests in this run.
2. Collect the evidence:
   - Flux conditions from `flux get`.
   - Pod status and events, from the read-only pod and event tools or `kubectl get events`.
   - The last error lines of the pod logs.
   - The matching alerts.
3. Open an issue titled `pr-triage: rollout failed for #<number>`. Write these in the body:
   - What broke, with the evidence.
   - When it broke.
   - The merge commit.
   - A suggested fix.
   ```sh
   gh issue create --title "pr-triage: rollout failed for #<number>" --body-file <file>
   ```
4. If a revert is the suggested fix, open a draft revert pull request. Link it in the issue.
   ```sh
   git switch -c revert/pr-<number> origin/main
   git revert --no-edit <merge-commit>
   git push -u origin revert/pr-<number>
   gh pr create --draft --title "revert: #<number> <title>" --body "Reverts #<number>. See #<issue>."
   ```
5. Do not merge the revert pull request.
6. Do not repair anything in the cluster.

## Report the result

End each run with a short summary in this order:

1. **Merged and healthy:** the number, the title and the rollout time of each pull request.
2. **Rollout failed:** the number and the issue link.
3. **Needs Mike:** the number, the title and a few words why.
4. **Skipped:** the number and a few words why.
5. **Blocked:** the open blocking issues, if any.

If no pull request was merged and nothing changed since the last run, write one line, for example: `pr-triage: nothing to merge, 3 PRs need Mike.`
