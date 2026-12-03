# codex

Codex runs in the cluster as a remote control server, so you can fix cluster issues from the ChatGPT app on your phone.
It runs next to `claude-code` so you can compare the two.
It has the same reach as `claude-code`: `cluster-admin`, `talosctl`, `gh` with push access, and the kubernetes, flux-operator, memini and Home Assistant MCP servers.
The pod is the sandbox, so Codex runs with `sandbox_mode = "danger-full-access"` and `approval_policy = "on-request"`.
The Codex sandbox cannot start on Talos: the kernel sets `user.max_user_namespaces` to 0, and the default seccomp filter probably blocks new namespaces too.
Before this change every sandboxed command failed and then asked for approval, so most commands asked.
`/etc/codex/requirements.toml` (from `resources/requirements.toml`) allows `on-request` approvals and the sandbox modes `danger-full-access` and `read-only`. Codex does not start unless `read-only` is in the list. A client or a project config cannot choose a mode that is not listed.

The guard is the list of `prompt` rules in `.codex/rules/default.rules`.
A command asks for approval in the app only when a rule matches it or when the model chooses to ask.
The rules cover `kubectl` writes and `kubectl get secret`, `flux`, `helm`, `talosctl` and `terraform` changes, any `task`, `git push`, `git reset --hard`, `gh pr merge`, `gh api`, `rm -r`, `printenv`, `env` and `cat` of the Talos config and the ChatGPT login.

WARNING: Any command that no rule matches runs without a prompt, with the full reach of the pod.
A prefix rule cannot see a flag in the middle of a command or tell `cat README.md` from `head /etc/talos/config`, so a command that is not listed can still change the cluster or show a token.
`claude-code` asks before every command that is not on its allowlist, so Codex gives less protection here.
Add a rule when you find a command that must ask.

The kubernetes and flux-operator MCP servers start read-only, and every MCP tool call has `default_tools_approval_mode = "prompt"`.
The Codex documents do not say that an MCP write waits for approval under `on-request`, so you must prove it before you allow MCP writes.

`codex remote-control` is an experimental command.
OpenAI documents phone control only for a Mac or Windows host, so a new Codex version can break this app.

## Prerequisites

The 1Password item `codex` has these fields:

- `GITHUB_TOKEN`: fine-grained PAT on `mchestr/home-cluster`, contents and pull requests read/write.
- `TALOSCONFIG`: contents of the admin `~/.talos/config`.
- `HASS_TOKEN`: long-lived access token of a non-admin Home Assistant user. An empty value skips the Home Assistant MCP server.

The pod does not start without this item.
The ExternalSecret also copies the Cloudflare, 1Password Connect and Terraform Cloud tokens from the items that `claude-code` uses.

## Dot queue

The worker checks the private `mchestr/dot-queue` repository every 30 seconds. It accepts a Codex file probe or a read-only Kubernetes health check.

1. Save an Issues read/write token in the `TOKEN` field of the `dot-queue` item in the `kubernetes` vault.
2. Grant the dot's GitHub plugin access to `mchestr/dot-queue`.
3. Ask the dot to check the cluster's health.

For a health check, the dot submits `job: cluster-health`. The worker reads nodes and pods from the `home` cluster and posts the result for the dot.

The Codex volume stores the job state across pod restarts. If a probe stops for approval, the worker reports the stop in the issue.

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
4. Ask Codex to list pods with the kubernetes MCP server. Make sure that the app asks for approval.
5. Ask Codex to run `test -n "$GITHUB_TOKEN" && echo set`. Make sure that it prints `set`, so `git push` and `task terraform:*` can read their tokens.
6. Ask Codex to follow the writing style in `~/.codex/AGENTS.md`. Make sure that it does, because the documents do not name this file.
7. In the app, try to change the thread to a sandbox or to never ask. Make sure that Codex refuses, because `requirements.toml` must hold.
8. To allow MCP writes, remove `--config-dir` and its value from the kubernetes server and `--read-only` from the flux-operator server in `resources/config.toml`. Do this only after you saw an MCP write ask for approval.

## Notes

- `~/.codex` lives on the `codex` PVC. VolSync uses Restic to encrypt the backup in Cloudflare R2. The backup includes the ChatGPT login.
- `~/.codex` can grow to hundreds of megabytes of session data. The PVC is 5Gi.
- Pairings that you do not use for a long time expire. Run step 6 and step 7 again.
- If the login expires, run `codex login --device-auth` again.
- If you choose "always allow" in the app, Codex adds a rule to `~/.codex/rules/default.rules` on the PVC. The entrypoint does not reset it. Delete the file to remove those rules.
- The entrypoint deletes `~/home-cluster/.codex/config.toml` at every start, because a project config could weaken the approval policy.
- Codex warns that it cannot find `bubblewrap`. The warning is harmless, because the sandbox is off.
- Codex starts tools by their full path, for example `/home/codex/.local/bin/kubectl`. Each rule names both the short name and the full path.
- `entrypoint.sh` replaces `~/.codex/config.toml` with `resources/config.toml` at every start. Change the file in Git, not on the pod.
- `terraform` is installed. `task terraform:cf:*` needs no `op`. `task talos:apply-node` still needs the Mac.
