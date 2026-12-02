# Codex replaces Claude Code in the cluster

Status: draft for approval. Date: 2026-12-02.

## Intent

The owner wants to replace Claude Code with Codex. Most open-source projects that the owner uses work better with an OpenAI subscription than with a Claude subscription. The owner pays for a ChatGPT subscription and does not want to pay for an API key.

The owner must keep what the Claude setup gives today:

- A server in the cluster that the owner controls from a phone. This replaces the `claude-code` Remote Control pod.
- Repository guidance for the agent: the `AGENTS.md` file, the `ops` agent, and the `add-app`, `renovate-review` and `volsync-restore` skills.
- The AI risk assessment of each Renovate pull request in CI.

## Goals

1. Run a `codex` app in the `ai` namespace. The owner pairs a phone with it and runs cluster work from the phone.
2. Give Codex the same reach as the Claude pod: the repository, `kubectl`, `talosctl`, `gh` with push access, Terraform, and the kubernetes, flux-operator, memini and Home Assistant MCP servers.
3. Give Codex the repository guidance in Codex formats.
4. Run the risk assessment with `codex exec` on an in-cluster runner.
5. Remove the `claude-code` app after Codex has worked for one week.

## Non-goals

- No change to Hermes. Hermes stays as a second agent.
- No port of Claude plugins. The memini plugin and the other Claude plugins have no Codex equivalent. Codex uses the memini MCP server only.
- No `op` CLI in the pod. `talos:apply-node` still needs the Mac.

## Anti-goals

- The ChatGPT login token must not reach Git, logs or VolSync backups.
- The pod must not accept inbound connections.
- The agent must not run a write action on the cluster without an approval from the owner.

## Constraints

- The command `codex remote-control` is experimental. OpenAI documents phone control only for a Mac or Windows host that runs the desktop app. A Linux host is not documented. A later Codex version can break it.
- The login needs the owner once. The owner opens a device-code page and enters the sign-in check code. This step cannot run in Git.
- Pairings that are not used for a period expire. The owner pairs again after that.
- The login token lives in `~/.codex/auth.json`. The token must stay on the PVC.

## Approaches

1. The Codex desktop app on the owner's Mac connects to the pod over SSH, and the phone controls the Mac. This keeps an officially documented path, but the Mac must stay on. This fails the goal "without the Mac".
2. The owner uses `kubectl exec` into a pod that runs Codex. This is simple and has no phone access. This fails the goal of phone control.
3. The pod runs `codex remote-control --no-daemon` as its main process, and the phone pairs with it. This is the way that was tested. It is not documented by OpenAI.
4. Hermes with a ChatGPT login. Hermes already exists, but the owner prefers the Codex client for repository work.

The owner chose approach 3 after a spike. The spike pod `codex-spike` ran Codex 0.173.0 and the owner paired a phone. The phone ran a prompt. The pairing stayed valid after the daemon changed to `--no-daemon` mode. The spike also showed that `~/.codex` grew to 412 MB in a few minutes, and that Codex did not find `bubblewrap` and used a bundled copy.

## Decisions by the owner

- Replace Claude. Codex is the only agent after the removal.
- Use the ChatGPT subscription, not an API key.
- Use approach 3.

## Verified in the spike

- The approval guard reaches the phone. With `approval_policy = "on-request"` and `sandbox_mode = "read-only"`, Codex asked for write access, and the owner approved it on the phone before the file was written. The key `approval_policy = "untrusted"` is no longer valid.
- The log timestamps show the command about 65 milliseconds after the request. The owner confirmed that the prompt appeared, so the builder must not use the log timing as proof of an approval.

## Calls by the writer

The owner can change each of these.

- CI stays on Claude until a ChatGPT login works on the runner. PR 2 tries the ChatGPT login with a separate device-code login for CI, so that the pod and CI do not share one refresh token. The owner does not use an API key. If the login does not work, PR 2 does not ship and CI stays on Claude. The `claude-code` removal in PR 3 does not remove the CI use of Claude.
- The `.claude` files stay until PR 3. PR 3 moves the skills to `.agents/skills` and updates the workflow path and the `ci.yaml` path filter.
- The pod reads a new 1Password item named `codex`. The owner copies the fields from the `claude-code` item. The pod does not start until the item exists.
- PR 3 is a draft that waits for the owner after one week.
- Both agents keep `cluster-admin` and the same GitHub token during that week.
- The pod installs the same tools as the Claude pod, from the same install script.

- The image is `docker.io/library/node` with `@openai/codex` installed by an init container. The version is pinned in `tools.env` and Renovate updates it.
- The app has a `codex` PVC of 5Gi on `ceph-block` for `~/.codex`. VolSync does not back it up, as for `claude-code`.
- The pod has the `cluster-admin` role, as `claude-code` has. The guard is the Codex approval policy, with a `.codex/rules` allowlist that matches the old `.claude/settings.json` allowlist.
- The NetworkPolicy denies all ingress, as for `claude-code`.
- The CI job runs on an in-cluster runner from `actions-runner-system`, because OpenAI documents ChatGPT login in CI only for trusted runners.
- The work goes in three pull requests: the pod and repository guidance, the CI workflow, then the removal of `claude-code`.

## Left to the builder

- Check the exact key names of `config.toml`, the agent TOML files, the skills directory and the rules format against the current OpenAI documents.
- Decide the Codex sandbox mode in the pod. The pod is already the sandbox. The builder tests whether the bundled `bubblewrap` works without privilege.
- Decide how the CI job gets the login token and how it refreshes. If no safe way exists, use an API key in CI only and tell the owner.
- Port the entrypoint script, the install script and the `CLAUDE.md` writing and knowledge base rules to `AGENTS.md` or `config.toml`.
- Write the README for the new app with the bootstrap steps: device-code login, `codex remote-control --no-daemon`, and pairing.
- Delete `codex-spike` when the real app works.
