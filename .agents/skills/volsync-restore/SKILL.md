---
name: volsync-restore
description: Restore the PVC of an app from a VolSync snapshot on a Task-enabled workstation, then check that the app has its data. Use it when app data is lost or corrupted, or when the owner asks for a restore.
---

The `volsync` component backs up the PVC of an app to Cloudflare R2 with Restic once a day. It keeps 7 daily, 4 weekly and 3 monthly snapshots. The tasks are in `.taskfiles/volsync/Taskfile.yml`, and `docs/src/notes/disaster-recovery.md` describes them.

## Select the execution environment

1. If you are in an in-cluster agent pod, stop and hand off the restore to the owner's workstation. The restore scales the app down, and that can be your own pod.
2. Tell the owner to open this repository on that workstation and continue this skill there.
3. Run `command -v task` on the workstation before you contact the cluster.
4. If Task is missing, stop and ask the owner to install it. Do not replace the Task workflow with direct cluster commands.

## Check before you start

5. Make sure that the app agrees with the four assumptions of the tasks:
   - The Kustomization, HelmRelease, PVC and ReplicationSource have the same name.
   - The ReplicationSource uses Restic.
   - The app is a Deployment or a StatefulSet.
   - The app has only one PVC.
6. Run `kubectl --namespace <namespace> get replicationsource <app>`. If it does not exist, stop.
7. Run `kubectl --namespace volsync-system get deployment volsync`. If it has 0 replicas, ask the owner to run `task volsync:state-resume`.
8. Run `which flux kubectl minijinja-cli`. If one is missing, stop and tell the owner.
9. If `KUBECONFIG` is not set and `kubernetes/kubeconfig` does not exist, put `KUBECONFIG=$HOME/.kube/config` in front of each `task` command.

`task` sets `KUBECONFIG` to `kubernetes/kubeconfig` only when `KUBECONFIG` is not set.

## Select the snapshot

WARNING: Do not run `task volsync:snapshot` before the restore. A new snapshot changes the `PREVIOUS` count. The retention keeps one snapshot for each day, so it can remove a good snapshot from the same day.

10. Run `task volsync:list APP=<app> NS=<namespace>`.
11. Find the snapshot to restore. The list shows the oldest snapshot first and the latest snapshot last.
12. Count `PREVIOUS` back from the last line. `PREVIOUS=0` is the latest snapshot, and `PREVIOUS=1` is the snapshot before it.
13. Tell the owner the time of the snapshot and the `PREVIOUS` value. Continue only when the owner agrees.

## Restore

WARNING: The restore replaces the data on the PVC. It deletes the files that are not in the snapshot.

14. Run `task volsync:restore APP=<app> NS=<namespace> PREVIOUS=<n>` as a background command.

    The task suspends the Flux Kustomization and HelmRelease of the app and scales the app to 0. It restores the snapshot, resumes Flux and waits for the pods. It waits up to 2 hours for the restore.
15. If the task fails, stop and tell the owner. The app can stay suspended with 0 replicas.
16. Run `kubectl --namespace <namespace> get replicationdestination,job,pod` to find the restore Job.
17. Read the events and the logs of the restore Job to find the cause.

To start the app again after a failed restore, do steps 18 to 20.

WARNING: Do not start the app while a restore Job still writes to the PVC.

18. Run `flux resume ks -n <namespace> <app>`.
19. Run `flux resume hr -n <namespace> <app>`.
20. Run `flux reconcile hr -n <namespace> <app> --force`. The task uses this command to scale the app up again.

## Check that the app has its data

21. Run `flux get ks -n <namespace> <app>` and `flux get hr -n <namespace> <app>`. Make sure that both are ready and not suspended.
22. Run `kubectl get pods -n <namespace> -l app.kubernetes.io/name=<app>`. Make sure that the pods are ready.
23. Run `kubectl logs -n <namespace> -l app.kubernetes.io/name=<app> --tail=200`. Look for errors, and for messages that the app starts with no data.
24. Find the mount path of the PVC under `persistence` in `kubernetes/apps/<namespace>/<app>/app/helmrelease.yaml`.
25. Run `kubectl --namespace <namespace> exec <pod> -- ls -la <path>`. Make sure that the files of the app are there.
26. Ask the owner to open the app and confirm that the data from the time of the snapshot is there.
