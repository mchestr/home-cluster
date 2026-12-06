# Disaster Recovery

Choose a recovery path for lost app data, a failed node, or a full cluster rebuild. The source of truth depends on what failed.

## Backup Strategy

<figure class="schematic schematic--recovery" aria-labelledby="restore-diagram">
  <figcaption class="schematic-caption">
    <strong id="restore-diagram">From backup to recovery</strong>
    <button type="button" class="schematic-play" data-diagram-play hidden><i class="fa fa-play" aria-hidden="true"></i> Replay path</button>
  </figcaption>
  <fieldset class="schematic-options" data-diagram-controls hidden>
    <legend>Choose what to restore</legend>
    <label><input type="radio" name="restore-route" value="volume" checked> Application volume</label>
    <label><input type="radio" name="restore-route" value="database"> PostgreSQL</label>
  </fieldset>
  <div class="schematic-panel" data-diagram-panel="volume">
    <ol class="schematic-flow" role="list" aria-label="Application volume recovery">
      <li class="schematic-node">
        <i class="schematic-icon fa fa-cloud" aria-hidden="true"></i>
        <div><strong>Restic snapshot</strong><span>Pick a daily snapshot from Cloudflare R2</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-undo" aria-hidden="true"></i>
        <div><strong>VolSync</strong><span>Restore the PVC while the app is stopped</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-check" aria-hidden="true"></i>
        <div><strong>App comes back</strong><span>Resume Flux and verify the restored data</span></div>
      </li>
    </ol>
    <p class="schematic-note"><a href="#restore-from-backup">Open the VolSync restore procedure</a></p>
  </div>
  <div class="schematic-panel" data-diagram-panel="database">
    <ol class="schematic-flow" role="list" aria-label="PostgreSQL recovery from R2">
      <li class="schematic-node">
        <i class="schematic-icon fa fa-cloud" aria-hidden="true"></i>
        <div><strong>Base backup and WAL</strong><span>Use an available base backup and archived changes from R2</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-database" aria-hidden="true"></i>
        <div><strong>CloudNativePG</strong><span>Bootstraps a new cluster and replays WAL</span></div>
        <span class="schematic-wire" aria-hidden="true"></span>
      </li>
      <li class="schematic-node">
        <i class="schematic-icon fa fa-check" aria-hidden="true"></i>
        <div><strong>Database comes back</strong><span>Verify the recovered database before resuming apps</span></div>
      </li>
    </ol>
    <p class="schematic-note">Use per-app NAS dumps if R2 has no usable backup. <a href="#database-recovery">Open the PostgreSQL recovery procedure</a></p>
  </div>
</figure>

| What you lost | Recovery source | Cadence |
| --- | --- | --- |
| Application PVC | VolSync and Restic snapshots in Cloudflare R2 | Daily |
| PostgreSQL | CloudNativePG WAL and base backups in R2, plus per-app database dumps on the NAS | WAL streamed continuously, base backups daily, NAS dumps every four hours |
| Cluster configuration | Git manifests reconciled by Flux | On reconciliation |
| Credentials | 1Password, synced through External Secrets | On sync |

## Volsync Operations

Volsync handles backup/restore for PVCs. There are some assumptions baked in:

1. Kustomization, HelmRelease, PVC, and ReplicationSource all share the same name
2. ReplicationSource uses Restic
3. App is a Deployment or StatefulSet
4. Single PVC per app

### List Snapshots

```bash
task volsync:list APP=plex NS=media
```

### Create Manual Snapshot

If you need a backup right now instead of waiting for the daily schedule:

```bash
task volsync:snapshot APP=home-assistant NS=default
```

This waits up to 2 hours for the backup to complete.

### Restore from Backup

```bash
task volsync:restore APP=plex NS=media PREVIOUS=2
```

`PREVIOUS` is how many snapshots back to restore (0 = latest, 1 = one before latest, etc).

What happens under the hood:

1. Suspends Flux kustomization and helmrelease
2. Scales the app's Deployment or StatefulSet to 0 replicas, or suspends its CronJob
3. Waits for the app's pods to stop. It finds them with the selector of the controller. For a CronJob, it waits up to 5 minutes for a running Job
4. Creates a ReplicationDestination and restores data
5. Resumes the CronJob, resumes Flux and reconciles the HelmRelease with `--force`, which sets the replicas back
6. Waits for pods to be ready again (not for a CronJob)

The task stops before it changes anything when:

- No Deployment, StatefulSet or CronJob has the name of the app.
- A `<app>-manual` ReplicationDestination from an earlier restore still exists.

If a step fails before the task creates the ReplicationDestination, the task resumes Flux. If a step fails after that, Flux stays suspended. Thus the app does not start on data that is only partly restored. The task then prints the commands to check the restore and to resume Flux.

### Unlock Stuck Repos

If a backup job got interrupted, the Restic repo might be locked:

```bash
task volsync:unlock
```

### Suspend/Resume Volsync

For maintenance:

```bash
task volsync:state-suspend
task volsync:state-resume
```

### Verify Backups

Once a month, each app's `<app>-volsync-check` CronJob runs `restic check --read-data-subset=10%` on its R2 repo. A failed check raises the `KubeJobFailed` alert. To run a check by hand:

```bash
kubectl create job --from=cronjob/<app>-volsync-check <app>-volsync-check-manual -n <ns>
```

## Recovery Scenarios

| Situation | Recovery path |
| --- | --- |
| One app has corrupt data | [Restore its persistent volume](#app-data-got-corrupted) |
| A Talos node failed | [Recover or replace the node](#node-died) |
| The whole cluster is lost | [Rebuild the cluster in dependency order](#complete-cluster-loss) |
| PostgreSQL data is missing | [Recover from R2 or the NAS](#database-recovery) |
| A Kubernetes resource was deleted | [Reconcile the desired state](#accidentally-deleted-something) |

### App Data Got Corrupted

1. List snapshots: `task volsync:list APP=<app> NS=<ns>`
2. Pick one and restore: `task volsync:restore APP=<app> NS=<ns> PREVIOUS=<n>`
3. Verify its working

### Node Died

With one node down, the cluster keeps working. etcd keeps quorum (2 of 3 members), Ceph keeps a copy of all data on each of the other 2 hosts, and CNPG promotes a replica if the primary was on that node.

1. Find the node that is down: `kubectl get nodes`.
2. Make sure that 2 etcd members are healthy:

   ```bash
   talosctl --nodes m0,m1,m2 etcd status
   ```

   If 2 nodes are down, etcd has no quorum. Go to [Complete Cluster Loss](#complete-cluster-loss).
3. Make sure that each CNPG cluster has a primary: `kubectl get cluster -n database`.
4. If the node only hangs, reboot it: `task talos:reboot-node NODE=<node>`.
5. If the Talos API does not answer, power-cycle the node.

If the node stays down, pods with a `ceph-block` volume on it stay stuck, because the volume cannot attach to another node.

> **WARNING:** Apply the out-of-service taint only when the node is powered off. If the node still runs, two nodes can write to the same volume and corrupt it.

6. Let the stuck pods move to other nodes:

   ```bash
   kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute
   ```

   Kubernetes deletes the pods on the node and detaches their volumes. Pods with an `openebs-hostpath` volume (CNPG instances, VolSync caches) cannot move, because their data is on that node.

#### Bring the Node Back

1. If the node needs a full reinstall and its Talos API answers, reset it: `task talos:reset-node NODE=<node>`.
2. If the Talos API does not answer, boot the node from the Talos ISO.
3. Apply the config: `task talos:apply-node NODE=<node>`. For a node in maintenance mode, the task adds `--insecure`.

   The node joins etcd again on its own. When a node with an empty etcd folder joins, Talos removes the old member with the same hostname.
4. If you applied the out-of-service taint, remove it:

   ```bash
   kubectl taint nodes <node> node.kubernetes.io/out-of-service=nodeshutdown:NoExecute-
   ```

5. Wait until the OSD of the node shows `up`: `kubectl rook-ceph ceph osd tree`.
6. Wait until Ceph shows `HEALTH_OK`: `kubectl rook-ceph ceph status`. While a node is down, Ceph has no other host for the third copy, so the data stays degraded until the recovery ends.
7. If the OSD does not come up because its disk is dead, follow [Removing a Dead OSD](storage-operations.md#removing-a-dead-osd).
8. Make sure that all 3 etcd members are healthy: `talosctl --nodes m0,m1,m2 etcd status`.

#### After a Reset or a New Node

A reset wipes the `EPHEMERAL` partition. It holds `/var/mnt/extra`, so all `openebs-hostpath` volumes on that node are gone, and their pods cannot start.

1. List the local volumes of the node:

   ```bash
   kubectl get pvc -A -o custom-columns='NS:.metadata.namespace,NAME:.metadata.name,NODE:.metadata.annotations.volume\.kubernetes\.io/selected-node,CLASS:.spec.storageClassName' \
     | awk '$3 == "<node>" && $4 == "openebs-hostpath"'
   ```

2. For each CNPG instance in the list, delete its PVC and pod: `kubectl delete -n database pvc/<instance> pod/<instance>`. CNPG then makes a new replica from the primary.
3. For each VolSync cache in the list (`volsync-*-cache`), delete the PVC: `kubectl delete -n <ns> pvc/<name>`. VolSync makes a new cache at its next run.
4. Leave the runner work volumes (`*-runner-*-work`). Each runner is temporary, and ARC makes a new one.

If a node never comes back, remove its old etcd member.

> **WARNING:** Do not remove the member of a node that can come back. Its etcd then cannot start until you reset the node.

1. List the members on a healthy node: `talosctl --nodes <healthy-node> etcd members`.
2. Remove the old member: `talosctl --nodes <healthy-node> etcd remove-member <member-id>`.

### Complete Cluster Loss

This is the nuclear option. Hopefully you never need this.

1. Provision hardware with Talos ISO (see [bootstrap](bootstrap.md))
2. Apply Talos config to all nodes:
   ```bash
   task talos:apply-node NODE=m0
   task talos:apply-node NODE=m1
   task talos:apply-node NODE=m2
   ```
3. Bootstrap:
   ```bash
   task bootstrap:talos
   task bootstrap:apps ROOK_DISK=<disk-model>
   ```
4. Flux restores everything from Git
5. Volsync restores PVC data from R2: every PVC created by the volsync component has a `ReplicationDestination` bootstrap, so this happens on its own
6. Postgres does **not** restore on its own. Before Flux creates the CNPG clusters, uncomment the `bootstrap.recovery` and `externalClusters` blocks in `kubernetes/apps/database/cloudnative-pg/cluster/cluster17.yaml` (and `immich.yaml`) and bump `serverName` (`postgres17-v1` → `postgres17-v2`), otherwise you get empty databases and the app restores fail their migrations

### Database Recovery

Each CNPG Cluster (`postgres17`, `immich`) sends WAL and a daily base backup to R2, in `s3://cloudnative-pg/<serverName>/`. The recovery depends on these facts:

- CNPG reads `bootstrap` only when it creates the first instance of a new Cluster. Thus a recovery always needs a new Cluster.
- CNPG accepts one bootstrap method only. In `immich.yaml`, comment out `initdb` when you uncomment `recovery`.
- Before a recovery starts, CNPG checks that the backup `serverName` is empty. If it is not empty, the Cluster stays in `Setting up primary` with `Expected empty archive`.
- Without `recoveryTarget`, CNPG restores the newest base backup and replays all WAL in R2. The recovery does not get WAL that PostgreSQL did not send yet (`archive_timeout` is `5min`).
- The CNPG 1.30 operator warns that CNPG 1.31.0 removes `barmanObjectStore`. When the Clusters move to the Barman Cloud Plugin, change these recovery blocks too.
- The `cnpg` component also writes a pg_dump of each app database to the NAS every 4 hours. Use it only if R2 has no usable backup.

WARNING: Do not set `cnpg.io/skipEmptyWalArchiveCheck`. Two Clusters that write to one `serverName` can destroy its backups.

#### Recover a Cluster

In these steps, `<cluster>` is `postgres17` or `immich`. `<file>` is `cluster17.yaml` or `immich.yaml` in `kubernetes/apps/database/cloudnative-pg/cluster/`. After [Complete Cluster Loss](#complete-cluster-loss), steps 5 to 12 come before `task bootstrap:apps`, and steps 16 to 20 come after it.

1. If the Cluster still runs, do a [test recovery](#test-a-recovery-each-quarter) first.
2. Find the first point of recoverability and the last archived WAL:
   ```bash
   kubectl cnpg status <cluster> -n database
   ```
3. Suspend the Flux Kustomization of the Clusters:
   ```bash
   flux suspend kustomization cloudnative-pg-cluster -n database
   ```
4. If the Cluster still runs, send the current WAL file to R2:
   ```bash
   kubectl cnpg psql <cluster> -n database -- -c 'SELECT pg_switch_wal();'
   ```
5. In `<file>`, find the value of `serverName: &currentCluster`, for example `postgres17-v1`. This `serverName` has the newest backups.
6. Set `source: &previousCluster` to that value.
7. Uncomment the `recovery` lines and the `externalClusters` block, if they are commented.
8. In `immich.yaml` only, comment out `initdb` and its `postInitSQL` lines.
9. Increase the version in `serverName: &currentCluster` by one, for example `postgres17-v1` to `postgres17-v2`.
10. Optional: to stop before a bad change, add a `recoveryTarget` under `recovery`:
    ```yaml
    recovery:
      source: &previousCluster postgres17-v1
      recoveryTarget:
        targetTime: "2026-10-18T09:00:00Z" # UTC, before the bad change
    ```
11. Make sure that the change builds:
    ```bash
    kustomize build kubernetes/apps/database/cloudnative-pg/cluster
    ```
12. Commit and push the change.
13. WARNING: This step deletes the Cluster PVCs and all data on them.

    Delete the Cluster:
    ```bash
    kubectl delete cluster <cluster> -n database
    ```
14. Make Flux get the new commit:
    ```bash
    task kubernetes:reconcile
    ```
15. WARNING: Resume Flux only after you delete the Cluster. Flux must create a new Cluster, not change the running one.

    Resume the Flux Kustomization:
    ```bash
    flux resume kustomization cloudnative-pg-cluster -n database
    ```
16. Monitor the recovery. The log shows `redo done` when PostgreSQL completes the WAL replay:
    ```bash
    kubectl logs -n database job/<cluster>-1-full-recovery -f
    ```
17. Wait for `Cluster in healthy state`. Until then, the Kustomization can show a health check timeout:
    ```bash
    kubectl get cluster <cluster> -n database -w
    ```
18. Check the databases:
    ```bash
    kubectl cnpg psql <cluster> -n database -- -c '\l+'
    ```
19. Make a base backup in the new `serverName`. Until it completes, the new `serverName` has no base backup:
    ```bash
    kubectl cnpg backup <cluster> -n database
    ```
20. Keep the recovery block, without `initdb`, in `<file>`. The next recovery starts at step 5.

If the log shows `Expected empty archive`, the new `serverName` already has data in R2:

1. Do step 3.
2. Increase the version in `serverName: &currentCluster` again.
3. Do steps 11 to 15.

CNPG applies `retentionPolicy` only to the current `serverName`. The old `serverName` stays in R2 until you delete it.

#### Test a Recovery Each Quarter

This test recovers the newest backups of `postgres17` and `immich` into a scratch Cluster each quarter. The scratch Cluster has no `backup` section, so it only reads from R2. These steps use `postgres17`. The immich test uses the same steps with `immich`.

1. Make the scratch Cluster manifest from the live Cluster:
   ```bash
   kubectl get cluster postgres17 -n database -o yaml | yq '{
     "apiVersion": .apiVersion,
     "kind": .kind,
     "metadata": {"name": .metadata.name + "-restore-test", "namespace": .metadata.namespace},
     "spec": {
       "instances": 1,
       "imageName": .spec.imageName,
       "storage": .spec.storage,
       "postgresql": {
         "shared_preload_libraries": (.spec.postgresql.shared_preload_libraries // []),
         "parameters": (.spec.postgresql.parameters | with_entries(select(.key == "max_connections" or .key == "max_locks_per_transaction")))
       },
       "bootstrap": {"recovery": {"source": "source"}},
       "externalClusters": [{"name": "source", "barmanObjectStore": .spec.backup.barmanObjectStore}]
     }
   }' > /tmp/restore-test.yaml
   ```
2. Make sure that the manifest has no `backup` section. This command must print `false`:
   ```bash
   yq '.spec | has("backup")' /tmp/restore-test.yaml
   ```
3. WARNING: Do not add a `backup` section to the scratch Cluster. It would write to R2 next to the live backups.

   Create the scratch Cluster:
   ```bash
   kubectl apply -f /tmp/restore-test.yaml
   ```
4. Monitor the recovery. The `last completed transaction` line shows the time of the newest recovered change:
   ```bash
   kubectl logs -n database job/postgres17-restore-test-1-full-recovery -f
   ```
5. Wait for `Cluster in healthy state`:
   ```bash
   kubectl get cluster postgres17-restore-test -n database -w
   ```
6. Compare the databases with the live Cluster. The two lists must show the same databases:
   ```bash
   kubectl cnpg psql postgres17-restore-test -n database -- -c '\l+'
   kubectl cnpg psql postgres17 -n database -- -c '\l+'
   ```
7. For immich only, make sure that the `immich` database has the `vchord` extension:
   ```bash
   kubectl cnpg psql immich-restore-test -n database -- -d immich -c '\dx'
   ```
8. Delete the scratch Cluster. Kubernetes deletes its PVC with it:
   ```bash
   kubectl delete cluster postgres17-restore-test -n database
   ```

### Accidentally Deleted Something

Just force a Flux reconcile:

```bash
task kubernetes:reconcile
```

Flux will recreate whatever is missing from Git. After Flux recreates a deleted PVC, run `task volsync:restore APP=<app> NS=<ns> PREVIOUS=0` to replace its old bootstrap data with the newest backup.
