# codex

Codex runs in the cluster as a remote control server, so you can fix cluster issues from the ChatGPT app on your phone.
It runs next to `claude-code` so you can compare the two.
It has the same reach as `claude-code`: `cluster-admin`, `talosctl`, `gh` with push access, and the kubernetes, flux-operator, memini and Home Assistant MCP servers.
The guard is the Codex approval policy.
Codex runs with `approval_policy = "on-request"` and `sandbox_mode = "read-only"`, so a command that writes waits for your approval in the app.
`/etc/codex/requirements.toml` (from `resources/requirements.toml`) allows only these two values, so a client or a project config cannot weaken them.
Commands that match an `allow` rule in `.codex/rules/default.rules` run without a prompt.

WARNING: A command that only reads also runs without a prompt, because the sandbox allows reads.
This includes `cat /etc/talos/config`, `cat ~/.codex/auth.json` and `printenv`, which show the Talos config, the ChatGPT login and the tokens.
The output goes into the model context and the session files on the PVC.
`claude-code` asks before every command that is not on its allowlist, so Codex gives less protection here.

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

1. Ask Codex to run `kubectl get secrets -A`. Make sure that the app asks for approval.
2. Ask Codex to list pods with the kubernetes MCP server. Make sure that the app asks for approval.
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
- Codex warns that it cannot find `bubblewrap` and uses a bundled copy.
- `entrypoint.sh` replaces `~/.codex/config.toml` with `resources/config.toml` at every start. Change the file in Git, not on the pod.
- `terraform` is installed. `task terraform:cf:*` needs no `op`. `task talos:apply-node` still needs the Mac.
