# claude-code

Claude Code running in the cluster as a [Remote Control](https://code.claude.com/docs/en/remote-control.md)
server, so cluster issues can be fixed from claude.ai/code or the Claude app
without the Mac. It has the same reach as a local session: `cluster-admin`,
talosctl, gh with push access, and the kubernetes, flux-operator, memini and
Home Assistant MCP servers. The guard is the permission mode: sessions start in
auto mode, so the repo's `.claude/settings.json` allowlist runs straight away,
its `ask` rules still prompt in the app, and the auto-mode classifier approves
or blocks everything else. If auto mode isn't available to a session, Claude
Code starts it in manual mode, where anything outside the allowlist waits for
approval.

It has its own login, PVC, app Secret and 1Password item. It shares
`memini-secret` and the 1Password items for the Cloudflare, 1Password Connect
and Terraform Cloud tokens with other apps, so rotating those credentials
affects them too. Claude reads the repository skills through `.claude/skills`,
a link to `.agents/skills`.

## Guards

- In auto mode, the classifier approves ordinary read-only `kubectl` and
  `flux` commands without a prompt. They aren't on the allowlist, because an
  allow rule skips the classifier and a wildcard can't stop a flag like
  `--server`, which would send the pod's cluster-admin token to another host.
  Only argument-free reads such as `kubectl cluster-info` are allowlisted.
- These always ask, even in auto mode: any `kubectl` command that mentions
  secrets, `config view`, `--raw`, `--server` or `-s`; `get` or `describe` with
  `-f`/`--filename` or `-k`/`--kustomize` (wherever the verb sits), which can select a Secret
  indirectly; output templates read from a file (`go-template-file`,
  `jsonpath-file`, `templatefile`); and `flux` with `--server`. The match is on
  text, so a harmless flag like `--field-selector` also asks.
- The kubernetes and flux-operator MCP servers start read-only, so they always
  use the pod's own cluster. The kubernetes server can't read Secrets at all.
  Its pod, event and log tools are allowlisted, and the classifier decides on
  its generic resource reads. The flux-operator resource read still asks.
- The entrypoint starts Remote Control only after a fresh fetch of
  `origin/main`, and only when `.claude/settings.json` in the main checkout
  matches it. Otherwise it logs why and sleeps. A GitHub outage keeps Remote
  Control stopped until a restart can fetch.
- Approvals come only from that file. On each start the entrypoint deletes the
  repository's `.claude/settings.local.json`, where "always allow" answers are
  saved, and drops permission rules and hooks from `~/.claude/settings.json`.
- No marketplace plugins are installed. Plugin hooks run code without an
  approval prompt, with the pod's cluster-admin access. On each start the
  entrypoint deletes `~/.claude/plugins`, the plugin and marketplace entries in
  `~/.claude/settings.json`, and the memini token file that the memini plugin
  of earlier versions wrote. memini is a plain HTTP MCP server that reads
  `MEMINI_API_KEY` from the environment.
- Only the app container gets the Kubernetes API token. The `install-tools`
  init container mounts only `~/.local/bin`, and downloads the pinned releases
  with `curl` over verified HTTPS into a staging file before it replaces a tool.
  A restart reuses a tool when its record in `~/.local/bin/.installed` matches
  the pinned version and the binary's SHA-256, so it needs no download.

## Prerequisites

1Password item `claude-code` with:

- `GITHUB_TOKEN`: fine-grained PAT on `mchestr/home-cluster`, contents and pull
  requests read/write.
- `TALOSCONFIG`: contents of the admin `~/.talos/config`.
- `HASS_TOKEN`: long-lived access token of a non-admin Home Assistant user, for
  the Home Assistant MCP server (`/api/mcp/assist`, which serves only the
  entities exposed to Assist). Without this field the ExternalSecret does not
  sync and the pod cannot start; an empty value skips the server.

## One-time bootstrap

Remote Control needs a full claude.ai login (a `claude setup-token` token is
rejected) and an interactive first run. Until `~/.remote-control-ready` exists
the pod only sleeps.

```sh
kubectl exec -it -n ai deploy/claude-code -- bash
claude auth login                              # claude.ai account, paste the code
cd ~/home-cluster && claude remote-control     # answer y (enable) and y (trust), then Ctrl-C
touch ~/.remote-control-ready
exit
kubectl rollout restart -n ai deploy/claude-code
```

The session then shows up as `home-cluster` in claude.ai/code and the app; new
sessions started from there each get their own git worktree.

## Notes

- The VolSync component creates the 20Gi `claude-code` PVC for all of
  `/home/claude`, including `~/.claude`, the repository checkouts and worktrees.
  VolSync uses Restic to encrypt the whole PVC backup in Cloudflare R2. The
  backup includes the claude.ai login.
- If only the PVC is lost, its replacement uses the existing bootstrap
  snapshot, not the newest R2 backup. Once the new claim is bound, pause
  backups with
  `kubectl -n ai patch replicationsource claude-code --type merge -p '{"spec":{"paused":true}}'`
  and wait until no `volsync-src-claude-code` pod is running (a paused Job
  stops its pods but never completes), so the snapshot numbers can't shift. Then run `task volsync:list APP=claude-code NS=ai` and pick the newest
  backup from before the loss, since a scheduled backup may already hold the
  replacement's data. Restore it with
  `task volsync:restore APP=claude-code NS=ai PREVIOUS=<n>`, where `0` is the
  newest snapshot and `1` the one before it. Once the data checks out, set
  `paused` back to `false`. Run all of this from a workstation, not the
  `claude-code` pod, because the task scales that deployment to zero.
- If the login expires, sessions stop making progress: exec in and run
  `claude auth login` again.
- Remote Control refuses to start if `ANTHROPIC_API_KEY`,
  `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` or
  `DISABLE_GROWTHBOOK` is set.
- `terraform` is installed. The ExternalSecret also copies
  `CLOUDFLARE_TERRAFORM_TOKEN` (item `cloudflare`), `OP_CONNECT_TOKEN` (item
  `1password`) and `TERRAFORM_TOKEN` (item `terraform`, as
  `TF_TOKEN_app_terraform_io`) from the vault, so `task terraform:cf:*` needs
  no `op`.
- No `op` CLI, so `talos:apply-node` (`op inject`) still needs the Mac.
