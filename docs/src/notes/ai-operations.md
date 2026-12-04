# AI Operations

I use AI for most of the day-to-day work on this cluster. The most useful part is the [Codex pod](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex) running inside it. From the ChatGPT app on my phone, I can hand Codex an alert and let it investigate, propose a fix, and verify recovery.

## Run the cluster from my phone

<figure class="schematic schematic--remote" aria-labelledby="remote-diagram">
  <figcaption class="schematic-caption">
    <strong id="remote-diagram">Phone to cluster</strong>
    <button type="button" class="schematic-play" data-diagram-play hidden><i class="fa fa-play" aria-hidden="true"></i> Trace a request</button>
  </figcaption>
  <ol class="schematic-flow" role="list" aria-label="Remote operations workflow">
    <li class="schematic-node">
      <i class="schematic-icon schematic-icon--phone fa fa-mobile" aria-hidden="true"></i>
      <div><strong>ChatGPT app</strong><span>Send an alert or approve a live action</span></div>
      <span class="schematic-wire" aria-hidden="true"></span>
    </li>
    <li class="schematic-node">
      <i class="schematic-icon fa fa-terminal" aria-hidden="true"></i>
      <div><strong>Codex pod</strong><span>Checks Kubernetes and Flux against Git</span></div>
      <span class="schematic-wire" aria-hidden="true"></span>
    </li>
    <li class="schematic-node">
      <i class="schematic-icon fa fa-book" aria-hidden="true"></i>
      <div><strong>Verify and record</strong><span>Check recovery, then capture the fix</span></div>
    </li>
  </ol>
  <p class="schematic-note">Follow the <a href="#repository-skills">repo skills</a> for repeatable steps and use the <a href="#how-we-document-fixes">knowledge base</a> for incident history.</p>
</figure>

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
| Renovate review confidence | [CI](https://github.com/mchestr/home-cluster/blob/main/.github/workflows/ci.yaml) requires a `Kritika / Review` status from `bortybot[bot]` with at least 4/5 confidence on the current commit of each in-repo Renovate PR. After a rebase, Kritika can carry forward the score if the patch is unchanged. |
| Render and merge checks | Flate renders the manifests and Helm releases. Flux Diff shows what would change in the cluster. [Renovate's package rules](https://github.com/mchestr/home-cluster/blob/main/.renovaterc.json5) decide which updates can automerge after CI and which need a manual merge. |
| Live cluster approvals | The in-cluster Codex server asks before actions that match [project approval rules](https://github.com/mchestr/home-cluster/blob/main/.codex/rules/default.rules), including common cluster writes and Git pushes. Kubernetes and Flux Operator MCP tools run in read-only mode and prompt for approval. |

The Codex pod holds privileged cluster credentials, so the [runtime setup runbook](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex#readme) explains where command rules apply and how I check them. For review timeouts, see [retrying a Kritika review](upgrade-procedures.md#retry-a-kritika-review).

## AI services

| Service | Role |
| --- | --- |
| [Codex Remote Control](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex) | Runs the operational agent in the `ai` namespace. It can connect to Kubernetes, Flux Operator, memini, and Home Assistant over MCP. |
| [Hosted Codex review](https://help.openai.com/en/articles/20001552-review-pull-requests-with-codex) | Reviews GitHub pull requests and posts findings for the changed code. |
| [memini](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/memini) | Stores persistent agent memory in the cluster. It calls the OpenAI API for embeddings and language-model processing. |
| [Knowledge base](https://github.com/mchestr/knowledgebase) | Keeps incident notes and reusable procedures in Git for agents and humans to consult. |

## Kritika

[Kritika](https://github.com/home-operations/kritika) runs in the `kritika-system` namespace and reviews pull requests. It indexes the repository so it can review a diff in the context of related code, then posts a summary and inline findings.
