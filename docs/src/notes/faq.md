# FAQ

## Why did VictoriaLogs replace Loki?

With Loki, I had to open Grafana to search logs. I found Loki difficult to configure, and one-off searches in Grafana took too long.
VictoriaLogs has a built-in query page that works like the Prometheus query page. I can search an incident directly there. [Cluster logging](observability-reference.md#log-collection)

## Why does the cluster use Fluent Bit?

I tried Vector and Promtail before choosing Fluent Bit. Fluent Bit made it easy to give logs from different apps consistent labels.
I saw about 10 mCPU and 15 MB of memory use in this cluster. [Cluster logging](observability-reference.md#log-collection)

## Why monitor the cluster from outside?

If the home connection fails, an alert from inside the cluster might never reach my phone.
Healthchecks.io can detect a missing heartbeat. UptimeRobot checks the home connection from the internet. [Off-cluster monitoring](observability.md#off-cluster-monitoring)

I chose Healthchecks.io for its free push monitors and UptimeRobot for its free five-minute checks.
I paid $5 for Pushover to receive cluster alerts on my phone.

## How do the Envoy gateways differ?

| Gateway | Address | Who can reach it | Who authenticates the request |
| --- | --- | --- | --- |
| `envoy-internal` (default) | `10.0.20.100` | LAN and WireGuard clients | Authelia checks each request under the `internal-secure` policy. |
| `envoy-external` | `10.0.20.200` | LAN clients and internet clients through the Cloudflare tunnel | The gateway allows requests without a login. Apps that require sign-in handle it themselves. Some use Authelia as their OpenID Connect provider. |

If Authelia goes down, the internal gateway blocks requests and the `AutheliaDown` alert fires.
Plex, Immich, Home Assistant and the Authelia sign-in page use the external gateway. [Gateway configuration for a new app](application-deployment.md#choosing-a-gateway)

## Why does Flux manage Cilium and CoreDNS?

Kubernetes needs a network plugin before pods can communicate. This cluster disables the Talos default plugin and installs Cilium during bootstrap.
Talos can also install CoreDNS, but managing CoreDNS with Flux makes upgrades easier. [Bootstrap configuration](bootstrap.md#bootstrap-flux)

## Why do some Helm releases retry after an upgrade fails?

Flux normally rolls back a failed upgrade to the last working release.
A database migration can change the schema before the new app passes its health checks. The previous app version can then fail against the new schema.
Apps that migrate data use `RetryOnFailure` so Flux can retry the upgrade. [Helm recovery](upgrade-procedures.md#fluxhelm)

## Which AI services use my ChatGPT sign-in?

I moved repository work from Claude Code to Codex so I could use my existing ChatGPT subscription with more of my open-source tools.
That subscription covers my in-cluster Codex sessions. [Original design decision](https://github.com/mchestr/home-cluster/blob/main/docs/superpowers/specs/2026-12-02-codex-remote-design.md)

Hermes uses a ChatGPT sign-in for alert triage. Kritika uses a ChatGPT provider for pull request reviews.
Memini calls the OpenAI API with a separate key from External Secrets. [Codex setup](ai-operations.md#codex-and-my-chatgpt-subscription) · [Hermes triage](ai-operations.md#hermes-alert-triage) · [Kritika setup](ai-operations.md#kritika) · [ChatGPT plan details](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)

## What belongs in a repository skill or in the knowledge base?

A repository skill gives an agent the steps and checks for a repeated task, such as restoring a volume.
`AGENTS.md` gives rules that apply across tasks. The knowledge base keeps incident history, evidence from past fixes and the procedures that came from them.
[Repository instructions](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md) · [Repository skills](ai-operations.md#repository-skills) · [How we document fixes](ai-operations.md#how-we-document-fixes)
