# AI Operations

I use AI for most of the day-to-day work on this cluster. The most useful part is the [Codex pod](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex) running inside it. From the ChatGPT app on my phone, I can hand Codex an alert and let it investigate, propose a fix, and verify recovery.

{{#include ../../theme/ai-map.html}}

## Run the cluster from my phone

The pod can inspect Kubernetes and Flux directly. Codex can look at events, logs, and reconciliation status, then compare what it finds with the manifests and past incidents. For a Git-managed fix it can prepare a pull request. For a live fix it follows the project's [approval rules](#review-and-approval-gates), and I can respond to approval prompts in the app. The [`ops` agent](https://github.com/mchestr/home-cluster/blob/main/.codex/agents/ops.toml) is configured for Kubernetes and Flux diagnosis.

## Codex and my ChatGPT subscription

I sign in to the in-cluster Codex Remote Control server with the OpenAI account that carries my ChatGPT subscription. In the Codex pod, I run `codex login --device-auth`, complete sign-in in a browser, restart the deployment, and pair it with the ChatGPT app. The [Codex setup runbook](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex#one-time-bootstrap) covers prerequisites, login, pairing, and verification. For account details, see [using Codex with a ChatGPT plan](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan).

The subscription covers my Codex sessions. Memini uses a separately configured OpenAI API key for model calls, with credentials supplied through External Secrets.

## Repository skills

Skills live in [`.agents/skills/`](https://github.com/mchestr/home-cluster/tree/main/.agents/skills). Each `SKILL.md` gives the agent a repeatable procedure and the checks to run before calling the work done.

| Skill | What I use it for |
| --- | --- |
| [`add-app`](https://github.com/mchestr/home-cluster/blob/main/.agents/skills/add-app/SKILL.md) | Wire up a Flux Kustomization, Helm release, and any needed secrets, then validate and open a PR. |
| [`renovate-review`](https://github.com/mchestr/home-cluster/blob/main/.agents/skills/renovate-review/SKILL.md) | Review dependency and configuration changes against upstream release notes, rendered resources, and the cluster's setup. |
| [`home-assistant-config`](https://github.com/mchestr/home-cluster/blob/main/.agents/skills/home-assistant-config/SKILL.md) | Update and verify automations, helpers, and dashboards in the live Home Assistant installation. |
| [`ceph-nvme-recovery`](https://github.com/mchestr/home-cluster/blob/main/.agents/skills/ceph-nvme-recovery/SKILL.md) | Diagnose an NVMe disk that reports zero bytes to Ceph and follow the approved recovery procedure. |
| [`volsync-restore`](https://github.com/mchestr/home-cluster/blob/main/.agents/skills/volsync-restore/SKILL.md) | Restore an application volume from a VolSync snapshot and verify that the app can read its data. |

## How we document fixes

Codex starts an investigation at the [knowledge base index](https://github.com/mchestr/knowledgebase/blob/main/wiki/index.md), then reads the matching incident notes and procedures. If we solve a new problem, Codex offers to record the symptoms, cause, fix, and evidence of recovery. The knowledge base's `kb-ingest` skill turns that record into an issue or a reusable procedure for the next incident.

The skills in this repo carry the steps Codex should follow for repeated work, such as restoring a volume or deploying an app. The [repository instructions](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md) provide cluster conventions across tasks. The wiki keeps the history and context behind those procedures.

## Review and approval gates

| Gate | What happens |
| --- | --- |
| Hosted Codex review | Codex reviews PRs against the repo's [Code Review Rules](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md#code-review-rules). The rules ask for cluster-specific findings supported by upstream notes, config, or CI evidence. |
| Renovate review confidence | Kritika publishes `Kritika / Review` on the current commit. Its native confidence gate applies a 4/5 threshold to in-repo Renovate PRs. GitHub enforces the status alongside `CI Success`. |
| Render and merge checks | Flate renders the manifests and Helm releases. Flux Diff shows what would change in the cluster. [Renovate's package rules](https://github.com/mchestr/home-cluster/blob/main/.renovaterc.json5) decide which updates can automerge after CI and which need a manual merge. |
| Live cluster approvals | The in-cluster Codex server asks before actions that match [project approval rules](https://github.com/mchestr/home-cluster/blob/main/.codex/rules/default.rules), including common cluster writes and Git pushes. Kubernetes and Flux Operator MCP tools run in read-only mode and prompt for approval. |

The Codex pod holds privileged cluster credentials, so the [runtime setup runbook](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex#readme) explains where command rules apply and how I check them. For review timeouts, see [retrying a Kritika review](upgrade-procedures.md#retry-a-kritika-review).

## Hermes alert triage

Alertmanager pushes firing alert groups to the internal Hermes receiver alongside Pushover. Cilium limits webhook access to the Alertmanager workload. The receiver forwards alert data through a Unix socket to a separate job writer, which validates it and queues one-shot jobs for new warning, error, and critical alerts. A read-only collector gathers workload conditions and warning event reasons. Each model run uses the existing ChatGPT sign-in and has an empty tool allowlist. [Hermes Cron](https://hermes.chestr.dev/cron)

Find reports titled **Alertmanager triage** under **Sessions → Automation**. Bring a report into an interactive Hermes chat with the `alertmanager-triage` skill to investigate further. Hermes presents the exact change and waits for approval before applying it. Git-managed fixes go through a PR. [Hermes Sessions](https://hermes.chestr.dev/sessions)

The Skills page also lists `.agents/skills` from a read-only export of the verified `mchestr/home-cluster` `origin/main` revision. [Hermes Skills](https://hermes.chestr.dev/skills)

If reports are missing after a firing alert, check the Alertmanager notification status, then the Hermes `receiver` and `queue` container logs.

To stop new triage jobs, remove the Hermes webhook from the Alertmanager receiver through Git. Jobs already queued can be checked in Cron.

To roll back webhook delivery, first remove the Hermes webhook and wait for Alertmanager to apply it. Wait for the queue to schedule every accepted receipt and for queued or running **Alertmanager triage** jobs to finish in Cron. The queue has drained when the `batches` table in `/opt/data/alertmanager-inbox/receipts.sqlite3` has no rows with a null `job_id`. Remove the receiver, queue, and private service, then wait for Hermes to be Ready before removing the mounted script keys. If you choose to restore polling, restore the previous polling implementation, resume the legacy **Alertmanager triage** job in Cron, and verify its next scheduled run.

## AI services

| Service | Role |
| --- | --- |
| [Codex Remote Control](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex) | Runs the operational agent in the `ai` namespace. It can connect to Kubernetes, Flux Operator, memini, and Home Assistant over MCP. |
| [Hosted Codex review](https://help.openai.com/en/articles/20001552-review-pull-requests-with-codex) | Reviews GitHub pull requests and posts findings for the changed code. |
| [memini](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/memini) | Stores persistent agent memory in the cluster. It calls the OpenAI API for embeddings and language-model processing. |
| [Knowledge base](https://github.com/mchestr/knowledgebase) | Keeps incident notes and reusable procedures in Git for agents and humans to consult. |

<span id="kritika-planned"></span>

## Kritika

[Kritika](https://github.com/home-operations/kritika) runs in the `kritika-system` namespace. Its GitHub App receives pull request webhooks, and the ChatGPT-backed reviewer uses the repository index to review changes in context and post a summary and inline findings. Enable this repo in Kritika’s dashboard before requesting reviews. [Kritika manifests](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/kritika-system/kritika)

The configuration excludes forks and selects this repo’s Renovate bot PRs for a confidence gate. Automatic fixes and PR approvals are disabled. [Kritika review settings](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kritika-system/kritika/app/helmrelease.yaml)
