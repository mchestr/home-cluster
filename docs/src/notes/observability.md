# Observability

{{#include ../../theme/observability-map.html}}

<span id="in-cluster-monitoring"></span>
<span id="metrics"></span>
<span id="logging"></span>

A container restart appears in Prometheus metrics. The container logs in VictoriaLogs show what the app reported at the time. [Grafana dashboards](https://grafana.chestr.dev) · [Log search](https://victoria-logs.chestr.dev/select/vmui/)

<span id="alerting"></span>

## Alert notifications

<span id="hermes-alert-triage"></span>

Pushover tells me when an alert fires or clears. Sonarr and Radarr queue alerts appear in Alertmanager and do not send a Pushover notification. [Active alerts](https://alertmanager.chestr.dev)

## Off-cluster monitoring

<span id="healthchecksio"></span>

Healthchecks.io watches for missed heartbeats from the metrics, logs and service checks. It can report an outage even when the cluster cannot send an alert.

<span id="uptimerobot"></span>
<span id="udm-pro-dynamic-dns"></span>

UptimeRobot checks the home connection from the internet. Gatus publishes the status of individual services. [Public status page](https://status.chestr.dev) · [Monitoring settings and check intervals](observability-reference.md) · [Why monitor from outside?](faq.md#why-monitor-the-cluster-from-outside)
