# Home Network Setup

Trace how traffic reaches the cluster through Cilium, the two Envoy gateways, and the Cloudflare tunnel. The physical topology also shows how the three Talos nodes reach storage.

## Network Diagram

<figure class="diagram">
  <ol class="system-flow">
    <li><strong>UniFi router</strong><span>Connects the WAN, home LAN, and IoT VLAN.</span></li>
    <li><strong>Aggregation switch</strong><span>Links the router, servers, and access switches.</span></li>
    <li><strong>Talos nodes</strong><span>Run Kubernetes and share a Thunderbolt link for Ceph.</span></li>
  </ol>
</figure>

<details class="diagram-details">
<summary>Full topology and device addresses</summary>

<figure class="diagram">
<div class="diagram-scroll diagram-scroll--wide diagram-scroll--detailed" role="region" aria-label="Physical and logical network topology" tabindex="0">

```mermaid
flowchart TB
    accTitle: Physical and logical network topology
    accDescr: The UniFi router connects the internet, home and IoT networks, and the aggregation switch. Three Talos nodes share a Thunderbolt ring for Ceph replication.
    subgraph Internet
        WAN[("Internet")]
        CF[Cloudflare Tunnel]
    end

    subgraph Network["Network Infrastructure"]
        UDM["UDM Pro Max<br/>Gateway/Router<br/>192.168.1.1 | 10.0.40.1"]
        AGG["USW-Pro-Aggregation<br/>Switch"]
        POE["USW-Pro-Max-24-PoE<br/>Switch"]
        AP["UAP-AC-Lite<br/>WiFi AP"]
    end

    subgraph Servers["Kubernetes Cluster (10.0.40.0/24)"]
        M0["m0 - MS-01<br/>i9-13900H | 96GB<br/>10.0.40.10 | 169.254.255.10"]
        M1["m1 - MS-01<br/>i9-13900H | 96GB<br/>10.0.40.11 | 169.254.255.11"]
        M2["m2 - MS-01<br/>i9-13900H | 96GB<br/>10.0.40.12 | 169.254.255.12"]

        subgraph TB_Ring["Thunderbolt Ring (169.254.255.0/24)"]
            CEPH[("Rook-Ceph<br/>3x 2TB NVMe")]
        end
    end

    subgraph Storage["Storage (10.0.40.0/24)"]
        NAS["UNAS Pro 8<br/>4x 28TB (112TB raw)<br/>10.0.40.13"]
    end

    subgraph HomeLAN["Home Network (192.168.1.0/24)"]
        Devices["Computers, TVs,<br/>Phones, Tablets, etc."]
    end

    subgraph IoT["IoT VLAN 10 (10.0.10.0/24)"]
        HA["Home Assistant<br/>10.0.10.250"]
        Frigate["Frigate NVR<br/>10.0.10.239"]
        ESPHome["ESPHome<br/>10.0.10.245"]
        Zigbee["Zigbee2MQTT"]
        ZWave["Z-Wave JS UI"]
    end

    subgraph Services["K8s Services (10.0.20.0/24)"]
        MQTT["Mosquitto MQTT<br/>10.0.20.50"]
        Plex["Plex<br/>10.0.20.110"]
        QBT["qBittorrent<br/>10.0.20.80"]
        Frigate2["Frigate streams<br/>10.0.20.60"]
        PG["PostgreSQL<br/>10.0.20.17"]
        Envoy["Envoy Gateway<br/>External: 10.0.20.200<br/>Internal: 10.0.20.100"]
    end

    subgraph Mgmt["Management"]
        PiKVM["PiKVM V4 Mini"]
        UPS["CyberPower UPS"]
        PDU["UniFi PDU Pro"]
    end

    WAN --> UDM
    CF -.-> UDM
    UDM --> AGG
    AGG --> POE
    POE --> AP
    POE --> Devices
    AP -.->|"WiFi"| Devices
    AGG -->|"10Gb LACP"| M0
    AGG -->|"10Gb LACP"| M1
    AGG -->|"10Gb LACP"| M2
    M0 <-->|"TB4"| CEPH
    M1 <-->|"TB4"| CEPH
    M2 <-->|"TB4"| CEPH
    AGG -->|"10Gb"| NAS
    UDM -->|"VLAN 10"| IoT
    UDM <-.->|"BGP<br/>ASN 64513 ↔ 64514"| Servers
    Servers --> Services
    PiKVM --> Servers
    UPS --> PDU
    PDU --> Servers


    class Devices homelan
    class M0,M1,M2,CEPH path-highlight
```

</div>
<figcaption>The Talos nodes share a separate Thunderbolt path for Ceph. The subnet table below identifies the other network boundaries.</figcaption>
</figure>
</details>

## Subnets

- `192.168.1.0/24` - LAN
- `192.168.33.0/24` - Wireguard
- `10.0.10.0/24` - IoT (VLAN10)
- `10.0.20.0/24` - Cilium LoadBalancer Pool
- `10.0.40.0/24` - Servers

## Cilium LoadBalancer & BGP

I use [Cilium](https://docs.cilium.io/en/stable/network/lb-ipam/) to support LoadBalancer services in the cluster. Cilium manages the `10.0.20.0/24` subnet for IP allocation. BGP is configured between Cilium and my UDM Pro to provide routing for the rest of my home network.

## Ingress Architecture

<figure class="schematic schematic--ingress" aria-labelledby="ingress-diagram">
  <figcaption class="schematic-caption">
    <strong id="ingress-diagram">Trace an incoming request</strong>
    <button type="button" class="schematic-play" data-diagram-play hidden><i class="fa fa-play" aria-hidden="true"></i> Replay route</button>
  </figcaption>
  <fieldset class="schematic-options" data-diagram-controls hidden>
    <legend>Request origin</legend>
    <label><input type="radio" name="ingress-route" value="private" checked> LAN or WireGuard</label>
    <label><input type="radio" name="ingress-route" value="public"> Internet</label>
  </fieldset>
  <div class="schematic-panel" data-diagram-panel="private">
    <ol class="schematic-flow" role="list" aria-label="Private ingress">
      <li class="schematic-node">
        <i class="schematic-icon fa fa-wifi" aria-hidden="true"></i>
        <div><strong>Local DNS</strong><span>UniFi resolves the app to a private gateway IP</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-lock" aria-hidden="true"></i>
        <div><strong>Internal Envoy</strong><span>Asks Authelia to authorize the request</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-cube" aria-hidden="true"></i>
        <div><strong>Internal app</strong><span>Receives the authorized request</span></div>
      </li>
    </ol>
    <p class="schematic-note"><code>envoy-internal</code> is reachable from the LAN or WireGuard. <a href="#internal-vs-external-gateway">Compare both gateways</a></p>
  </div>
  <div class="schematic-panel" data-diagram-panel="public">
    <ol class="schematic-flow" role="list" aria-label="Public ingress">
      <li class="schematic-node">
        <i class="schematic-icon fa fa-globe" aria-hidden="true"></i>
        <div><strong>Cloudflare edge</strong><span>Public DNS resolves to Cloudflare, which forwards traffic through the tunnel</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-exchange" aria-hidden="true"></i>
        <div><strong>External Envoy</strong><span>Routes the tunneled request to the app</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-cube" aria-hidden="true"></i>
        <div><strong>Public app</strong><span>Handles its own authentication</span></div>
      </li>
    </ol>
    <p class="schematic-note"><code>envoy-external</code> serves apps on the internet through the Cloudflare tunnel. <a href="#internal-vs-external-gateway">Compare both gateways</a></p>
  </div>
</figure>

<details class="diagram-details">
<summary>Full ingress diagram and DNS routes</summary>

<figure class="diagram">
<div class="diagram-scroll diagram-scroll--wide diagram-scroll--detailed" role="region" aria-label="Routes through the two Envoy gateways" tabindex="0">

```mermaid
flowchart LR
    accTitle: Routes through the two Envoy gateways
    accDescr: Public clients use Cloudflare and the tunnel to reach the external gateway. LAN clients reach the gateways through the UniFi router. The internal gateway checks access with Authelia.
    subgraph Internet
        Users["External Users"]
        ExtDNS["External DNS<br/>(Cloudflare)"]
        CFEdge["Cloudflare Edge<br/>*.chestr.dev"]
    end

    subgraph HomeNet["Home Network"]
        HomeUsers["Internal Users"]
        UDM["UDM Pro Max<br/>ASN 64513"]
    end

    subgraph Nodes["Cluster Nodes (m0, m1, m2)"]
        subgraph K8s["Kubernetes"]
            subgraph Gateways["Envoy Gateways"]
                ExtGW["External Gateway<br/>10.0.20.200"]
                IntGW["Internal Gateway<br/>10.0.20.100"]
            end

            CFTunnel["Cloudflared<br/>Tunnel Pod"]
            Authelia["Authelia<br/>ext-auth (2FA)"]

            subgraph Apps["Application Pods"]
                ExtApps["External Apps<br/>Plex, Home Assistant, Radicale"]
                IntApps["Internal Apps<br/>Frigate, Sonarr, Radarr"]
            end

            ExtDNSOp["External-DNS Operator"]
        end
    end

    Users --> ExtDNS
    ExtDNS -->|HTTPS| CFEdge
    CFEdge -->|Tunnel| CFTunnel
    CFTunnel --> ExtGW
    ExtGW --> ExtApps

    HomeUsers --> UDM
    UDM --> ExtGW
    UDM --> IntGW
    IntGW -.->|"authz check"| Authelia
    IntGW --> IntApps

    ExtDNSOp -.->|Sync| ExtDNS
    ExtDNSOp -.->|Sync| UDM

    Nodes <-->|"BGP<br/>ASN 64514"| UDM


    class UDM router
    class ExtGW,IntGW path-highlight
```

</div>
<figcaption>Cloudflare serves the public path. The internal gateway uses Authelia for authorization, while public apps handle their own authentication.</figcaption>
</figure>
</details>

### Traffic Flows

**External Traffic (Internet → Services):**
1. User requests `app.chestr.dev`
2. Cloudflare DNS resolves to Cloudflare Edge
3. Cloudflare routes through tunnel to Cloudflared pod
4. Routes to External Envoy Gateway (10.0.20.200)
5. Gateway routes to appropriate pod based on hostname

**Internal Traffic (Home Network → Services):**
1. User requests `app.chestr.dev`
2. UDM DNS resolves to the app's gateway IP (10.0.20.100 internal or 10.0.20.200 external)
3. On the internal gateway, Envoy asks Authelia whether the request is allowed (see below)
4. Envoy Gateway routes to pod

### Internal vs External Gateway

Which gateway an app's `HTTPRoute` uses decides who can reach it and what protects it:

| Gateway | IP | Reachable from | Auth in front |
|---|---|---|---|
| `envoy-internal` (default) | 10.0.20.100 | LAN / WireGuard only | Authelia |
| `envoy-external` | 10.0.20.200 | Internet via the Cloudflare tunnel, plus LAN | None: the app's own login |

- **Internal** apps sit behind [Authelia](https://www.authelia.com) through an Envoy Gateway `SecurityPolicy` (`internal-secure`) that runs an ext-auth check on every request. It fails closed: if Authelia is down, internal apps are unreachable (there's an `AutheliaDown` alert for that). The access rules live in `kubernetes/apps/default/authelia/app/resources/configuration.yaml`:
  - two-factor for the `admin` group
  - one-factor for the `media` group on the *arr apps
  - `bypass` for apps with their own login
  - deny for everything else
- **External** apps have no Authelia in front, so only apps with solid authentication of their own go there (Plex, Immich, Home Assistant, Authelia itself, …). Several of them use Authelia as an OIDC provider for their login. Admin UIs, shells and editors should never be on the external gateway.
- Apps on `envoy-external` should carry a NetworkPolicy that admits only that gateway's Envoy pods (plus a CiliumNetworkPolicy for the `kube-apiserver` entity, since cross-node gateway traffic is SNATed to a control-plane node). `default/radicale` and `waitlist` are the reference implementations; the rest are being brought in line.
- Home Assistant, Frigate, ESPHome, matter-server and govee2mqtt also get a second interface on the IoT VLAN through Multus (`networking/multus/config/iot.yaml`). On that leg there is no gateway and no NetworkPolicy, so IoT devices reach those pods directly on their `10.0.10.x` addresses; what they may reach is a UDM firewall rule, not something in this repo.

**Split Horizon DNS:**
- External-DNS operator syncs HTTPRoute hostnames to both Cloudflare and UDM
- External users resolve to Cloudflare (proxied through tunnel)
- Internal users resolve directly to Gateway LB IPs via UDM
- BGP advertises LB IPs (10.0.20.0/24) from cluster nodes to UDM

## ThunderBolt Ring Network

`169.254.255.0/24` is used for the ring network. Each node is connected to the other 2 nodes using the 2 thunderbolt ports on each computer.

<figure class="schematic schematic--ring" aria-labelledby="ring-diagram">
  <figcaption class="schematic-caption">
    <strong id="ring-diagram">Ceph replication over Thunderbolt</strong>
    <button type="button" class="schematic-play" data-diagram-play hidden><i class="fa fa-play" aria-hidden="true"></i> Trace replication</button>
  </figcaption>
  <div class="schematic-cycle">
    <span class="schematic-cycle-edge schematic-cycle-edge--left" aria-hidden="true"></span>
    <span class="schematic-cycle-edge schematic-cycle-edge--right" aria-hidden="true"></span>
    <span class="schematic-cycle-edge schematic-cycle-edge--base" aria-hidden="true"></span>
    <ul class="schematic-cycle-nodes" aria-label="Thunderbolt nodes and addresses" role="list">
      <li><strong>m0</strong><span>169.254.255.10/32</span></li>
      <li><strong>m1</strong><span>169.254.255.11/32</span></li>
      <li><strong>m2</strong><span>169.254.255.12/32</span></li>
    </ul>
    <span class="schematic-cycle-label" aria-hidden="true">Ceph</span>
  </div>
  <p class="schematic-note">Each node has a direct, bidirectional link to both peers. <a href="../assets/thunderbolt.png">View the port wiring</a></p>
</figure>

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
