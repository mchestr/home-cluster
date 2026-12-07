# Network architecture

{{#include ../../theme/network-map.html}}

<span id="ingress-architecture"></span><span id="ingress-diagram"></span><span id="traffic-flows"></span><span id="split-dns"></span><span id="ingress-dns"></span><span id="network-wan"></span>

## Two ways to reach Plex

At home, UniFi DNS points a Plex client to external Envoy on the LAN. Away from home, the same hostname leads to Cloudflare. The tunnel brings that request to the same gateway. Plex handles the login in both cases.

<span id="internal-vs-external-gateway"></span><span id="gateway-access"></span>

Frigate’s web interface uses internal Envoy. A LAN or WireGuard client reaches Frigate after the gateway checks access with Authelia. [Gateway access rules](network-reference.md#gateway-access-rules)

<span id="cilium-loadbalancer--bgp"></span><span id="thunderbolt-ring-network"></span><span id="ring-diagram"></span><span id="network-nodes"></span>

## How the nodes connect

Cilium on each node tells the router which service addresses it can reach over Ethernet. BGP carries those announcements through the rack switch. Ceph uses three separate Thunderbolt cables. Each node has a direct link to both peers.

<span id="subnets"></span><span id="device-addresses-and-rack-connections"></span>

[Rack connections and device addresses](network-reference.md#rack-connections-and-device-addresses) · [Subnets and BGP](network-reference.md#subnets-and-bgp)

<span id="validating-configuration"></span><span id="direct-iot-access"></span>

[Thunderbolt cables and route checks](network-reference.md#thunderbolt-cables) · [IoT interfaces](network-reference.md#iot-interfaces)
