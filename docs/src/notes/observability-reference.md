# Observability Reference

## Metric collection

Prometheus discovers targets through `ServiceMonitor`, `PodMonitor` and `ScrapeConfig` resources. It evaluates `PrometheusRule` resources across the cluster.

Prometheus keeps up to 14 days of metrics, with a 40 GB limit on a 50 GiB Ceph volume. Grafana and kromgo query `prometheus-operated.observability.svc.cluster.local:9090`. The Grafana operator manages Grafana. [Grafana dashboards](https://grafana.chestr.dev) · [Prometheus queries](https://prometheus.chestr.dev)

## Log collection

Fluent Bit adds pod, namespace and app labels to container logs. VictoriaLogs keeps 14 days of logs on a 40 GiB Ceph volume. Its search page accepts LogsQL. [Log search](https://victoria-logs.chestr.dev/select/vmui/) · [Why VictoriaLogs?](faq.md#why-did-victorialogs-replace-loki)

Apps keep their log alert rules in `vmrule.yaml`. VMAlert selects rules with the label `vmalert-logs.io/enabled: "true"` and evaluates them against VictoriaLogs. `VMRule` and `VMAlert` require the VictoriaMetrics operator CRDs.

## Alert routing

Alertmanager normally groups alerts by alert name, cluster and job. The default receiver sends firing and resolved notifications to Pushover. It sends firing groups to the internal Hermes webhook.

The `hermes-arr` receiver groups Sonarr and Radarr queue alerts by alert name, cluster and app. It sends firing groups to Hermes. Watchdog alerts have separate heartbeat receivers. [Active alerts](https://alertmanager.chestr.dev) · [Alertmanager configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/observability/kube-prometheus-stack/app/alertmanagerconfig.yaml)

Each general warning, error or critical alert opens a webhook session when it first fires. Hermes uses its Alertmanager triage skill and read-only Flux Operator tools. The Signal brief has an incident ID with the prefix `AM-` and eight hexadecimal characters. The same eight characters identify the brief under **Sessions → Automation**. [Hermes sessions](https://hermes.chestr.dev/sessions) · [Signal delivery checks](ai-operations.md#hermes-alert-triage)

## External checks

| Check | Signal |
| --- | --- |
| Alertmanager `Watchdog` | Prometheus keeps this alert firing. Alertmanager sends a heartbeat to Healthchecks.io on a five-minute notification cycle. |
| `LogPipelineWatchdog` | Every five minutes, VMAlert checks for new logs in VictoriaLogs. Alertmanager sends a heartbeat while logs arrive. |
| Gatus | Gatus sends a heartbeat to Healthchecks.io every minute. Its public status page shows service checks. |
| UptimeRobot | Every five minutes, UptimeRobot checks the home connection through a Cloudflare A record. The UDM Pro Max updates that record when the public IP changes. |

[Public status page](https://status.chestr.dev) · [Alert route map](observability.md#obs-map-caption)
