# AI Operations

I use Claude Code from my phone to investigate alerts, propose fixes, and verify recovery. [Alert route map](observability.md#obs-map-caption)

{{#include ../../theme/ai-map.html}}

## Run the cluster from my phone

The pod can inspect Kubernetes and Flux directly. Claude can look at events, logs, and reconciliation status, then compare what it finds with the manifests and past incidents. For a Git-managed fix it can prepare a pull request. For a live fix it follows the project's [approval rules](#review-and-approval-gates), and I can respond to approval prompts in the app. The [`ops` agent](https://github.com/mchestr/home-cluster/blob/main/.claude/agents/ops.md) is configured for Kubernetes and Flux diagnosis.

## Claude Code and my claude.ai account

1. Run `claude auth login` in the Claude Code pod.
2. Run `claude remote-control` once in the repository checkout, accept its prompts, then press Ctrl+C.
3. Create `~/.remote-control-ready` and restart the Claude Code deployment.
4. Open the `home-cluster` session from claude.ai/code or the Claude app.

The Claude Code setup runbook covers prerequisites, the bootstrap commands and verification. [Claude Code setup](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/claude-code#one-time-bootstrap) · [Which AI services use my ChatGPT sign-in?](faq.md#which-ai-services-use-my-chatgpt-sign-in)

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

Claude starts an investigation at the [knowledge base index](https://github.com/mchestr/knowledgebase/blob/main/wiki/index.md), then reads the matching incident notes and procedures. If we solve a new problem, Claude offers to record the symptoms, cause, fix, and evidence of recovery. The knowledge base's `kb-ingest` skill turns that record into an issue or a reusable procedure for the next incident.

[When to use a repository skill or the knowledge base](faq.md#what-belongs-in-a-repository-skill-or-in-the-knowledge-base)

## Review and approval gates

| Gate | What happens |
| --- | --- |
| Kritika review | Kritika reviews PRs with the rules in [`.kritika.yaml`](https://github.com/mchestr/home-cluster/blob/main/.kritika.yaml) and posts a summary and inline findings. When Claude reviews an update, the `renovate-review` skill follows the repo's [Code Review Rules](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md#code-review-rules). |
| Renovate review confidence | Kritika publishes `Kritika / Review` on the current commit. Its native confidence gate applies a 4/5 threshold to in-repo Renovate PRs. GitHub enforces the status alongside `CI Success`. |
| Render and merge checks | Flate renders the manifests and Helm releases. Flux Diff shows what would change in the cluster. [Renovate's package rules](https://github.com/mchestr/home-cluster/blob/main/.renovaterc.json5) decide which updates can automerge after CI and which need a manual merge. |
| Live cluster approvals | Sessions run in auto mode. Argument-free reads and the listed MCP tools run without approval, Secret, kubeconfig and endpoint-override commands still ask, and the auto-mode classifier approves or blocks everything else. [Project permission rules](https://github.com/mchestr/home-cluster/blob/main/.claude/settings.json) |

The Claude Code pod holds privileged cluster credentials, so the [runtime setup runbook](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/claude-code#readme) explains where permission rules apply and how I check them. For review timeouts, see [retrying a Kritika review](upgrade-procedures.md#retry-a-kritika-review).

## AI services

| Service | Role |
| --- | --- |
| [Claude Code Remote Control](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/claude-code) | Runs the operational agent in the `ai` namespace. It can connect to Kubernetes, Flux Operator, memini, and Home Assistant over MCP. |
| [Kritika](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/kritika-system/kritika) | Reviews GitHub pull requests and publishes the `Kritika / Review` merge check. |
| [memini](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/memini) | Stores persistent agent memory in the cluster. It calls the OpenAI API for embeddings and language-model processing. |
| [Knowledge base](https://github.com/mchestr/knowledgebase) | Keeps incident notes and reusable procedures in Git for agents and humans to consult. |

## Kritika

[Kritika](https://github.com/home-operations/kritika) runs in the `kritika-system` namespace. Its GitHub App receives pull request webhooks, and the ChatGPT-backed reviewer uses the repository index to review changes in context and post a summary and inline findings. Enable this repo in Kritika's dashboard before requesting reviews. [Kritika manifests](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/kritika-system/kritika)

The configuration excludes forks and selects this repo's Renovate bot PRs for a confidence gate. Automatic fixes and PR approvals are disabled. [Kritika review settings](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kritika-system/kritika/app/helmrelease.yaml)
