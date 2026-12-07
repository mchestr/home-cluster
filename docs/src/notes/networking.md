# Home Network Setup

Trace how traffic reaches the cluster through Cilium, the two Envoy gateways, and the Cloudflare tunnel. The physical topology also shows how the three Talos nodes reach storage.

## Network Diagram

{{#include ../../theme/network-topology-map.html}}

[Device addresses and rack connections](#device-addresses-and-rack-connections)

## Subnets

- `192.168.1.0/24` - LAN
- `192.168.33.0/24` - Wireguard
- `10.0.10.0/24` - IoT (VLAN10)
- `10.0.20.0/24` - Cilium LoadBalancer Pool
- `10.0.40.0/24` - Servers

## Cilium LoadBalancer & BGP

I use [Cilium](https://docs.cilium.io/en/stable/network/lb-ipam/) to support LoadBalancer services in the cluster. Cilium manages the `10.0.20.0/24` subnet for IP allocation. Cilium (AS 64514) advertises LoadBalancer addresses to the UDM Pro Max (AS 64513) over BGP.

## Ingress Architecture

{{#include ../../theme/network-ingress-map.html}}

<span id="internal-vs-external-gateway"></span>

### Gateway access

Authelia requires two factors for the `admin` group. The `media` group can use one factor for Sonarr, Radarr, SABnzbd and qBittorrent.
App-specific rules permit selected requests, including requests that use the app's own login. Authelia denies other unmatched requests to `*.chestr.dev`. [Authelia access rules](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/default/authelia/app/resources/configuration.yaml)

[Gateway comparison](faq.md#how-do-the-envoy-gateways-differ) · [Deployment rules](application-deployment.md#choosing-a-gateway)

<span id="traffic-flows"></span>

### Split DNS

External-DNS publishes eligible HTTPRoute hostnames from both gateways to the UDM. For Cloudflare, it publishes HTTPRoute hostnames only from routes attached to `envoy-external`.
Internet clients reach those apps through Cloudflare and the tunnel to the external gateway. External-DNS also publishes the tunnel CNAMEs from a `DNSEndpoint` resource.
LAN clients receive the app's gateway address from the UDM. The nodes advertise the gateway addresses from `10.0.20.0/24` to the UDM over BGP.
Each gateway uses the hostname to route the request to the app.

### Direct IoT access

Multus gives Home Assistant, Frigate, ESPHome, matter-server and govee2mqtt a second interface on the IoT VLAN.
IoT devices reach these pods directly at their `10.0.10.x` addresses, outside Envoy and the Kubernetes network policies.
UDM firewall rules control access across networks. The router stores these rules. [Multus IoT configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/networking/multus/config/iot.yaml)

## Thunderbolt Ring Network

Ceph replicates data across `169.254.255.0/24`. Each node has two Thunderbolt 4 ports and a direct, bidirectional cable to each peer.

{{#include ../../theme/network-ring-map.html}}

### Validating Configuration

Spin up 3 node-shells:

```bash
task kubernetes:node-shell NODE=m0
task kubernetes:node-shell NODE=m1
task kubernetes:node-shell NODE=m2
```

Check routes are configured correctly:

```bash
ip r | grep '169.254.255'
```

Ping each node and make sure it works:

```bash
# From m0
ping 169.254.255.11
ping 169.254.255.12
# etc...
```

## Device addresses and rack connections

| Address | Device or service |
| --- | --- |
| `192.168.1.1` | UDM Pro Max on the home LAN |
| `10.0.40.1` | UDM Pro Max on the server network |
| `10.0.40.10` | Talos node m0 |
| `10.0.40.11` | Talos node m1 |
| `10.0.40.12` | Talos node m2 |
| `10.0.40.13` | UNAS Pro 8 |
| `10.0.10.239` | Frigate NVR on the IoT VLAN |
| `10.0.10.245` | ESPHome on the IoT VLAN |
| `10.0.10.250` | Home Assistant on the IoT VLAN |
| `10.0.20.17` | PostgreSQL |
| `10.0.20.50` | Mosquitto MQTT |
| `10.0.20.60` | Frigate streams |
| `10.0.20.80` | qBittorrent |
| `10.0.20.100` | Internal Envoy gateway |
| `10.0.20.110` | Plex |
| `10.0.20.200` | External Envoy gateway |

The UDM Pro Max connects to all three MS-01 nodes and the UNAS Pro 8 through the aggregation switch.
Each MS-01 has a Core i9-13900H, 96 GB RAM and a 2 TB Ceph NVMe disk.
Zigbee2MQTT and Z-Wave JS UI connect home automation devices to the cluster.
The PiKVM V4 Mini provides console access to the nodes through the TESmart HDMI switch.
The CyberPower UPS supplies the UniFi PDU Pro, which powers the nodes.
