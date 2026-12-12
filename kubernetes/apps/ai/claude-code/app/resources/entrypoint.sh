#!/usr/bin/env bash
# Starts the Remote Control server. Every step is idempotent.
set -euo pipefail
umask 077

REPO="$HOME/home-cluster"
KB="$HOME/knowledgebase"
. /scripts/tools.env

# Self-updating after the first install.
if ! command -v claude >/dev/null; then
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    https://claude.ai/install.sh | bash
fi

install -D -m 600 /scripts/kubeconfig.yaml "$HOME/.kube/config"
install -D -m 644 /scripts/CLAUDE.md "$HOME/.claude/CLAUDE.md"
# Attribution off and the knowledge base readable from every session. Approvals come only
# from the repository's .claude/settings.json, so drop any user-level permission rules,
# permission mode and hooks that sessions saved on the PVC.
node -e '
  const fs = require("fs"), home = process.env.HOME, p = home + "/.claude/settings.json";
  let s = {}; try { s = JSON.parse(fs.readFileSync(p, "utf8")); } catch {}
  s.attribution = { commit: "", pr: "" };
  s.permissions = { additionalDirectories: [home + "/knowledgebase"] };
  delete s.hooks;
  fs.writeFileSync(p, JSON.stringify(s, null, 2) + "\n");
'

git config --global user.name "Mike Chester"
git config --global user.email "mike@chester.io"
# git push via GITHUB_TOKEN.
gh auth setup-git --hostname github.com >/dev/null || echo "claude-code: GitHub credential setup failed" >&2

# Refresh origin/main on each start. Only a clean main checkout can advance.
# Returns 1 when origin/main could not be refreshed from the configured repository.
sync_repo() {
  local directory=$1 url=$2 name=${1##*/} changes
  local -x GIT_TERMINAL_PROMPT=0
  local -a repo_git=(git -c core.hooksPath=/dev/null -C "$directory")

  if [[ ! -e "$directory/.git" ]]; then
    git -c core.hooksPath=/dev/null clone --branch main "$url" "$directory"
    return $?
  fi
  if [[ $("${repo_git[@]}" remote get-url origin) != "$url" ]]; then
    echo "claude-code: skipping $name sync because origin differs from the configured repository" >&2
    return 1
  fi
  if ! "${repo_git[@]}" fetch --quiet --no-tags --no-recurse-submodules origin '+refs/heads/main:refs/remotes/origin/main'; then
    echo "claude-code: $name fetch failed" >&2
    return 1
  fi
  if [[ $("${repo_git[@]}" symbolic-ref --quiet HEAD) != refs/heads/main ]]; then
    echo "claude-code: preserving the $name checkout outside main"
    return 0
  fi
  if ! changes=$("${repo_git[@]}" status --porcelain --untracked-files=normal --ignore-submodules=none); then
    echo "claude-code: could not check for local changes in $name, skipping the update" >&2
    return 0
  fi
  if [[ -n $changes ]]; then
    echo "claude-code: preserving local changes in $name"
    return 0
  fi
  if ! "${repo_git[@]}" merge-base --is-ancestor HEAD refs/remotes/origin/main; then
    echo "claude-code: preserving local commits in $name"
    return 0
  fi
  if ! "${repo_git[@]}" merge --quiet --ff-only --no-overwrite-ignore refs/remotes/origin/main; then
    echo "claude-code: could not fast-forward $name, using the existing checkout" >&2
  fi
}

sync_repo "$KB" https://github.com/mchestr/knowledgebase.git || echo "claude-code: using the existing knowledge base checkout" >&2

# The approval allowlist is the repository's .claude/settings.json. Start Remote Control
# only after a fresh fetch, and only on a checkout whose allowlist matches origin/main.
if ! sync_repo "$REPO" https://github.com/mchestr/home-cluster.git; then
  echo "claude-code: could not refresh home-cluster from GitHub; restart once it is reachable" >&2
  exec sleep infinity
fi
if ! git -C "$REPO" cat-file -e refs/remotes/origin/main:.claude/settings.json 2>/dev/null; then
  echo "claude-code: origin/main has no .claude/settings.json; not starting" >&2
  exec sleep infinity
fi
# "Always allow" answers land in the untracked settings.local.json. Start from none.
rm -f -- "$REPO/.claude/settings.local.json"
if ! git -C "$REPO" diff --quiet refs/remotes/origin/main -- .claude/settings.json; then
  echo "claude-code: .claude/settings.json in $REPO differs from origin/main; fix the checkout and restart" >&2
  exec sleep infinity
fi

# register_mcp <name> <expected line of "claude mcp get"> <arguments for "claude mcp add -s user">
# A changed definition replaces the registered entry.
register_mcp() {
  local name=$1 expected=$2 registered
  shift 2
  registered=$(claude mcp get "$name" 2>/dev/null || true)
  if ! grep -qxF "$expected" <<<"$registered"; then
    claude mcp remove -s user "$name" >/dev/null 2>&1 || true
    claude mcp add -s user "$@" || echo "WARN: MCP server $name registration failed" >&2
  fi
}

# Both cluster MCP servers start read-only. The version is pinned in tools.env.
kubernetes_mcp="kubernetes-mcp-server@$KUBERNETES_MCP_SERVER_VERSION"
register_mcp kubernetes "  Args: -y --ignore-scripts $kubernetes_mcp --config /scripts/kubernetes-mcp-server.toml" \
  kubernetes -- npx -y --ignore-scripts "$kubernetes_mcp" --config /scripts/kubernetes-mcp-server.toml
register_mcp flux-operator "  Args: serve --read-only" \
  flux-operator -- flux-operator-mcp serve --read-only

# HTTP servers. claude expands each header on connect, so no token is written to ~/.claude.json.
memini_mcp_url="$MEMINI_BASE_URL/mcp"
register_mcp memini "  URL: $memini_mcp_url" \
  --transport http memini "$memini_mcp_url" --header "Authorization: Bearer \${MEMINI_API_KEY}"
# Home Assistant only with HASS_TOKEN (a non-admin user's token, which /api/mcp/assist admits).
if [ -n "${HASS_TOKEN:-}" ]; then
  hass_mcp_url=http://home-assistant.default.svc.cluster.local:8123/api/mcp/assist
  register_mcp home-assistant "  URL: $hass_mcp_url" \
    --transport http home-assistant "$hass_mcp_url" --header "Authorization: Bearer \${HASS_TOKEN}"
elif claude mcp get home-assistant >/dev/null 2>&1; then
  claude mcp remove -s user home-assistant >/dev/null \
    || echo "WARN: could not remove the home-assistant MCP server without HASS_TOKEN" >&2
fi

# No marketplace plugins: their hooks run outside the approval prompts. Remove the
# copies that earlier versions of this script installed, and the token memini stored.
for plugin in memini@memini commit-commands@claude-code-plugins home-assistant-skills@home-assistant-skills impeccable@impeccable; do
  if claude plugin list 2>/dev/null | grep -qF "$plugin"; then
    claude plugin uninstall "$plugin" >/dev/null 2>&1 || echo "WARN: plugin $plugin removal failed" >&2
  fi
done
rm -f -- "$HOME/.config/memini/credentials"

# Idle until the interactive bootstrap in README.md is done.
if [ ! -f "$HOME/.remote-control-ready" ]; then
  echo "claude-code: not bootstrapped; see kubernetes/apps/ai/claude-code/README.md"
  exec sleep infinity
fi

cd "$REPO"

exec > >(perl /scripts/log-filter.pl) 2>&1
# Non-allowlisted tool calls wait for approval in the app.
exec claude remote-control \
  --name home-cluster \
  --spawn worktree \
  --permission-mode default
