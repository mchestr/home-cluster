# AI Operations

I use Codex from my phone to investigate alerts, propose fixes, and verify recovery. Hermes sends incident briefs to Signal when alerts fire. [Alert route map](observability.md#obs-map-caption)

{{#include ../../theme/ai-map.html}}

## Run the cluster from my phone

The pod can inspect Kubernetes and Flux directly. Codex can look at events, logs, and reconciliation status, then compare what it finds with the manifests and past incidents. For a Git-managed fix it can prepare a pull request. For a live fix it follows the project's [approval rules](#review-and-approval-gates), and I can respond to approval prompts in the app. The [`ops` agent](https://github.com/mchestr/home-cluster/blob/main/.codex/agents/ops.toml) is configured for Kubernetes and Flux diagnosis.

## Codex and my ChatGPT subscription

1. Run `codex login --device-auth` in the Codex pod.
2. Complete sign-in in a browser with the account that holds your ChatGPT subscription.
3. Restart the Codex deployment.
4. Pair the pod with the ChatGPT app.

The Codex setup runbook covers prerequisites, pairing commands and verification. [Codex setup](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex#one-time-bootstrap) · [Which AI services use my ChatGPT sign-in?](faq.md#which-ai-services-use-my-chatgpt-sign-in)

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

[When to use a repository skill or the knowledge base](faq.md#what-belongs-in-a-repository-skill-or-in-the-knowledge-base)

## Review and approval gates

| Gate | What happens |
| --- | --- |
| Hosted Codex review | Codex reviews PRs against the repo's [Code Review Rules](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md#code-review-rules). The rules ask for cluster-specific findings supported by upstream notes, config, or CI evidence. |
| Renovate review confidence | Kritika publishes `Kritika / Review` on the current commit. Its native confidence gate applies a 4/5 threshold to in-repo Renovate PRs. GitHub enforces the status alongside `CI Success`. |
| Render and merge checks | Flate renders the manifests and Helm releases. Flux Diff shows what would change in the cluster. [Renovate's package rules](https://github.com/mchestr/home-cluster/blob/main/.renovaterc.json5) decide which updates can automerge after CI and which need a manual merge. |
| Live cluster approvals | The in-cluster Codex server asks before actions that match [project approval rules](https://github.com/mchestr/home-cluster/blob/main/.codex/rules/default.rules), including common cluster writes and Git pushes. Kubernetes and Flux Operator MCP tools run in read-only mode and prompt for approval. |

The Codex pod holds privileged cluster credentials, so the [runtime setup runbook](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex#readme) explains where command rules apply and how I check them. For review timeouts, see [retrying a Kritika review](upgrade-procedures.md#retry-a-kritika-review).

## Hermes alert triage

Sign in to the Hermes dashboard with Authelia. The internal gateway and the `hermes-dashboard` OpenID Connect client both require two-factor authentication for the `admin` group. The dashboard uses the public client with PKCE and returns to `https://hermes.chestr.dev/auth/callback`. [Hermes dashboard](https://hermes.chestr.dev)

To restore Basic sign-in, revert the OIDC manifests and confirm `hermes-secret` has both Basic credential keys. While Hermes is stopped, remove the OIDC migration's `dashboard.oauth`, `dashboard.public_url`, and `dashboard.trusted_proxies` settings from `/opt/data/config.yaml` on its PVC. Restart Hermes and verify that the dashboard offers Basic sign-in.

Alertmanager pushes firing alert groups to the internal Hermes receiver alongside Pushover. Cilium limits webhook access to the Alertmanager workload. The receiver forwards alert data through a Unix socket to a separate job writer, which validates it and queues one-shot jobs for new warning, error, and critical alerts. Before each brief, the collector checks the alert occurrence in Alertmanager and queries VictoriaLogs for the incident window. It uses the log stream's pod and namespace, alert labels or scoped Kubernetes label selectors to find workloads and warning events. It checks the Mosquitto service for supported MQTT alerts and checks the originating rule in VMAlert or Prometheus when evidence is missing. The brief distinguishes what happened during the incident from the current workload state.

For general alerts, Hermes uses the Alertmanager triage skill and Flux Operator MCP in read-only mode. It can consult existing skills and the cluster troubleshooting procedure. Hermes asks before saving a skill change. Hermes asks for approval before it changes a system. The model uses the existing ChatGPT sign-in. [Hermes Cron](https://hermes.chestr.dev/cron)

New triage jobs send a short brief to the Signal home DM configured in Hermes (`SIGNAL_HOME_CHANNEL`). Each brief names the incident, describes the impact and ends with one next action. Reply with the incident ID to investigate, request details or approve the exact change. Git-managed fixes go through a PR. The brief is also available under **Sessions → Automation** in the **Alertmanager triage** session with the same eight hexadecimal characters as the Signal incident ID. [Hermes Sessions](https://hermes.chestr.dev/sessions)

The Skills page also lists `.agents/skills` from a read-only export of the verified `mchestr/home-cluster` `origin/main` revision. [Hermes Skills](https://hermes.chestr.dev/skills)

If a Signal brief is missing, check the Alertmanager notification status, then the Hermes `receiver` and `queue` container logs. In Hermes Cron, check the run's delivery outcome as well as its execution status. A failed send records a delivery error. If a new or restored installation has lost its home destination, use `/sethome` in the intended Signal DM and check the gateway connection. Alertmanager repeats deduplicate the occurrence even after a delivery-only failure. Check the saved brief and the DM before manually rerunning a missed job in Cron.

To stop new triage jobs, remove the Hermes webhooks from the `pushover` and `hermes-arr` receivers through Git. Jobs already queued can be checked in Cron.

To roll back webhook delivery, check the queue before removing the receiver. The queue has drained when `batches` in `/opt/data/alertmanager-inbox/receipts.sqlite3` has no rows with a null `job_id`.

1. Remove both Hermes webhooks through Git.
2. Wait for Alertmanager to apply the change.
3. Wait for the queue to schedule every accepted receipt.
4. Wait for queued and running **Alertmanager triage** jobs to finish in Cron.
5. Pause every **Arr repair** job in Cron.
6. Wait for running or claimed **Arr repair** jobs to finish.
7. Remove the receiver, queue, and private service.
8. Wait for Hermes to report Ready.
9. Remove the mounted script keys.

To restore polling, follow these steps.

1. Restore the previous polling implementation.
2. Resume the legacy **Alertmanager triage** job in Cron.
3. Verify the next scheduled run.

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

Close the port forward after enrollment. Open **Channels → Signal → Test** in Hermes, then send a message from the allowlisted Signal account. [Hermes dashboard](https://hermes.chestr.dev)

Use Signal for text conversations. The daemon skips attachment downloads to protect the account volume. Outbound file replies require access to Hermes-local paths, and the Signal daemon has access only to its own storage.

## AI services

| Service | Role |
| --- | --- |
| [Codex Remote Control](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/codex) | Runs the operational agent in the `ai` namespace. It can connect to Kubernetes, Flux Operator, memini, and Home Assistant over MCP. |
| [Hermes](#hermes-alert-triage) | Investigates firing alerts and import failures, then sends incident briefs to Signal. |
| [Hosted Codex review](https://help.openai.com/en/articles/20001552-review-pull-requests-with-codex) | Reviews GitHub pull requests and posts findings for the changed code. |
| [memini](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/memini) | Stores persistent agent memory in the cluster. It calls the OpenAI API for embeddings and language-model processing. |
| [Knowledge base](https://github.com/mchestr/knowledgebase) | Keeps incident notes and reusable procedures in Git for agents and humans to consult. |

<span id="kritika-planned"></span>

## Kritika

[Kritika](https://github.com/home-operations/kritika) runs in the `kritika-system` namespace. Its GitHub App receives pull request webhooks, and the ChatGPT-backed reviewer uses the repository index to review changes in context and post a summary and inline findings. Enable this repo in Kritika's dashboard before requesting reviews. [Kritika manifests](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/kritika-system/kritika)

The configuration excludes forks and selects this repo's Renovate bot PRs for a confidence gate. Automatic fixes and PR approvals are disabled. [Kritika review settings](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kritika-system/kritika/app/helmrelease.yaml)
