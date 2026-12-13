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
| Hosted Codex review | Codex reviews PRs against the repo's [Code Review Rules](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md#code-review-rules). The rules ask for cluster-specific findings supported by upstream notes, config, or CI evidence. |
| Renovate review confidence | Kritika publishes `Kritika / Review` on the current commit. Its native confidence gate applies a 4/5 threshold to in-repo Renovate PRs. GitHub enforces the status alongside `CI Success`. |
| Render and merge checks | Flate renders the manifests and Helm releases. Flux Diff shows what would change in the cluster. [Renovate's package rules](https://github.com/mchestr/home-cluster/blob/main/.renovaterc.json5) decide which updates can automerge after CI and which need a manual merge. |
| Live cluster approvals | Sessions run in auto mode. Argument-free reads and the listed MCP tools run without approval, Secret, kubeconfig and endpoint-override commands still ask, and the auto-mode classifier approves or blocks everything else. [Project permission rules](https://github.com/mchestr/home-cluster/blob/main/.claude/settings.json) |

The Claude Code pod holds privileged cluster credentials, so the [runtime setup runbook](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/claude-code#readme) explains where permission rules apply and how I check them. For review timeouts, see [retrying a Kritika review](upgrade-procedures.md#retry-a-kritika-review).

## Hermes

<span id="hermes-alert-triage"></span>

Open the Hermes Webapp and sign in with Authelia. After the switch from the legacy dashboard, reload any open tab and sign in again. The internal gateway and the `hermes-dashboard` OpenID Connect client both require two-factor authentication for the `admin` group. The Webapp uses the public client with PKCE and returns to `https://hermes.chestr.dev/auth/callback`. [Hermes Webapp](https://hermes.chestr.dev)

To restore Basic sign-in for the Webapp, restore the `HERMES_DASHBOARD_BASIC_AUTH_USERNAME` and `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` mappings in the Hermes ExternalSecret and verify both keys sync to `hermes-secret`. Remove the managed `dashboard.oauth` settings and clear that key from `/opt/data/config.yaml` while Hermes is stopped. Keep `webapp.public_url` and `dashboard.trusted_proxies` for the internal proxy. Restart Hermes and verify that the Webapp offers password sign-in.

Hermes grants selected MCP reads through Git. Removing a Git grant takes effect at the next startup. Remove any separate operator grant for the same tool from `command_allowlist` in `/opt/data/config.yaml`. Generic Kubernetes resource reads require approval because they can return Secret values.

**Capabilities → Skills** lists repository skills from a read-only copy of the verified `origin/main` revision. [Hermes Webapp](https://hermes.chestr.dev)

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
| [Hermes](#hermes) | Runs a chat agent that I reach through Signal and the Hermes Webapp. |
| [Hosted Codex review](https://help.openai.com/en/articles/20001552-review-pull-requests-with-codex) | Reviews GitHub pull requests and posts findings for the changed code. |
| [memini](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/ai/memini) | Stores persistent agent memory in the cluster. It calls the OpenAI API for embeddings and language-model processing. |
| [Knowledge base](https://github.com/mchestr/knowledgebase) | Keeps incident notes and reusable procedures in Git for agents and humans to consult. |

<span id="kritika-planned"></span>

## Kritika

[Kritika](https://github.com/home-operations/kritika) runs in the `kritika-system` namespace. Its GitHub App receives pull request webhooks, and the ChatGPT-backed reviewer uses the repository index to review changes in context and post a summary and inline findings. Enable this repo in Kritika's dashboard before requesting reviews. [Kritika manifests](https://github.com/mchestr/home-cluster/tree/main/kubernetes/apps/kritika-system/kritika)

The configuration excludes forks and selects this repo's Renovate bot PRs for a confidence gate. Automatic fixes and PR approvals are disabled. [Kritika review settings](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kritika-system/kritika/app/helmrelease.yaml)
