# Storage

{{#include ../../theme/storage-architecture-map.html}}

**Home Assistant keeps its settings on three nodes.** Ceph copies its automations and dashboards across the Thunderbolt links. If one node fails, the other two still hold the data. VolSync takes a daily snapshot, and Restic sends the data to Cloudflare R2.

**PostgreSQL keeps its own replicas.** Each database instance uses a local disk. CloudNativePG backs up each database cluster to R2. Separate jobs write per-app database dumps to the NAS every four hours.

[Ceph health and disk maintenance](storage-operations.md) · [Volume and database recovery](disaster-recovery.md)
