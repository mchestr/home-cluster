# Hardware & Services

<div class="landing-hero" id="hardware">
  <figure class="article-photo">
    <a href="../assets/myrack.jpg"><img src="../assets/rack.webp" width="1080" height="1434" alt="Switches, KVM, three Minisforum nodes, NAS and battery backup in the rack"></a>
    <figcaption><a href="../assets/myrack.jpg">Full-resolution rack photo</a></figcaption>
  </figure>
  <div>
    <p><strong>Three computers run the cluster.</strong> Each Minisforum MS-01 has a Core i9-13900H, 96 GB of RAM, a 1 TB system disk and a 2 TB Ceph disk.</p>
    <p>All three run Talos Linux. Kubernetes runs both its control plane and the apps on these computers.</p>
    <p><strong>A separate NAS holds shared files.</strong> The aggregation switch connects the three nodes to a UNAS Pro 8 with four 28 TB drives.</p>
    <p><strong>The rack has its own console and battery.</strong> A PiKVM and an eight-port HDMI switch give console access to the nodes. A CyberPower battery backup feeds the UniFi power distribution unit.</p>
    <p><a href="network-reference.html#rack-connections-and-device-addresses">Rack connections</a> · <a href="https://github.com/mchestr/home-cluster#-hardware">Full hardware inventory</a></p>
  </div>
</div>

## Cluster services

| What happens in the rack | Where to follow it |
| --- | --- |
| Flux reads the app configuration from Git and puts it into use. | [Application deployment](application-deployment.md) |
| Envoy sends requests to apps. Authelia controls access to the internal gateway. | [Network architecture](networking.md) |
| Ceph copies app data across three nodes. VolSync sends backups off site. | [Storage](storage.md) |
| Prometheus checks metrics. Hermes investigates alerts and sends its findings to Signal. | [Observability](observability.md) |

## Outside the cluster

Cloudflare provides public DNS, the tunnel into the rack and R2 backup storage. AWS SES sends email. Pushover delivers alerts. Memini uses the OpenAI API.

<span id="repository-map"></span>

[Repository map](https://github.com/mchestr/home-cluster/blob/main/AGENTS.md#repository-structure) · [Service inventory](https://github.com/mchestr/home-cluster#readme)
