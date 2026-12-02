# codex

Codex runs in the cluster as a remote control server, so you can fix cluster issues from the ChatGPT app on your phone.
It runs next to `claude-code` so you can compare the two.
It has the same reach as `claude-code`: `cluster-admin`, `talosctl`, `gh` with push access, and the kubernetes, flux-operator, memini and Home Assistant MCP servers.
The guard is the Codex approval policy.
Codex uses the `workspace-write` sandbox by default. The sandbox allows writes in the workspace and in temporary directories.
Codex uses `on-request` approvals and sends eligible requests to automatic review.
`/etc/codex/requirements.toml` requires `on-request` and allows the `workspace-write` and `read-only` sandbox modes.
Commands that match an `allow` rule in `.codex/rules/default.rules` run without a prompt.

WARNING: A command that only reads also runs without a prompt, because the sandbox allows reads.
This includes `cat /etc/talos/config`, `cat ~/.codex/auth.json` and `printenv`, which show the Talos config, the ChatGPT login and the tokens.
The output goes into the model context and the session files on the PVC.
`claude-code` asks before every command that is not on its allowlist, so Codex gives less protection here.

The Kubernetes and Flux MCP servers run read-only. The MCP servers use the `prompt` approval mode.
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

1. Ask Codex to create a temporary file in the workspace through the sandbox.
2. Check that Codex can write the file without an approval request.
3. Ask Codex to run `test -n "$GITHUB_TOKEN" && echo set`. Make sure that it prints `set`, so `git push` and `task terraform:*` can read their tokens.
4. Ask Codex to follow the writing style in `~/.codex/AGENTS.md`. Make sure that it does, because the documents do not name this file.
5. In the app, try to change the thread to full access or to never ask. Make sure that Codex refuses, because `requirements.toml` must hold.
6. To allow MCP writes, remove `--config-dir` and its value from the kubernetes server and `--read-only` from the flux-operator server in `resources/config.toml`. Do this only after you saw an MCP write ask for approval.

## Notes

- `~/.codex` (including the login) lives on the `codex` PVC, which VolSync does not back up on purpose. If you lose it, repeat the bootstrap.
- `~/.codex` can grow to hundreds of megabytes of session data. The PVC is 5Gi.
- Pairings that you do not use for a long time expire. Run step 6 and step 7 again.
- If the login expires, run `codex login --device-auth` again.
- If you choose "always allow" in the app, Codex adds a rule to `~/.codex/rules/default.rules` on the PVC. The entrypoint does not reset it. Delete the file to remove those rules.
- The entrypoint deletes `~/home-cluster/.codex/config.toml` at every start, because a project config could weaken the approval policy.
- Codex uses its bundled bubblewrap. Talos currently blocks user namespaces, so sandboxed commands fail before they start.
- `entrypoint.sh` replaces `~/.codex/config.toml` with `resources/config.toml` at every start. Change the file in Git, not on the pod.
- `terraform` is installed. `task terraform:cf:*` needs no `op`. `task talos:apply-node` still needs the Mac.
