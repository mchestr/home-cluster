---
name: volsync-restore
description: Restore the PVC of an app from a VolSync snapshot with direct cluster commands, then check that the app has its data. Use it when app data is lost or corrupted, or when the owner asks for a restore.
---

The `volsync` component backs up the PVC of an app to Cloudflare R2 with Restic once a day. It keeps 7 daily, 4 weekly and 3 monthly snapshots. The templates are in `.taskfiles/volsync/templates`, and `docs/src/notes/disaster-recovery.md` describes them.

## Check before you start

1. Run `test -n "${KUBECONFIG:-}" && test -r "$KUBECONFIG"`. If it fails, ask the owner to select the intended kubeconfig.
2. Make sure that the app agrees with the four restore assumptions:
   - The Kustomization, HelmRelease, PVC and ReplicationSource have the same name.
   - The ReplicationSource uses Restic.
   - The app is a Deployment or a StatefulSet.
   - The app has only one PVC.
3. Run `kubectl --namespace <namespace> get replicationsource <app>`. If it does not exist, stop.
4. Run `kubectl --namespace volsync-system get deployment volsync`. If it has 0 replicas, ask the owner before you resume VolSync:
   - Run `flux --namespace volsync-system resume kustomization volsync`.
   - Run `flux --namespace volsync-system resume helmrelease volsync`.
   - Run `kubectl --namespace volsync-system scale deployment volsync --replicas 2`.
5. Run `which flux jq kubectl minijinja-cli`. If one is missing, stop and tell the owner.

## Select the snapshot

WARNING: Do not trigger a new snapshot before the restore. A new snapshot changes the `PREVIOUS` count and can remove a good snapshot.

6. Ask the owner to approve creation of the snapshot-list Job. Then run these commands from the repository root:

```sh
set -euo pipefail
export APP=<app> NS=<namespace>
job="${APP}-list-snapshots"
cleanup_listing() {
  kubectl --namespace "$NS" delete job "$job" --ignore-not-found >/dev/null
}
trap cleanup_listing EXIT
minijinja-cli --config-file .minijinja.toml .taskfiles/volsync/templates/list.yaml.j2 \
  | kubectl apply --server-side --filename -
job_found=false
for _ in $(seq 12); do
  if kubectl --namespace "$NS" get "job/$job" >/dev/null 2>&1; then
    job_found=true
    break
  fi
  sleep 5
done
[ "$job_found" = true ]
if ! kubectl --namespace "$NS" wait "job/$job" --for condition=complete --timeout=1m; then
  kubectl --namespace "$NS" logs "job/$job" --container list || true
  exit 1
fi
kubectl --namespace "$NS" logs "job/$job" --container list
```

7. Find the snapshot to restore. The list shows the oldest snapshot first and the latest snapshot last.
8. Count `PREVIOUS` back from the last line. `PREVIOUS=0` is the latest snapshot, and `PREVIOUS=1` is the snapshot before it.
9. Tell the owner the snapshot time and `PREVIOUS` value. Ask for approval to suspend the app and restore that snapshot.

## Restore

WARNING: The restore replaces the data on the PVC. It deletes the files that are not in the snapshot.

10. Run this script as a background command from the repository root:

```sh
set -euo pipefail
export APP=<app> NS=<namespace> PREVIOUS=<n>
suspended=false
restore_job="volsync-dst-$APP-manual"

recover_on_failure() {
  rc=$?
  trap - EXIT
  if [ "$rc" -ne 0 ] && [ "$suspended" = true ]; then
    set +e
    destination=$(kubectl --namespace "$NS" get "replicationdestination/$APP-manual" \
      --ignore-not-found --output=name)
    destination_status=$?
    job=$(kubectl --namespace "$NS" get "job/$restore_job" --ignore-not-found --output=name)
    job_status=$?
    if [ "$destination_status" -eq 0 ] && [ "$job_status" -eq 0 ] && \
        [ -z "$destination" ] && [ -z "$job" ]; then
      if [ "$controller" = cronjob ]; then
        kubectl --namespace "$NS" patch "cronjob/$APP" --type merge --patch '{"spec":{"suspend":false}}'
      fi
      flux --namespace "$NS" resume kustomization "$APP"
      flux --namespace "$NS" resume helmrelease "$APP"
      flux --namespace "$NS" reconcile helmrelease "$APP" --force
    fi
  fi
  exit "$rc"
}
trap recover_on_failure EXIT

controller=""
for kind in deployment statefulset cronjob; do
  if kubectl --namespace "$NS" get "$kind/$APP" >/dev/null 2>&1; then
    controller=$kind
    break
  fi
done
test -n "$controller"
selector=$(kubectl --namespace "$NS" get "$controller/$APP" --output=json \
  | jq --raw-output '(.spec.selector.matchLabels // .spec.jobTemplate.spec.template.metadata.labels) | to_entries | map("\(.key)=\(.value)") | join(",")')
test -n "$selector"

export CLAIM ACCESS_MODES STORAGE_CLASS_NAME PUID PGID
CLAIM=$(kubectl --namespace "$NS" get "replicationsource/$APP" --output=jsonpath='{.spec.sourcePVC}')
ACCESS_MODES=$(kubectl --namespace "$NS" get "replicationsource/$APP" --output=jsonpath='{.spec.restic.accessModes}')
STORAGE_CLASS_NAME=$(kubectl --namespace "$NS" get "replicationsource/$APP" --output=jsonpath='{.spec.restic.storageClassName}')
PUID=$(kubectl --namespace "$NS" get "replicationsource/$APP" --output=jsonpath='{.spec.restic.moverSecurityContext.runAsUser}')
PGID=$(kubectl --namespace "$NS" get "replicationsource/$APP" --output=jsonpath='{.spec.restic.moverSecurityContext.runAsGroup}')
existing_destination=$(kubectl --namespace "$NS" get "replicationdestination/$APP-manual" \
  --ignore-not-found --output=name)
[ -z "$existing_destination" ]
ks_suspended=$(kubectl --namespace "$NS" get "kustomization/$APP" --output=jsonpath='{.spec.suspend}')
hr_suspended=$(kubectl --namespace "$NS" get "helmrelease/$APP" --output=jsonpath='{.spec.suspend}')
[ "${ks_suspended:-false}" != true ]
[ "${hr_suspended:-false}" != true ]

flux --namespace "$NS" suspend kustomization "$APP"
suspended=true
flux --namespace "$NS" suspend helmrelease "$APP"
if [ "$controller" = cronjob ]; then
  kubectl --namespace "$NS" patch "cronjob/$APP" --type merge --patch '{"spec":{"suspend":true}}'
else
  kubectl --namespace "$NS" scale "$controller/$APP" --replicas 0
fi

if [ "$controller" = cronjob ]; then
  for _ in $(seq 60); do
    pods=$(kubectl --namespace "$NS" get pods --selector="$selector" \
      --field-selector=status.phase!=Succeeded,status.phase!=Failed --output=name)
    [ -z "$pods" ] && break
    sleep 5
  done
  [ -z "$pods" ]
else
  kubectl --namespace "$NS" wait pod --for=delete --selector="$selector" --timeout=5m
fi

minijinja-cli --config-file .minijinja.toml .taskfiles/volsync/templates/replicationdestination.yaml.j2 \
  | kubectl apply --server-side --filename -
job_found=false
for _ in $(seq 120); do
  if kubectl --namespace "$NS" get "job/$restore_job" >/dev/null 2>&1; then
    job_found=true
    break
  fi
  sleep 5
done
if [ "$job_found" = false ]; then
  kubectl --namespace "$NS" delete "replicationdestination/$APP-manual"
  exit 1
fi
kubectl --namespace "$NS" wait "job/$restore_job" --for=condition=complete --timeout=120m
kubectl --namespace "$NS" delete "replicationdestination/$APP-manual"

if [ "$controller" = cronjob ]; then
  kubectl --namespace "$NS" patch "cronjob/$APP" --type merge --patch '{"spec":{"suspend":false}}'
fi
flux --namespace "$NS" resume kustomization "$APP"
flux --namespace "$NS" resume helmrelease "$APP"
flux --namespace "$NS" reconcile helmrelease "$APP" --force
suspended=false
if [ "$controller" != cronjob ]; then
  kubectl --namespace "$NS" wait pod --for=condition=ready --selector="$selector" --timeout=5m
fi
```

11. If no restore Job appears within 10 minutes, the script removes the destination and safely resumes the app.
12. Run `kubectl --namespace <namespace> get replicationdestination,job,pod` to find the restore Job.
13. Read the events and the logs of the restore Job to find the cause.

To start the app again after a failed restore, do steps 14 to 19.

WARNING: Do not start the app while a restore Job still writes to the PVC.

14. Run `kubectl --namespace <namespace> delete replicationdestination <app>-manual --ignore-not-found`.
15. Run `kubectl --namespace <namespace> get job/volsync-dst-<app>-manual --ignore-not-found --output=name` until it prints nothing.
16. If the app is a CronJob, run `kubectl --namespace <namespace> patch cronjob <app> --type merge --patch '{"spec":{"suspend":false}}'`.
17. Run `flux resume ks -n <namespace> <app>`.
18. Run `flux resume hr -n <namespace> <app>`.
19. Run `flux reconcile hr -n <namespace> <app> --force`.

## Check that the app has its data

20. Run `flux get ks -n <namespace> <app>` and `flux get hr -n <namespace> <app>`. Make sure that both are ready and not suspended.
21. Run `kubectl get pods -n <namespace> -l app.kubernetes.io/name=<app>`. Make sure that the pods are ready.
22. Run `kubectl logs -n <namespace> -l app.kubernetes.io/name=<app> --tail=200`. Look for errors, and for messages that the app starts with no data.
23. Find the mount path of the PVC under `persistence` in `kubernetes/apps/<namespace>/<app>/app/helmrelease.yaml`.
24. Run `kubectl --namespace <namespace> exec <pod> -- ls -la <path>`. Make sure that the files of the app are there.
25. Ask the owner to open the app and confirm that the data from the time of the snapshot is there.
