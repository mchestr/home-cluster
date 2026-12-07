# Storage

{{#include ../../theme/storage-architecture-map.html}}

**Home Assistant keeps its settings on three nodes.** Ceph copies its automations and dashboards across the Thunderbolt links. If one node fails, the other two still hold the data. VolSync takes a daily snapshot, and Restic sends the data to Cloudflare R2.

**The Immich database uses local disks.** The `immich` and `postgres17` clusters each have three PostgreSQL instances and send backups to R2. Apps using the shared database component also write a dump to the NAS every four hours.

Kritika runs one PostgreSQL instance on Ceph. Its configuration has no R2 backup.

[Ceph health and disk maintenance](storage-operations.md) · [Volume and database recovery](disaster-recovery.md)
