# Observability Reference

## Metric collection

Prometheus discovers targets through `ServiceMonitor`, `PodMonitor` and `ScrapeConfig` resources. It evaluates `PrometheusRule` resources across the cluster.

Prometheus keeps up to 14 days of metrics, with a 40 GB limit on a 50 GiB Ceph volume. Grafana and kromgo query `prometheus-operated.observability.svc.cluster.local:9090`. The Grafana operator manages Grafana. [Grafana dashboards](https://grafana.chestr.dev) · [Prometheus queries](https://prometheus.chestr.dev)

## Log collection

Fluent Bit adds pod, namespace and app labels to container logs. VictoriaLogs keeps 14 days of logs on a 40 GiB Ceph volume. Its search page accepts LogsQL. [Log search](https://victoria-logs.chestr.dev/select/vmui/) · [Why VictoriaLogs?](faq.md#why-did-victorialogs-replace-loki)

Apps keep their log alert rules in `vmrule.yaml`. VMAlert selects rules with the label `vmalert-logs.io/enabled: "true"` and evaluates them against VictoriaLogs. `VMRule` and `VMAlert` require the VictoriaMetrics operator CRDs.

## Alert routing

Alertmanager normally groups alerts by alert name, cluster and job. The default receiver sends firing and resolved notifications to Pushover.

Sonarr and Radarr queue alerts go to the `blackhole` receiver. They stay visible in Alertmanager without a notification. Watchdog alerts have separate heartbeat receivers. [Active alerts](https://alertmanager.chestr.dev) · [Alertmanager configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/observability/kube-prometheus-stack/app/alertmanagerconfig.yaml)

## External checks

| Check | Signal |
| --- | --- |
| Alertmanager `Watchdog` | Prometheus keeps this alert firing. Alertmanager sends a heartbeat to Healthchecks.io on a five-minute notification cycle. |
| `LogPipelineWatchdog` | Every five minutes, VMAlert checks for new logs in VictoriaLogs. Alertmanager sends a heartbeat while logs arrive. |
| Gatus | Gatus sends a heartbeat to Healthchecks.io every minute. Its public status page shows service checks. |
| UptimeRobot | Every five minutes, UptimeRobot checks the home connection through a Cloudflare A record. The UDM Pro Max updates that record when the public IP changes. |

[Public status page](https://status.chestr.dev) · [Alert route map](observability.md#obs-map-caption)
