---
name: ceph-nvme-recovery
description: Diagnose a Rook-Ceph OSD that sees a zero-byte NVMe device. Recover the device with an authorized Talos shutdown and UniFi PDU power cycle.
---

## Diagnose the OSD

1. Read the storage operations and node management pages in the knowledge base.
2. Identify the failed OSD and its node with `ceph osd tree`.
3. Read the OSD container logs from its previous start.
4. Match the block device to the OSD with the Rook prepare job logs.
5. Check the device size with `lsblk` in the OSD pod's log collector container.

A zero-byte device can cause BlueStore label and superblock errors. This symptom does not identify the failed component in the NVMe storage path.

## Cycle power

WARNING: A power cycle interrupts the target node. Loss of another Ceph monitor or control-plane member can prevent quorum.

1. Confirm authorization for shutdown and outlet control.
2. Confirm that the other control-plane nodes and Ceph monitors can maintain quorum.
3. Record any existing Ceph maintenance flags.
4. Set `noout` on the affected OSD with `ceph osd add-noout osd.<id>` if necessary.
5. Shut down the target node with `talosctl shutdown` without `--force`.
6. Verify that the node has shut down and its power draw has dropped to standby.
7. Match the node name to the outlet index in the live PDU outlet table.
8. Turn off the matched outlet.
9. Keep the outlet off for 60 seconds.
10. Check that the outlet reports its relay off and power at 0 W.
11. Restore power to the outlet even if the power check fails.
12. Verify that the PDU reports the relay on.

On the December 3, 2026 incident, `m2` used outlet 8 on the USP PDU Pro. Its standby draw was approximately 1.9 W. The node started after a 60-second cycle that reached 0 W.

### UniFi API

Use the configured UniFi Network controller and an authorized credential. Unpoller exposes live outlet labels, relay state, and power at `http://unpoller.observability.svc/metrics`.

1. Read `GET /proxy/network/api/s/default/stat/device` for the PDU device and its `outlet_table`.
2. Find exactly one physical outlet with the target name and index.
3. Save the PDU's current `outlet_overrides`.
4. Update `outlet_overrides` with `PUT /proxy/network/api/s/default/rest/device/<device-id>`.
5. Change only the target outlet's `relay_state` in the request body.
6. Arrange the power restoration in a cleanup block before sending the off request.
7. Recheck the relay status if the controller response is unclear.
8. Keep credentials out of logs and command output.

## Verify recovery

1. Wait for Kubernetes to report the node `Ready`.
2. Uncordon the node if this maintenance left it cordoned.
3. Check that the NVMe device reports its expected capacity.
4. Check that the OSD pod is ready and `ceph osd tree` reports the OSD up.
5. Remove the temporary flag with `ceph osd rm-noout osd.<id>` if this maintenance added it.
6. Check `ceph -s` for monitor quorum, OSD status, and data recovery.
7. Report any remaining warnings.

If the node stays in standby, check the available power-on controls. If the device still reports zero bytes, stop and report the failure.
