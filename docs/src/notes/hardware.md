# Hardware & Services

Three Minisforum MS-01s run Talos Linux and share distributed block storage. Git holds the desired state, and Flux reconciles it into the cluster.

## Hardware

<figure class="rack-figure">
  <img src="../assets/rack-map.svg" width="440" height="280" alt="The aggregation switch connects the Talos nodes and NAS. PiKVM provides node console access, and the UPS supplies power through the PDU.">
  <figcaption><a href="../assets/myrack.jpg">Rack photograph <span aria-hidden="true">→</span></a></figcaption>
</figure>

| Device | Count | Role |
| --- | ---: | --- |
| Minisforum MS-01 (Core i9-13900H) | 3 | Talos control plane. Each has 96 GB RAM, a 1 TB OS disk, and a 2 TB data disk. |
| UniFi UDM-Pro-Max | 1 | Router |
| UniFi USW-Pro-Aggregation, USW-Pro-Max-24-PoE, EdgeRouter ER-10X | 1 each | Switching |
| UniFi UAP-AC-Lite | 1 | Wireless access point |
| PiKVM V4 Mini and TESmart 8-port HDMI KVM | 1 each | Out-of-band console access |
| UniFi UNAS Pro 8 | 1 | NAS with four 28 TB drives |
| CyberPower CP1500PFCRM2U and UniFi USP-PDU-Pro | 1 each | Battery backup and power distribution |

## Cluster services

| Layer | Components | Read more |
| --- | --- | --- |
| Control plane | Talos Linux, Kubernetes, Flux, Renovate, tuppr | [Node management](node-management.md) · [Upgrades](upgrade-procedures.md) |
| Traffic and identity | Cilium, Envoy Gateway, Authelia with LLDAP, cert-manager, external-dns | [Network architecture](networking.md) |
| Storage and data | Rook-Ceph, OpenEBS, CloudNativePG, Dragonfly, VolSync | [Storage](storage-operations.md) · [Disaster recovery](disaster-recovery.md) |
| Secrets | 1Password Connect and External Secrets Operator | [Secrets management](secrets-management.md) |
| Monitoring | Prometheus, Grafana, Fluent Bit, VictoriaLogs, Alertmanager, Hermes, Gatus | [Observability](observability.md) |
| AI | Codex Remote Control, Hermes and memini | [AI operations](ai-operations.md) |

## Outside the cluster

Cloudflare provides DNS, the external tunnel, and R2 backup storage. The cluster also uses AWS SES for email, Pushover for alerts, and the OpenAI API for memini. See the [repository README](https://github.com/mchestr/home-cluster#readme) for the rest of the service inventory, live badges, and project credits.

## Repository map

| Path | Role |
| --- | --- |
| `bootstrap/` | Resources and Helmfile for the initial cluster setup |
| `kubernetes/flux/` | Flux entry point, shared CRDs, and repositories |
| `kubernetes/components/` | Reusable storage, database, cache, and secret configuration |
| `kubernetes/apps/` | Application manifests grouped by namespace |
| `talos/` | Talos machine configuration and per-node patches |
| `terraform/` | Cloudflare infrastructure |
| `docs/` | This mdBook and its source files |
