# Observability

{{#include ../../theme/observability-map.html}}

<span id="in-cluster-monitoring"></span>
<span id="metrics"></span>
<span id="logging"></span>

A container restart appears in Prometheus metrics. The container logs in VictoriaLogs show what the app reported at the time. [Grafana dashboards](https://grafana.chestr.dev) · [Log search](https://victoria-logs.chestr.dev/select/vmui/)

<span id="alerting"></span>

## Hermes alert triage

Pushover tells me when a general alert fires or clears. For each new warning, error or critical alert, a Hermes webhook session checks what happened.

Hermes compares the alert, logs and current workload state. Its Signal brief includes an incident ID. I can reply with that ID to request details or approve a specific change. Git-managed changes go through a pull request. [Hermes sessions](https://hermes.chestr.dev/sessions)

Sonarr and Radarr queue alerts take a separate route. A Hermes Cron job checks the download and import history and can make approved repairs. [Sonarr and Radarr import triage](ai-operations.md#sonarr-and-radarr-import-triage)

## Off-cluster monitoring

<span id="healthchecksio"></span>

Healthchecks.io watches for missed heartbeats from the metrics, logs and service checks. It can report an outage even when the cluster cannot send an alert.

<span id="uptimerobot"></span>
<span id="udm-pro-dynamic-dns"></span>

UptimeRobot checks the home connection from the internet. Gatus publishes the status of individual services. [Public status page](https://status.chestr.dev) · [Monitoring settings and check intervals](observability-reference.md) · [Why monitor from outside?](faq.md#why-monitor-the-cluster-from-outside)
