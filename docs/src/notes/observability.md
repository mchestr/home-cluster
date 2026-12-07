# Observability

Prometheus and VMAlert send alerts to Alertmanager. Pushover reports alert status. Hermes investigates new firing alerts and sends an incident brief to Signal.

{{#include ../../theme/observability-map.html}}

<span id="in-cluster-monitoring"></span>

## Metrics

Prometheus uses `ServiceMonitor`, `PodMonitor`, and `ScrapeConfig` resources to discover targets. It evaluates `PrometheusRule` resources from across the cluster.

Prometheus keeps up to 14 days of metrics, with a 40 GB limit on a 50 GiB Ceph volume. Grafana and kromgo query `prometheus-operated.observability.svc.cluster.local:9090`. The Grafana operator manages Grafana. [Grafana dashboards](https://grafana.chestr.dev) · [Prometheus queries](https://prometheus.chestr.dev)

## Logging

Fluent Bit adds pod, namespace, and app labels to container logs. VictoriaLogs keeps 14 days of logs on a 40 GiB Ceph volume. The built-in query page accepts LogsQL. [VictoriaLogs search](https://victoria-logs.chestr.dev/select/vmui/) · [Logging choices](faq.md#why-did-victorialogs-replace-loki)

Apps keep log alert rules in `vmrule.yaml`. VMAlert selects rules with the label `vmalert-logs.io/enabled: "true"` and evaluates them against VictoriaLogs. `VMRule` and `VMAlert` require the VictoriaMetrics operator CRDs.

## Alerting

Alertmanager groups alerts by alert name, cluster, and job. The default receiver sends firing and resolved notifications to Pushover. It sends firing groups to the internal Hermes webhook. Watchdog alerts have separate heartbeat receivers. [Active alerts](https://alertmanager.chestr.dev) · [Alert routing configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/observability/kube-prometheus-stack/app/alertmanagerconfig.yaml)

### Hermes alert triage

Each new warning, error, or critical alert starts a Hermes webhook session. The collector checks the original alert, incident logs, and current workload state. Hermes uses the Alertmanager triage skill and the read-only Flux Operator MCP tools to check general alerts. It asks for approval before making a change.

The brief goes to the configured Signal conversation. The incident ID starts with `AM-` followed by eight hexadecimal characters. The same eight characters identify the brief in the webhook session under **Sessions → Automation**. A reply with the ID can request details or approve a specific proposed change. Git-managed fixes go through a pull request. [Hermes sessions](https://hermes.chestr.dev/sessions) · [Delivery checks and setup](ai-operations.md#hermes-alert-triage)

Sonarr and Radarr queue alerts start a Hermes Cron job that checks the download queue and import history. The job can make the approved repairs. [Sonarr and Radarr import triage](ai-operations.md#sonarr-and-radarr-import-triage)

## Off-Cluster Monitoring

| Check | What it measures |
| --- | --- |
| <span id="healthchecksio"></span>Alertmanager `Watchdog` | Prometheus keeps this alert firing. Alertmanager sends its heartbeat to Healthchecks.io on a five-minute notification cycle. |
| `LogPipelineWatchdog` | Every five minutes, VMAlert checks for incoming logs. Alertmanager sends a heartbeat while logs arrive. |
| Gatus | Gatus sends its own heartbeat to Healthchecks.io every minute. The public status page shows service checks. |
| <span id="uptimerobot"></span>UptimeRobot | Every five minutes, UptimeRobot checks home network reachability through the Cloudflare A record. <span id="udm-pro-dynamic-dns"></span>The UDM Pro updates this record when the public IP changes. |

[Public status page](https://status.chestr.dev) · [External monitoring choices](faq.md#why-monitor-the-cluster-from-outside)
