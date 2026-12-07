# Network reference

## Subnets and BGP

| Network | Address range |
| --- | --- |
| Home LAN | `192.168.1.0/24` |
| WireGuard | `192.168.33.0/24` |
| IoT (VLAN 10) | `10.0.10.0/24` |
| Cilium LoadBalancer pool | `10.0.20.0/24` |
| Servers | `10.0.40.0/24` |
| Ceph replication | `169.254.255.0/24` |

Cilium assigns addresses to LoadBalancer services from `10.0.20.0/24`. Cilium on each Talos node runs BGP as AS 64514. It advertises individual service addresses to the UDM Pro Max at `10.0.40.1` (AS 64513). [Cilium address pool](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kube-system/cilium/config/pool.yaml) · [BGP advertisements and peers](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kube-system/cilium/config/bgp.yaml) · [UDM configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/kube-system/cilium/config/README.md)

## Gateway access rules

External-DNS publishes eligible HTTPRoute hostnames from both gateways to UniFi DNS. Local clients receive the address of the gateway for each app. The `httpsredirect` HTTPRoute opts out.

External-DNS publishes HTTPRoute hostnames to Cloudflare only for `envoy-external`. It also publishes the tunnel CNAMEs from a `DNSEndpoint` resource. Cloudflare sends internet requests through the tunnel to external Envoy. Each gateway routes requests by hostname. [UniFi DNS configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/networking/external-dns/unifi/helmrelease.yaml) · [Cloudflare DNS configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/networking/external-dns/cloudflare/helmrelease.yaml)

Internal Envoy uses the `internal-secure` policy. It denies a request if Authelia rejects it or cannot respond. The `media` group can use one factor for Sonarr, Radarr, SABnzbd and qBittorrent. Authelia requires two factors for the `admin` group when no app-specific rule applies to a request for `*.chestr.dev`.

App-specific rules permit selected requests, including requests that use the app’s own login. Authelia denies other unmatched requests to `*.chestr.dev`. Apps on external Envoy handle their own login. [Authelia access rules](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/default/authelia/app/resources/configuration.yaml) · [Gateway comparison](faq.md#how-do-the-envoy-gateways-differ) · [Deployment rules](application-deployment.md#choosing-a-gateway)

## IoT interfaces

Multus gives Home Assistant, Frigate, ESPHome, matter-server and govee2mqtt a second interface on the IoT VLAN. IoT devices reach these pods directly at their `10.0.10.x` addresses, outside Envoy and Kubernetes network policies. The UDM Pro Max stores the firewall rules that control access across networks. [Multus IoT configuration](https://github.com/mchestr/home-cluster/blob/main/kubernetes/apps/networking/multus/config/iot.yaml)

## Rack connections and device addresses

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

The USW-Pro-Aggregation connects the UDM Pro Max, the three MS-01 nodes, the UNAS Pro 8 and the PoE switch. Each MS-01 uses 10 GbE with LACP and has a Core i9-13900H, 96 GB RAM and a 2 TB Ceph NVMe disk. The 10 GbE NAS holds four 28 TB drives for 112 TB of raw storage.

The USW-Pro-Max-24-PoE connects wired devices and the U7 Pro XG wireless access point. The access point connects computers, TVs, phones and tablets to the LAN. Zigbee2MQTT and Z-Wave JS UI connect home automation devices to the cluster.

The PiKVM V4 Mini provides console access to the nodes through the TESmart HDMI switch. The CyberPower UPS supplies the UniFi PDU Pro, which powers the nodes. [Rack photo](hardware.md#hardware)

## Thunderbolt cables

Each node uses one `/32` address on both Thunderbolt 4 ports. Ceph can replicate data in either direction over each cable.

| First node and port | Second node and port |
| --- | --- |
| m0 · `0-1.0` | m1 · `0-1.0` |
| m1 · `1-1.0` | m2 · `0-1.0` |
| m2 · `1-1.0` | m0 · `1-1.0` |

### Check the direct routes

1. Open a node shell for each node in a separate terminal.

   ```bash
   task kubernetes:node-shell NODE=m0
   task kubernetes:node-shell NODE=m1
   task kubernetes:node-shell NODE=m2
   ```

2. Check the routes to both peers in each shell.

   ```bash
   ip r | grep '169.254.255'
   ```

3. Ping both peers from each node.

   | Node shell | Local address | First peer | Second peer |
   | --- | --- | --- | --- |
   | m0 | `169.254.255.10/32` | `ping -c 3 169.254.255.11` | `ping -c 3 169.254.255.12` |
   | m1 | `169.254.255.11/32` | `ping -c 3 169.254.255.10` | `ping -c 3 169.254.255.12` |
   | m2 | `169.254.255.12/32` | `ping -c 3 169.254.255.10` | `ping -c 3 169.254.255.11` |
