# codex

Codex runs in the cluster as a remote control server, so you can fix cluster issues from the ChatGPT app on your phone.
The Codex container has `cluster-admin` access, Talos credentials, and GitHub push access.
It connects to the Kubernetes, Flux Operator, memini, and Home Assistant MCP servers.
The pod is the sandbox, so Codex runs with `sandbox_mode = "danger-full-access"` and `approval_policy = "on-request"`.
The Codex sandbox cannot start on Talos: the kernel sets `user.max_user_namespaces` to 0, and the default seccomp filter probably blocks new namespaces too.
Before this change every sandboxed command failed and then asked for approval, so most commands asked.
`/etc/codex/requirements.toml` (from `resources/requirements.toml`) allows `on-request` approvals and the sandbox modes `danger-full-access` and `read-only`. Codex does not start unless `read-only` is in the list. A client or a project config cannot choose a mode that is not listed.

The guard is the list of `prompt` rules in `.codex/rules/default.rules`.
A command asks for approval in the app only when a rule matches it or when the model chooses to ask.
The rules cover `kubectl` writes and `kubectl get secret`, `flux`, `helm`, `talosctl` and `terraform` changes, `git push`, `git reset --hard`, `gh pr merge`, `gh api`, `rm -r`, `printenv`, `env` and `cat` of the Talos config and the ChatGPT login.
The Task rule stays as rollback protection, although the container does not install Task.

WARNING: Any command that no rule matches runs without a prompt, with the full reach of the pod.
A prefix rule cannot see a flag in the middle of a command or tell `cat README.md` from `head /etc/talos/config`, so a command that is not listed can still change the cluster or show a token.
Add a rule when you find a command that must ask.

Routine shell reads such as `kubectl get pods`, `kubectl logs`, and `flux get kustomizations` run without approval.
Use verb-first commands such as `flux get kustomizations -n ai` for namespaced reads.
Managed rules prompt for `flux reconcile` and for Flux commands starting with a separate `-n` or `--namespace` argument.
The pod loads these rules from `requirements.toml` for every checkout.
The Kubernetes and Flux Operator MCP servers start read-only.
Codex skips approval for the listed pod, node, event, log, metrics, API discovery, and Flux status and documentation tools.
Each listed tool must also report that it is read-only.
Other MCP tools still ask for approval, including generic resource reads, host logs, and kubeconfig access.

The pod runs `codex app-server --listen unix:// --remote-control` in the foreground.
The pairing CLI reads the standard socket at `~/.codex/app-server-control/app-server-control.sock`.
On Linux, Codex publishes that path as a symlink to a private Unix socket in `/tmp` and refreshes it at startup.
The home PVC preserves the login and pairings across pod replacements. Kubernetes gives each pod a fresh `/tmp`.

Codex Remote Control is experimental.
OpenAI documents phone control only for a Mac or Windows host, so a new Codex version can break this app.

## Prerequisites

The 1Password item `codex` has these fields:

- `GITHUB_TOKEN`: fine-grained PAT on `mchestr/home-cluster`, contents and pull requests read/write.
- `TALOSCONFIG`: contents of the admin `~/.talos/config`.
- `HASS_TOKEN`: long-lived access token of a non-admin Home Assistant user. An empty value skips the Home Assistant MCP server.

The pod does not start without this item.
The ExternalSecret also copies the Cloudflare, 1Password Connect and Terraform Cloud tokens from their 1Password items.

## One-time bootstrap

Until `~/.codex/auth.json` exists, the pod only sleeps and prints `codex: not logged in`.

1. Run `kubectl exec -it -n ai deploy/codex -- bash`.
2. Run `codex login --device-auth`.
3. Open the link, sign in with the ChatGPT account, and enter the one-time code and the sign-in check code.
4. Run `exit`.
5. Run `kubectl rollout restart -n ai deploy/codex`.
6. Run `kubectl exec -n ai deploy/codex -- codex remote-control pair`.
7. In the ChatGPT app, enter the pairing code by hand. The machine name is `codex`.

## Test after deploy

1. Ask Codex to list the files in the repository. Make sure that it runs without an approval request.
2. Ask Codex to run `kubectl get secrets -n ai`. Make sure that the app asks for approval.
3. Ask Codex to run `git push` on a test branch. Make sure that the app asks for approval.
4. Check that the Kubernetes MCP server lists pods without an approval request.
5. Check that the Flux Operator MCP server reports Flux instance status without an approval request.
6. Check that a generic Kubernetes MCP resource lookup asks for approval.
7. Request `flux reconcile kustomization --help` in a fresh remote control thread.
8. Decline the approval request.
9. Ask Codex to run `test -n "$GITHUB_TOKEN" && echo set`. Make sure that it prints `set`, so `git push` can read its token.
10. Ask Codex to follow the writing style in `~/.codex/AGENTS.md`. Make sure that it does, because the documents do not name this file.
11. In the app, try to change the thread to a sandbox or to never ask. Make sure that Codex refuses, because `requirements.toml` must hold.

WARNING: The Kubernetes and Flux Operator MCP servers use the Codex container's cluster-admin credentials.
Only enable MCP writes after you verify that the app requests approval for a write.

1. Set `read_only = false` in `resources/kubernetes-mcp-server.toml` to enable Kubernetes MCP writes.
2. Remove `--read-only` from the Flux Operator arguments in `resources/config.toml` to enable Flux Operator MCP writes.

## Tool updates

The installer mounts only the tool directory from the home volume. Only the Codex container receives the Kubernetes API token.
Each new pod downloads the pinned Linux amd64 releases over HTTPS and replaces each executable after extraction.
Renovate updates native tool versions and the two npm package versions in `resources/tools.env`.
The Codex startup check runs the installer in the application image.

Flux manages the scripts ConfigMap separately from the Helm release.
To roll back an installer change, revert both the scripts and their container image together in Git.

## Direct operations

Run Cloudflare Terraform from `terraform/cloudflare`.

1. Run `terraform init`.
2. Run `kubectl -n external-secrets port-forward svc/onepassword 8080:8080` in a second shell.
3. Run `terraform plan` or `terraform apply` with these arguments:

```sh
-var "cloudflare_api_token=$CLOUDFLARE_TERRAFORM_TOKEN" \
-var "onepassword_url=http://127.0.0.1:8080" \
-var "onepassword_token=$OP_CONNECT_TOKEN"
```

4. Stop the port-forward with `Ctrl-C` after Terraform exits.

The Codex pod does not run VolSync restores. Use the `volsync-restore` skill to hand the restore to a Task-enabled workstation.

## Notes

- `~/.codex` lives on the `codex` PVC. VolSync uses Restic to encrypt the backup in Cloudflare R2. The backup includes the ChatGPT login.
- `~/.codex` can grow to hundreds of megabytes of session data. The PVC is 5Gi.
- Pairings that you do not use for a long time expire. Run step 6 and step 7 again.
- If the login expires, run `codex login --device-auth` again.
- If you choose "always allow" in the app, Codex adds a rule to `~/.codex/rules/default.rules` on the PVC. The entrypoint does not reset it. Delete the file to remove those rules.
- Startup fetches `origin/main` for both repositories. It fast-forwards a clean `main` checkout when possible and logs skipped updates.
- Startup preserves project configuration and local work. Codex enforces the approval and sandbox limits from `/etc/codex/requirements.toml`.
- Codex warns that it cannot find `bubblewrap`. The warning is harmless, because the sandbox is off.
- Codex starts tools by their full path, for example `/home/codex/.local/bin/kubectl`. Each rule names both the short name and the full path.
- `entrypoint.sh` replaces `~/.codex/config.toml` with `resources/config.toml` at every start. Change the file in Git, not on the pod.
- `terraform` is installed. Talos config rendering still needs the Mac.
