# Cluster Bootstrap

Bring a Talos cluster online, install the core services, and hand control to Flux. For a rebuild, follow the [cluster-loss recovery sequence](disaster-recovery.md#complete-cluster-loss) before resuming stateful workloads.

{{#include ../../theme/bootstrap-map.html}}

## Priming the Hardware

1. Grab the Talos ISO matching `kubernetes/apps/system-upgrade/tuppr/upgrades/talos.yaml` from the [image factory](https://factory.talos.dev/) using `talos/schematic.yaml` (Secure Boot image)
2. Plug it in and follow secure boot setup

### MS-01 SecureBoot Setup

Enabling Secure Boot on MS-01 can be difficult if its not something you have done before, heres how to do it:

1. Boot directly to the BIOS
2. Under `Security`->`Secure Boot` change to `custom`
3. Go down to `Key Management`
4. Set `Factory Key Provision` to `disabled`
5. Click `Reset To Setup Mode`
   - IMPORTANT: click `cancel` when it says save without exiting
6. Save and Reset
7. Mount Talos image and reboot, click `Enroll secure boot keys: auto`

If you still see errors on start about key violations it probably means the factory default keys weren't wiped (step 4). Make sure changes are saved before rebooting.

## Bootstrap Flux

The Talos configuration sets `cluster.network.cni.name: none` and `cluster.coreDNS.disabled: true`. [Talos configuration](https://github.com/mchestr/home-cluster/blob/main/talos/controlplane.yaml) · [Why Flux manages Cilium and CoreDNS](faq.md#why-does-flux-manage-cilium-and-coredns)

The bootstrap task applies resources for 1Password and the Cloudflare tunnel. Helmfile then installs these services. [Bootstrap resources](https://github.com/mchestr/home-cluster/blob/main/bootstrap/resources.yaml) · [Bootstrap Helmfile](https://github.com/mchestr/home-cluster/blob/main/bootstrap/helmfile.yaml)

| Service | Role |
| --- | --- |
| [Cilium](https://github.com/cilium/cilium) | Provides the pod network. |
| [CoreDNS](https://coredns.io/) | Resolves service names. |
| [cert-manager](https://cert-manager.io/) | Issues certificates for the cluster's domain. |
| [External Secrets](https://external-secrets.io/latest/) | Reads secrets from 1Password. |
| [kubelet-csr-approver](https://github.com/postfinance/kubelet-csr-approver) | Approves kubelet certificate signing requests. |
| [Spegel](https://github.com/spegel-org/spegel) | Mirrors container images inside the cluster to save bandwidth. |
| [Flux](https://fluxcd.io/) | Applies manifests from Git. |

WARNING: The bootstrap task erases disks that match `ROOK_DISK` on each node. [Bootstrap Taskfile](https://github.com/mchestr/home-cluster/blob/main/.taskfiles/bootstrap/Taskfile.yml)

1. Open a shell at the repository root.
2. Run `talosctl --talosconfig talos/talosconfig config info` to check the target cluster and its default nodes.
3. If needed, set all three nodes with `talosctl --talosconfig talos/talosconfig config nodes 10.0.40.10 10.0.40.11 10.0.40.12`.
4. Run `talosctl --talosconfig talos/talosconfig get disks --output json`.
5. Stop if the command fails or any node is missing.
6. Check every disk on every node whose `spec.model` exactly matches `ROOK_DISK`.
7. Confirm that every matching disk is a Ceph disk you intend to erase.
8. Stop if any matching disk contains data you need to keep.
9. Run `task bootstrap:apps ROOK_DISK="<disk-model>"` with that model.
