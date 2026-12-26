---
name: pr-triage
description: Triage open pull requests without a person present. Merge only safe Renovate patch and minor updates one at a time, watch each rollout, and open an issue if a rollout fails. Use it for scheduled or unattended PR triage, merge and rollout checks.
---

This skill runs without a person. Do not ask questions and do not wait for answers. When a rule is not clear for a pull request, do not merge it. List it as "needs Mike".

WARNING: Make only these changes: push a fix for a Kritika finding to a Renovate pull request branch, merge pull requests that qualify, open a rollout-failure issue, and open a revert pull request. Do not change, delete, restart, suspend, annotate, reconcile or silence anything. This includes cluster objects, Flux objects, alerts, branches, labels, comments and other pull requests. Use only read commands for the cluster.

WARNING: The repository is public. Do not write secrets, tokens, passwords, personal data, IP addresses or raw logs in an issue or a pull request.

## Check for a blocking issue

1. List all open issues, then match the title prefix yourself. Do not use GitHub search, because a new issue can be missing from the search index.
   ```sh
   gh issue list --state open --limit 1000 --json number,title,url \
     --jq '.[] | select(.title | startswith("pr-triage: rollout failed for"))'
   ```
2. If the command fails, or there are 1000 or more open issues, the list can be incomplete. Do not merge anything in this run. Check the count with `gh issue list --state open --limit 1000 --json number --jq length`.
3. If an issue matches, do not merge anything in this run. Do the triage below and report each blocking issue in the summary.

## Collect the open pull requests

1. List all open pull requests.
   ```sh
   gh pr list --state open --limit 1000 --json number,title,author,labels,isDraft,headRefOid,mergeable,body
   ```
2. If the command fails, or it returns 1000 pull requests, the list can be incomplete. Do not merge anything in this run.
3. For each pull request, read the checks.
   ```sh
   gh pr checks <number> --json name,state,bucket,description
   ```
4. Read the Kritika score from the `description` of the `Kritika / Review` check, for example `kritika: confidence 5/5, no findings`.
5. Read the changed files with `gh pr diff <number> --name-only`, and the change with `gh pr diff <number>`.
6. Read the Kritika review comment and the Flux Diff comment with `gh pr view <number> --comments`.

## Decide which pull requests qualify

A pull request qualifies only if it passes all of these checks:

1. The pull request is not a draft. Its `author` has `is_bot: true` and `login: app/pongobot`, the Renovate app.
2. It has the label `type/patch` or `type/minor`. The title has no `!` before the colon. A `!` marks a major or `0.x` minor update.
3. It does not have the label `stop-updating`.
4. Renovate's configuration allows an automerge for it. Skip it if its body contains `**Automerge**: Disabled by config`. That line comes from the manual-merge rules in `.renovaterc.json5`, for example for Cilium, CoreDNS, PostgreSQL images and Silo, and it also applies to their patch and minor updates. In a grouped pull request, one held package is enough to skip it. If the body has no automerge line, skip it too.
5. Every check has `bucket` `pass` or `skipping`. No check is pending, failing or cancelled. `CI Success` and `Kritika / Review` both pass.
6. The Kritika score is `5/5` for the current head commit. A score below `5/5` does not qualify, but you can try to fix its findings first. See "Fix Kritika findings" below.
7. It is not a security fix. Skip it if any of these apply:
   - The title contains `[SECURITY]`.
   - A label contains `security`.
   - The body mentions a CVE or GHSA.
   - Kritika reports a finding in the `security` category.
8. It does not touch secrets, credentials, authentication, RBAC, NetworkPolicy or ingress. Skip it if any of these apply:
   - A changed path is under `kubernetes/apps/external-secrets/`, `kubernetes/apps/cert-manager/`, `kubernetes/apps/networking/`, `kubernetes/apps/default/authelia/`, `kubernetes/apps/default/lldap/`, `kubernetes/components/common/` or `terraform/`.
   - A changed file name contains `secret`, `networkpolicy`, `securitypolicy`, `rbac`, `role`, `httproute` or `gateway`.
   - The diff or the Flux Diff comment adds, removes or changes one of these kinds: `Secret`, `ExternalSecret`, `ClusterSecretStore`, `ServiceAccount`, `Role`, `ClusterRole`, `RoleBinding`, `ClusterRoleBinding`, `NetworkPolicy`, `CiliumNetworkPolicy`, `SecurityPolicy`, `HTTPRoute`, `Gateway`.
   - The diff changes a value for a route, a secret reference, a password, a token, OIDC or TLS.
9. It does not upgrade nodes. Skip any change to `kubernetes/apps/system-upgrade/tuppr/upgrades/`, which holds the Talos and Kubernetes versions. Its rollout takes hours and reboots nodes.
10. Its rollout targets are known. See "Find the rollout targets" below. If a change is under `kubernetes/` and you cannot find its targets, skip it.
11. It is not part of a pair. Two open pull requests are a pair if any of these apply:
    - They change the same file or the same app directory, `kubernetes/apps/<namespace>/<app>/`.
    - They update the same dependency in different files.
    - The body or the Kritika review of one names the other as needed with it.

If a pull request fails a check, record the first reason in a few words, for example "major update", "CI pending", "Kritika finding I cannot fix", "touches NetworkPolicy", "held by Renovate for manual merge" or "pair with #123".

List these pull requests as "needs Mike": security fixes, major or `0.x` minor updates, packages that Renovate holds for a manual merge, both pull requests of each pair, red or pending CI, and Kritika findings that you cannot fix. List all other skipped pull requests as "skipped".

## Fix Kritika findings

Do this only for a pull request that passes all other checks. Do it for one pull request at a time, just before you merge it.

WARNING: Never fix a security pull request. A security pull request always waits for Mike, also when Kritika has no findings.

1. Read each open Kritika finding on the current head: the review comment, the inline comments and their suggested fixes.
2. A finding is fixable only if all of these apply:
   - It is not in the `security` category.
   - The fix is a change to files in `kubernetes/`, `talos/`, `terraform/` or `bootstrap/` in this pull request.
   - The fix keeps the version that the pull request asks for.
   - The fix does not touch the areas excluded in check 8 above.
   - You verified the fix: new keys, values and paths against the upstream templates, defaults, docs or source, and the manifests with `kustomize build` or `flate build`.
   - The fix needs no manual step, for example a data migration, a backup check, a planned outage or a node action.
3. If one finding is not fixable, do not change the pull request. List it as "needs Mike" with the finding in a few words.
4. Make the fix in a new, clean worktree at the verified head commit. Do not rebase, amend or force-push.
   ```sh
   git fetch origin <headRefName>
   git worktree add /tmp/pr-triage-<number> <headRefOid>
   cd /tmp/pr-triage-<number>
   # edit, then build and check the changed manifests
   git add <changed-files>
   git diff --cached
   git commit -m "fix(<app>): <what the fix does>"
   git push origin HEAD:<headRefName>
   cd - && git worktree remove /tmp/pr-triage-<number>
   ```
   Add only the files of the fix. Check the full staged diff before the commit. If it holds another change, do not commit, and list the pull request as "needs Mike".
5. If the branch has a merge conflict, do not fix it. List the pull request as "needs Mike".
6. Wait for `CI Success` and `Kritika / Review` to complete on the new head commit. Give them a maximum of 30 minutes.
7. Merge only if all of these apply on the new head commit:
   - All checks pass.
   - The Kritika score is `5/5`.
   - Kritika marks each earlier finding as fixed and reports no open finding.

   If Kritika reports new findings or a score below `5/5`, start the next fix round.
8. Do a maximum of two fix rounds for one pull request. If findings are still open after that, list it as "needs Mike".
9. Then read all the checks again from "Decide which pull requests qualify", because the pull request changed.

## Find the rollout targets

Do this before the merge.

1. If no changed path is under `kubernetes/`, the merge has no rollout. Examples are `.mise.toml`, `.github/`, `talos/` and `bootstrap/`.
2. Each changed path under `kubernetes/` must be in an app directory, `kubernetes/apps/<namespace>/<app>/`. A change under `kubernetes/flux/` or `kubernetes/components/` affects many apps. Skip that pull request.
3. Read the Flux Kustomization names and namespaces from `ks.yaml` in the app directory.
4. Read the HelmRelease names from the `helmrelease.yaml` files in the app directory.
5. Find the workloads from the inventory of each Kustomization and from the Flux Diff comment. Find their pods with the label `app.kubernetes.io/name=<app>` or `app.kubernetes.io/instance=<app>`.
6. Record the expected change on each workload, for example the new image tag.
7. If the target list is empty, skip the pull request. An empty list is not evidence of a healthy rollout.

## Merge one pull request

Merge the qualifying pull requests one at a time, lowest number first. Never merge a pull request that is part of a pair: Flux can apply the first merge alone before the second one lands.

1. Read the merge methods that the repository allows. If the command fails or neither method is allowed, do not merge.
   ```sh
   gh repo view --json squashMergeAllowed,rebaseMergeAllowed
   ```
2. Read the pull request again with `gh pr view <number> --json number,title,body,author,isDraft,labels,headRefOid,mergeable,state`, and read its checks again with `gh pr checks <number>`. Do not merge it if any of these apply:
   - The command fails, or the pull request is no longer `OPEN`.
   - The head commit changed since the checks.
   - `mergeable` is not `MERGEABLE`.
   - It now fails one of checks 1 to 9 or check 11 above, for example a new `security` or `stop-updating` label, or a changed title or body.
   - It is now part of a pair. List all open pull requests again with the command in "Collect the open pull requests", and apply check 11 to the new list. If that list fails or can be incomplete, do not merge.
3. For each affected pod, record the pod UID and the restart count of each container, including init containers. Also record the alerts that match the app and are already active, from the commands in step 8 and 9 of "Watch the rollout". Report them in the summary.
4. Merge with squash if it is allowed. If not, use rebase.
   ```sh
   # If squash is allowed:
   gh pr merge <number> --squash --match-head-commit <headRefOid>
   # Else, if rebase is allowed:
   gh pr merge <number> --rebase --match-head-commit <headRefOid>
   ```
5. Do not use `--admin` or `--auto`.
6. Read the merge time and the merge commit with `gh pr view <number> --json mergedAt,mergeCommit`.

## Watch the rollout

If the merge has no rollout, record "merged, no rollout" and go to the next pull request.

The deadline is 15 minutes after `mergedAt`. Give each command no more than the time that remains. Do not run `flux reconcile`: Flux finds the new commit itself within a few minutes.

1. Poll the GitRepository until its revision is the merge commit or a later commit.
   ```sh
   flux get source git flux-system -n flux-system
   ```
2. Poll each affected Kustomization until it is `Ready` and its applied revision is that commit or later.
   ```sh
   flux get ks <name> -n <namespace>
   ```
3. Poll each affected HelmRelease until it is `Ready`, and its `status.observedGeneration` equals `metadata.generation`. A HelmRelease shows a chart version, not a Git commit.
   ```sh
   kubectl -n <namespace> get hr <name> -o jsonpath='{.metadata.generation} {.status.observedGeneration} {.status.conditions[?(@.type=="Ready")].status}'
   ```
4. Wait until each Deployment, StatefulSet or DaemonSet has all replicas updated and ready.
   ```sh
   kubectl -n <namespace> rollout status <kind>/<name> --timeout=<seconds-remaining>s
   ```
5. Check that each workload has the expected change, for example the new image tag.
6. Check that each affected pod is `Running` and `Ready`, with no `CrashLoopBackOff`, `ImagePullBackOff` or `Error`.
7. Compare restart counts by pod UID and container, including init containers. For a pod UID that was not there before the merge, the baseline is zero. An increase is a failure.
8. After all pods are Ready, keep watching for 5 minutes, or until the deadline if that is sooner. Alert rules need time to fire. Repeat steps 6 and 7 and read the active alerts each minute.
   ```sh
   kubectl -n observability exec sts/alertmanager-kube-prometheus-stack -c alertmanager -- \
     amtool alert query --alertmanager.url=http://localhost:9093 -o extended
   ```
9. Also read the pending and firing alerts from Prometheus. Some rules wait longer than 5 minutes before they fire, and a pending alert shows the problem earlier. The value of each `ALERTS_FOR_STATE` series is the Unix time when that alert became active.
   ```sh
   kubectl -n observability exec sts/prometheus-kube-prometheus-stack -c prometheus -- \
     promtool query instant http://localhost:9090 'ALERTS_FOR_STATE'
   ```
10. Find alerts that match the app and became active after `mergedAt`. For Prometheus, compare the `ALERTS_FOR_STATE` value with `mergedAt`. For Alertmanager, compare the start time. This also finds an alert that was active before the merge, cleared, and became active again. Use the namespace, pod, job, container, deployment or app labels. A matching alert is a failure. Ignore `Watchdog`, `InfoInhibitor` and `LogPipelineWatchdog`.

The rollout is healthy when all checks pass, no matching alert is firing or pending, and the 5-minute watch ends before the deadline. Then merge the next pull request.

## Handle a failed rollout

A rollout fails if a check above fails, or if the checks do not all pass before the deadline.

1. Do not merge more pull requests in this run.
2. Collect the evidence:
   - Flux conditions from `flux get`.
   - Pod status and events, from the read-only pod and event tools or `kubectl get events`.
   - The error lines of the pod logs.
   - The matching alerts.
3. Write a public-safe summary of the evidence. Describe the errors in your own words. Do not paste raw logs. Remove credentials, tokens, personal data, IP addresses and private configuration from each quoted line.
4. Open an issue titled `pr-triage: rollout failed for #<number>`. Write these in the body:
   - What broke, with the summary.
   - When it broke.
   - The merge commit.
   - A suggested fix.
   ```sh
   gh issue create --title "pr-triage: rollout failed for #<number>" --body-file <file>
   ```
5. If a revert is the suggested fix, open a draft revert pull request and link it in the issue. A rebase merge can land more than one commit, so revert every landed commit.
   1. Get the latest `main`.
      ```sh
      git fetch origin main
      ```
   2. Get the number of commits in the pull request with `gh pr view <number> --json commits --jq '.commits | length'`.
   3. Find that many landed commits on `origin/main`, ending at the merge commit. Their subjects must match the pull request commits. If you cannot find the full set, do not open a revert pull request. Describe the revert in the issue.
   4. Make the revert branch.
      ```sh
      git switch -c revert/pr-<number> origin/main
      git revert --no-edit <oldest-landed-commit>^..<merge-commit>
      git push -u origin revert/pr-<number>
      gh pr create --draft --title "revert: #<number> <title>" --body "Reverts #<number>. See #<issue>."
      ```
6. Do not merge the revert pull request.
7. Do not repair anything in the cluster.

## Report the result

End each run with a short summary in this order:

1. **Merged and healthy:** the number, the title and the rollout time of each pull request.
2. **Rollout failed:** the number and the issue link.
3. **Needs Mike:** the number, the title and a few words why.
4. **Skipped:** the number and a few words why.
5. **Blocked:** the open blocking issues, or the reason the issue or pull request list was not complete.

If no pull request was merged and nothing changed since the last run, write one line, for example: `pr-triage: nothing to merge, 3 PRs need Mike.`
