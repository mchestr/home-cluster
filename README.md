<div align="center">

<img width="144px" height="144px" src="https://raw.githubusercontent.com/mchestr/home-cluster/main/docs/src/assets/logo.png"/>

## My Home Kubernetes Cluster <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/2604_fe0f/512.gif" alt="☄" width="32" height="32">

... managed with Flux and Renovate <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f916/512.gif" alt="🤖" width="16" height="16">

</div>

<div align="center">

[![Talos](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Ftalos_version&style=for-the-badge&logo=talos&logoColor=white&color=blue)](https://talos.dev  "Talos OS")&nbsp;&nbsp;
[![Kubernetes](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fkubernetes_version&style=for-the-badge&logo=kubernetes&logoColor=white&color=blue&label=k8s)](https://kubernetes.io)&nbsp;&nbsp;
[![Flux](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fflux_version&style=for-the-badge&logo=flux&logoColor=white&color=blue&label=Flux)](https://fluxcd.io)&nbsp;&nbsp;

</div>


<div align="center">

![Home Internet](https://img.shields.io/uptimerobot/status/m798880352-36f58d31f3a556ce80abd5ce?style=for-the-badge&logo=ubiquiti&logoColor=white&label=Home%20Internet)&nbsp;&nbsp;
[![Status Page](https://img.shields.io/endpoint?url=https%3A%2F%2Fhealthchecks.io%2Fbadge%2F47d5c08e-21a9-41f1-b7fd-48092e%2FpXy582uA-2.shields&style=for-the-badge&logo=statuspage&logoColor=white&label=Status%20Page)](https://status.chestr.dev)&nbsp;&nbsp;
[![Alertmanager](https://img.shields.io/endpoint?url=https%3A%2F%2Fhealthchecks.io%2Fb%2F2%2Fd1cd3b92-cf69-4144-b5f2-9d044e983cff.shields&style=for-the-badge&logo=prometheus&logoColor=white&label=Alertmanager)](https://status.chestr.dev)

</div>

<div align="center">

[![Age-Days](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fquery%3Fformat%3Dendpoint%26metric%3Dcluster_age_days&style=flat-square&label=Age)](https://github.com/kashalls/kromgo/)&nbsp;
[![Uptime-Days](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fquery%3Fformat%3Dendpoint%26metric%3Dcluster_uptime_days&style=flat-square&label=Uptime)](https://github.com/kashalls/kromgo/)&nbsp;
[![Node-Count](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fquery%3Fformat%3Dendpoint%26metric%3Dcluster_node_count&style=flat-square&label=Nodes)](https://github.com/kashalls/kromgo/)&nbsp;
[![Pod-Count](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fquery%3Fformat%3Dendpoint%26metric%3Dcluster_pod_count&style=flat-square&label=Pods)](https://github.com/kashalls/kromgo/)&nbsp;
[![CPU-Usage](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fquery%3Fformat%3Dendpoint%26metric%3Dcluster_cpu_usage&style=flat-square&label=CPU)](https://github.com/kashalls/kromgo/)&nbsp;
[![Memory-Usage](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fquery%3Fformat%3Dendpoint%26metric%3Dcluster_memory_usage&style=flat-square&label=Memory)](https://github.com/kashalls/kromgo/)&nbsp;
[![Power-Usage](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fquery%3Fformat%3Dendpoint%26metric%3Dcluster_power_usage&style=flat-square&label=Power)](https://github.com/kashalls/kromgo/)&nbsp;
[![Alerts](https://img.shields.io/endpoint?url=https%3A%2F%2Fkromgo.chestr.dev%2Fcluster_alert_count&style=flat-square&label=Alerts)](https://github.com/kashalls/kromgo)

</div>

</div>

## Overview

This repository is my home Kubernetes cluster in a declarative state. [Flux](https://github.com/fluxcd/flux2) watches the [kubernetes](./kubernetes/) folder and will make the changes to the cluster based on the YAML manifests.

### <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f4a1/512.gif" alt="💡" width="16" height="16"> Core Components

Core components that form the foundation of the cluster:

- [authelia/authelia](https://github.com/authelia/authelia): SSO and two-factor authentication in front of internal apps, with [lldap/lldap](https://github.com/lldap/lldap) as the user directory.
- [backube/volsync](https://github.com/backube/volsync): Backup and recovery of persistent volume claims.
- [cilium/cilium](https://github.com/cilium/cilium): Kubernetes CNI.
- [cloudnative-pg/cloudnative-pg](https://github.com/cloudnative-pg/cloudnative-pg): High-availability PostgreSQL for apps that need a database.
- [dragonflydb/dragonfly](https://github.com/dragonflydb/dragonfly): Redis-compatible in-memory store for caches, sessions and queues.
- [envoyproxy/envoy](https://github.com/envoyproxy/gateway): Kubernetes-based application gateway using [Kubernetes Gateway API](https://gateway-api.sigs.k8s.io/), split into an internal (Authelia-protected) and an external gateway.
- [external-secrets/external-secrets](https://github.com/external-secrets/external-secrets): Managed Kubernetes secrets using [1Password Connect](https://github.com/1Password/connect).
- [home-operations/tuppr](https://github.com/home-operations/tuppr): Handles Kubernetes and Talos upgrades automatically.
- [jetstack/cert-manager](https://cert-manager.io/docs/): Creates SSL certificates for services in my Kubernetes cluster.
- [kubernetes-sigs/external-dns](https://github.com/kubernetes-sigs/external-dns): Automatically manages DNS records from my cluster in CloudFlare.
- [rook/rook](https://github.com/rook/rook): Distributed block storage for persistent storage.
- [siderolabs/talos](https://www.talos.dev/): The Kubernetes Operating System.

### <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f6a8/512.gif" alt="🚨" width="16" height="16"> Observability

For observability and monitoring of the cluster the following software is used:

- [fluent/fluent-bit](https://github.com/fluent/fluent-bit): Log processor.
- [grafana/grafana](https://github.com/grafana/grafana): Data visualization platform.
- [prometheus/alertmanager](https://github.com/prometheus/alertmanager): Handles processing and sending alerts.
- Pushover sends alert notifications to my devices. [Pushover](https://pushover.net)
- Hermes investigates new firing alerts and sends an incident brief to Signal. [Hermes alert triage](docs/src/notes/observability.md#hermes-alert-triage)
- [TwiN/gatus](https://github.com/TwiN/gatus): High level status dashboard.
- [VictoriaMetrics/VictoriaLogs](https://docs.victoriametrics.com/victorialogs/): Database for logs.
- [prometheus/prometheus](https://github.com/prometheus/prometheus): Time series database for metrics.

### <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f9e0/512.gif" alt="🧠" width="16" height="16"> AI Operations

I use AI for most day-to-day work on this cluster, including troubleshooting, deployments, dependency reviews, and documentation. [AI Operations](docs/src/notes/ai-operations.md) covers the setup and how changes are reviewed.

- [Codex Remote Control](kubernetes/apps/ai/codex/README.md) runs in a pod inside the cluster. I sign in with my ChatGPT subscription and pair it with my phone so I can ask Codex to investigate alerts, prepare fixes, and verify recovery from the ChatGPT app.
- [Claude Code Remote Control](kubernetes/apps/ai/claude-code/README.md) runs in its own pod next to Codex. I sign in with my claude.ai account and drive it from claude.ai/code or the Claude app.
- [Repository skills](.agents/skills/) give Codex repeatable procedures for deployment, Renovate review, Home Assistant, Ceph recovery, and VolSync restores.
- The [knowledge base](https://github.com/mchestr/knowledgebase) gives Codex past incidents and procedures to consult. We use its `kb-ingest` skill to record new fixes and what confirmed recovery.
- [Hosted Codex review](https://help.openai.com/en/articles/20001552-review-pull-requests-with-codex) reports advisory findings on pull requests, and live operations have [separate approval rules](.codex/rules/default.rules).
- [memini](kubernetes/apps/ai/memini/) stores persistent agent memory and calls the OpenAI API for embeddings and language-model processing.
- Kritika publishes the `Kritika / Review` merge check and applies a confidence threshold to Renovate pull requests. [Retry a Kritika review](docs/src/notes/upgrade-procedures.md#retry-a-kritika-review)

### <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f916/512.gif" alt="🤖" width="16" height="16"> Automation

- GitHub Actions runs Flate on cluster changes and Renovate pull requests. CI posts rendered Kubernetes changes and pre-pulls new images. [CI workflow](.github/workflows/ci.yaml)
- Codex reviews pull requests using the cluster rules in [AGENTS.md](AGENTS.md#code-review-rules).
- [Renovate](https://github.com/renovatebot/renovate) keeps the application charts and container images up-to-date

### <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f32a_fe0f/512.gif" alt="🌪" width="16" height="16"> Cloud Dependencies

- [1Password](https://1password.com) for managing secrets via external-secrets.
- [AWS SES](https://aws.amazon.com/ses/) for sending emails.
- [Cloudflare](https://cloudflare.com) tunnels for exposing services & creating certificates & managing domains.
- [Cloudflare R2](https://www.cloudflare.com/developer-platform/r2/) for daily backups.
- [OpenAI API](https://platform.openai.com/) for memini's hosted models.
- [Pushover](https://pushover.net/) for sending alerts.

Total cloud costs yearly is approximately ~$150/year.

### <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f35d/512.gif" alt="🍝" width="16" height="16"> Directories

This Git repository contains the following directories.

```sh
📁 bootstrap       # Resources to bootstrap the cluster
📁 docs            # Docs
📁 kubernetes      # Kubernetes cluster defined as code
├─📁 flux          # Main Flux configuration of repository
├─📁 components    # Flux components
└─📁 apps          # Apps deployed into my cluster grouped by namespace
📁 talos           # Contains the configuration for Talos operating system
📁 terraform       # Contains Cloudflare terraform
```


## <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/2699_fe0f/512.gif" alt="⚙" width="16" height="16"> Hardware

<details>
  <summary>Checkout my rack</summary>

  <img src="docs/src/assets/myrack.jpg" align="center" alt="Network switches, KVM, three Minisforum nodes, NAS and battery backup mounted in the home lab rack" height="900px"/>

  [Rack connections and device addresses](https://docs.chestr.dev/notes/network-reference.html#rack-connections-and-device-addresses)
</details>


| Device                                                | Count | OS Disk Size  | Data Disk Size       | Ram     | Operating System | Purpose           |
|-------------------------------------------------------|-------|---------------|----------------------|---------|------------------|-------------------|
| UDM-Pro-Max                                           | 1     | -             | -                    | -       | UniFi             | Router            |
| USW-Pro-Aggregation                                   | 1     | -             | -                    | -       | UniFi             | Switch            |
| USW-Pro-Max-24-PoE                                    | 1     | -             | -                    | -       | UniFi             | Switch            |
| U7 Pro XG                                             | 1     | -             | -                    | -       | UniFi             | WiFi AP           |
| ER-10X                                                | 1     | -             | -                    | -       | EdgeOS           | Switch            |
| PiKVM V4 Mini                                         | 1     | -             | -                    | -       | PiKVM            | KVM               |
| TESmart HDMI KVM Switch 8 Ports                       | 1     | -             | -                    | -       | -                | KVM Switch        |
| CyberPower CP1500PFCRM2U                              | 1     | -             | -                    |         | -                | UPS               |
| USP-PDU-Pro                                           | 1     | -             | -                    | -       | UniFi             | PDU               |
| UNAS Pro 8                                           | 1     | -             | 4x28TB               | -       | UniFi OS         | NAS               |
| MS-01 i9-13900H                                       | 3     | 1TB           | 2TB                  | 96GB    | Talos            | Control Plane     |

---

## <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/1f64f/512.gif" alt="🙏" width="16" height="16"> Gratitude and Thanks

Thanks to all the people who donate their time to the [Kubernetes @Home](https://github.com/k8s-at-home/) community.

This repository was built off the [onedr0p/cluster-template](https://github.com/onedr0p/cluster-template) repository.

## <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/2728/512.gif" alt="✨" width="16" height="16"> Star History

[![Star History Chart](https://api.star-history.com/svg?repos=mchestr/home-cluster&type=Date)](https://star-history.com/#mchestr/home-cluster&Date)

## <img src="https://fonts.gstatic.com/s/e/notoemoji/latest/270f_fe0f/512.gif" alt="✏" width="16" height="16"> License

See [LICENSE](./LICENSE)
