# AI Operations

I use Claude Code from my phone to investigate alerts, propose fixes, and verify recovery. Hermes sends incident briefs to Signal when alerts fire. [Alert route map](observability.md#obs-map-caption)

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
| Hosted Codex review | Codex reviews PRs against the repo's [Code Review Rules](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md#code-review-rules). The rules ask for cluster-specific findings supported by upstream notes, config, or CI evidence. |
| Renovate review confidence | Kritika publishes `Kritika / Review` on the current commit. Its native confidence gate applies a 4/5 threshold to in-repo Renovate PRs. GitHub enforces the status alongside `CI Success`. |
| Render and merge checks | Flate renders the manifests and Helm releases. Flux Diff shows what would change in the cluster. [Renovate's package rules](https://github.com/mchestr/home-cluster/blob/main/.renovaterc.json5) decide which updates can automerge after CI and which need a manual merge. |
| Live cluster approvals | Sessions run in auto mode. Argument-free reads and the listed MCP tools run without approval, Secret, kubeconfig and endpoint-override commands still ask, and the auto-mode classifier approves or blocks everything else. [Project permission rules](https://github.com/mchestr/home-cluster/blob/main/.claude/settings.json) |

The Claude Code pod holds privileged cluster credentials, so the [runtime setup runbook](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/claude-code#readme) explains where permission rules apply and how I check them. For review timeouts, see [retrying a Kritika review](upgrade-procedures.md#retry-a-kritika-review).

## Hermes alert triage

Open the Hermes Webapp and sign in with Authelia. After the switch from the legacy dashboard, reload any open tab and sign in again. The internal gateway and the `hermes-dashboard` OpenID Connect client both require two-factor authentication for the `admin` group. The Webapp uses the public client with PKCE and returns to `https://hermes.chestr.dev/auth/callback`. [Hermes Webapp](https://hermes.chestr.dev)

To restore Basic sign-in for the Webapp, restore the `HERMES_DASHBOARD_BASIC_AUTH_USERNAME` and `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` mappings in the Hermes ExternalSecret and verify both keys sync to `hermes-secret`. Remove the managed `dashboard.oauth` settings and clear that key from `/opt/data/config.yaml` while Hermes is stopped. Keep `webapp.public_url` and `dashboard.trusted_proxies` for the internal proxy. Restart Hermes and verify that the Webapp offers password sign-in.

Alertmanager sends firing alerts to the private Hermes receiver. Cilium permits only Alertmanager to reach the receiver. The receiver forwards each new warning, error, or critical alert to the Hermes webhook on the same pod. Hermes saves the alert in a chat session before the receiver acknowledges delivery. The alert fingerprint and start time identify repeat notifications. A later firing starts a new session.

Hermes uses the Alertmanager triage skill and read-only tools to check the alert, incident logs, and workload state. The model uses the existing ChatGPT sign-in. When the only next step is to wait, Hermes waits up to two minutes and checks the workload again. Hermes records recoveries and alerts that still need time in the webhook session.

Hermes schedules up to three follow-ups at five-minute intervals for unresolved alerts. The schedule expires after 30 minutes. Verified recovery ends the schedule. A new occurrence replaces older follow-ups for the same alert.

Hermes queues one Signal brief per alert occurrence when the operator needs to act. Hermes retries for up to 30 minutes and stops when the Signal adapter reports a successful send. The operator's device can receive the brief later. If a send could have succeeded before a retry, Hermes marks the brief as a possible duplicate. The Signal conversation keeps the brief so replies have context. Git-managed fixes require approval and a pull request.

Hermes grants selected MCP reads through Git. Removing a Git grant takes effect at the next startup. Remove any separate operator grant for the same tool from `command_allowlist` in `/opt/data/config.yaml`. Generic Kubernetes resource reads require approval because they can return Secret values.

The incident ID starts with `AM-` and the first eight characters of the webhook delivery ID. In **Chats**, search for those eight characters to find the webhook investigation. Older investigations appear as Cron sessions. **Capabilities → Skills** lists repository skills from a read-only copy of the verified `origin/main` revision. [Hermes Webapp](https://hermes.chestr.dev)

If a brief is missing, check the Alertmanager notification status, the Hermes receiver logs, and the webhook session. If Hermes lost its Signal destination, use `/sethome` in the intended Signal conversation. An accepted alert can still have a Signal delivery error.

To stop new investigations, remove the Hermes webhooks from the `pushover` and `hermes-arr` receivers through Git.

## Sonarr and Radarr import triage

An existing Sonarr or Radarr queue alert starts a Hermes Cron repair job for that alert. The Arr queue repair skill describes its approved actions. Each minute, the job checks up to 100 completed queue records for that app. The job checks the exact download and the active alert before it makes a repair. Alertmanager silences and inhibition pause repairs.

The job checks pending repairs before it pauses after the alert clears. If a repair remains unconfirmed, Hermes keeps the brief pending until Signal delivery succeeds. [Sonarr import service](https://github.com/Sonarr/Sonarr/blob/v5.0.0.3119/src/NzbDrone.Core/Download/CompletedDownloadService.cs#L143-L221) · [Radarr import service](https://github.com/Radarr/Radarr/blob/v7.1.0.10948/src/NzbDrone.Core/Download/CompletedDownloadService.cs#L122-L190)

| Import evidence | Hermes response |
|---|---|
| Archive or active unpacking | Wait up to 60 minutes. Request a normal import check if the extracted video matches the queued movie or episode and the app accepts it. |
| Missing or empty download path | Wait up to 30 minutes. Request a normal import check after the app finds an eligible video for the queued movie or episode. |
| File lock | Give the process ten minutes to release the file. Ask for a decision if the lock persists. |
| Sonarr episode title missing or TBA | Wait for the normal metadata update if the UTC air time gives a valid deadline. Sonarr's title check expires after 48 hours. |
| Sample only | Compare the complete download inventory with Manual Import. Blocklist and request a replacement only when the evidence and search checks pass. |
| Quality, duplicate, title, or episode mismatch | State the app's reason and ask which file, profile, or library item to check. |
| Storage, permissions, missing library root, invalid path mapping, or unreadable media | Name the failed check and request a scoped decision. |

Unpackerr extracts completed torrent downloads and cleans up the extracted copy after import. A sample beside an archive can appear in Sonarr or Radarr before the full video. Hermes uses recent history for the same download ID to verify recovery. [Unpackerr import flow](https://unpackerr.zip/docs/introduction/) · [Sonarr title check](https://github.com/Sonarr/Sonarr/blob/v5.0.0.3041/src/NzbDrone.Core/MediaFiles/EpisodeImport/Specifications/EpisodeTitleSpecification.cs)

The queue alerts fire after the queue stays nonempty for 60 minutes. Alertmanager sends those alerts to the existing Hermes Signal route. The brief includes active review cases from the Hermes Cron repair job. Sonarr and Radarr send download, upgrade, and test information to Pushover.

1. Silence the app's queue alert in Alertmanager to pause Arr repairs.
2. Remove the webhook from the `hermes-arr` receiver through Git to stop new repair jobs and queue briefs.
3. Keep the `hermes-arr` route in place to prevent delivery through the default receiver.

## Signal for Hermes

The Signal daemon runs in its own pod with a loopback-only administration endpoint. Hermes verifies the proxy's dedicated TLS certificate over a private ClusterIP. The proxy accepts only health and event reads plus text messaging, typing, reaction, and contact lookup calls. Device enrollment and account administration require the Kubernetes port forward below. Cilium limits outbound traffic to CoreDNS lookups for the pinned Signal client's service names and TCP 443 to those names. VolSync backs up the Signal device state daily through the cluster's encrypted Restic repository.

Add `SIGNAL_ACCOUNT` and `SIGNAL_ALLOWED_USERS` to the `hermes` item in the Kubernetes vault. Use international phone numbers with the leading `+`. For **Note to Self**, set both fields to the number registered in the Signal app. For a separate bot number, set `SIGNAL_ACCOUNT` to the bot number and `SIGNAL_ALLOWED_USERS` to the human sender's number or Signal account UUID. Use the UUID when Signal hides the sender's number. Hermes reloads when the secret syncs. [Hermes Signal setup](https://github.com/NousResearch/hermes-agent/blob/v0.23.6/website/docs/user-guide/messaging/signal.md)

To enroll an account, run this from a terminal with cluster access and leave it running. The forward binds to your computer's loopback address.

```sh
kubectl -n ai port-forward --address 127.0.0.1 deployment/signal-cli 18080:18080
```

In a second Bash terminal, define the RPC helper.

```bash
signal_rpc() {
  local response
  response=$(curl --noproxy 127.0.0.1 --silent --show-error --fail --max-time 150 \
    --header 'Content-Type: application/json' --data-binary @- \
    http://127.0.0.1:18080/api/v1/rpc) || return
  jq 'if .error then error(.error.message) else .result end' <<< "$response"
}
```

For a number registered in the Signal app, generate a QR with `qrencode` and scan it under **Settings → Linked Devices**.

```bash
if link_uri=$(printf '%s\n' '{"jsonrpc":"2.0","method":"startLink","id":1}' |
  signal_rpc | jq -er .deviceLinkUri) && printf '%s' "$link_uri" | qrencode -t ANSIUTF8; then
  printf '%s\n' "$link_uri" |
    jq -R '{jsonrpc:"2.0",id:2,method:"finishLink",params:{deviceLinkUri:.,deviceName:"Hermes"}}' |
    signal_rpc >/dev/null
fi
unset link_uri
```

For a fresh number dedicated to Hermes, you can register it directly with an SMS. If Signal asks for a CAPTCHA, register the number in the official app and use the QR flow above.

```bash
read -rp 'Signal number with country code and +: ' signal_number
if printf '%s\n' "$signal_number" |
  jq -R '{jsonrpc:"2.0",id:1,method:"register",params:{account:.}}' |
  signal_rpc; then
  read -rsp 'Signal SMS verification code: ' signal_code
  printf '\n'
  printf '%s\n%s\n' "$signal_number" "$signal_code" |
    jq -nR '[inputs] | {jsonrpc:"2.0",id:2,method:"verify",params:{account:.[0],verificationCode:.[1]}}' |
    signal_rpc
fi
unset signal_number signal_code
```

Close the port forward after enrollment. Check the Signal connection in the agent’s **Messaging** settings, then send a message from the allowlisted Signal account and confirm Hermes replies. [Hermes Webapp](https://hermes.chestr.dev)

Use Signal for text conversations. The daemon skips attachment downloads to protect the account volume. Outbound file replies require access to Hermes-local paths, and the Signal daemon has access only to its own storage.

## AI services

| Service | Role |
| --- | --- |
| [Claude Code Remote Control](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/claude-code) | Runs the operational agent in the `ai` namespace. It can connect to Kubernetes, Flux Operator, memini, and Home Assistant over MCP. |
| [Hermes](#hermes-alert-triage) | Investigates firing alerts and import failures, then sends incident briefs to Signal. |
| [Hosted Codex review](https://help.openai.com/en/articles/20001552-review-pull-requests-with-codex) | Reviews GitHub pull requests and posts findings for the changed code. |
| [memini](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/memini) | Stores persistent agent memory in the cluster. It calls the OpenAI API for embeddings and language-model processing. |
| [Knowledge base](https://github.com/mchestr/knowledgebase) | Keeps incident notes and reusable procedures in Git for agents and humans to consult. |

<span id="kritika-planned"></span>

## Kritika

[Kritika](https://github.com/home-operations/kritika) runs in the `kritika-system` namespace. Its GitHub App receives pull request webhooks, and the ChatGPT-backed reviewer uses the repository index to review changes in context and post a summary and inline findings. Enable this repo in Kritika's dashboard before requesting reviews. [Kritika manifests](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/kritika-system/kritika)

The configuration excludes forks and selects this repo's Renovate bot PRs for a confidence gate. Automatic fixes and PR approvals are disabled. [Kritika review settings](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kritika-system/kritika/app/helmrelease.yaml)
