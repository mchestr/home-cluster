#!/usr/bin/env bash
# Starts the Codex remote control server. Every step is idempotent.
set -euo pipefail
umask 077

REPO="$HOME/home-cluster"
KB="$HOME/knowledgebase"
. /scripts/tools.env

if [[ ! -s /etc/codex/requirements.toml ]] || ! cmp -s /scripts/requirements.toml /etc/codex/requirements.toml; then
  echo "codex: the managed requirements are missing or differ from the ConfigMap" >&2
  exit 1
fi

install -D -m 600 /scripts/kubeconfig.yaml "$HOME/.kube/config"
install -D -m 644 /scripts/AGENTS.md "$HOME/.codex/AGENTS.md"

git config --global user.name "Mike Chester"
git config --global user.email "mike@chester.io"
# git push via GITHUB_TOKEN.
gh auth setup-git --hostname github.com >/dev/null || echo "codex: GitHub credential setup failed" >&2

# Refresh origin/main on each start. Only a clean main checkout can advance.
sync_repo() {
  local directory=$1 url=$2 name=${1##*/} changes
  local -x GIT_TERMINAL_PROMPT=0
  local -a repo_git=(git -c core.hooksPath=/dev/null -C "$directory")

  if [[ ! -e "$directory/.git" ]]; then
    git -c core.hooksPath=/dev/null clone --branch main "$url" "$directory"
    return $?
  fi
  if [[ $("${repo_git[@]}" remote get-url origin) != "$url" ]]; then
    echo "codex: skipping $name sync because origin differs from the configured repository" >&2
    return 0
  fi
  if ! "${repo_git[@]}" fetch --quiet --no-tags --no-recurse-submodules origin '+refs/heads/main:refs/remotes/origin/main'; then
    echo "codex: $name fetch failed, using the existing checkout" >&2
    return 0
  fi
  if [[ $("${repo_git[@]}" symbolic-ref --quiet HEAD) != refs/heads/main ]]; then
    echo "codex: preserving the $name checkout outside main"
    return 0
  fi
  if ! changes=$("${repo_git[@]}" status --porcelain --untracked-files=normal --ignore-submodules=none); then
    echo "codex: could not check for local changes in $name, skipping the update" >&2
    return 0
  fi
  if [[ -n $changes ]]; then
    echo "codex: preserving local changes in $name"
    return 0
  fi
  if ! "${repo_git[@]}" merge-base --is-ancestor HEAD refs/remotes/origin/main; then
    echo "codex: preserving local commits in $name"
    return 0
  fi
  if ! "${repo_git[@]}" merge --quiet --ff-only --no-overwrite-ignore refs/remotes/origin/main; then
    echo "codex: could not fast-forward $name, using the existing checkout" >&2
  fi
}

sync_repo "$REPO" https://github.com/mchestr/home-cluster.git
sync_repo "$KB" https://github.com/mchestr/knowledgebase.git || echo "codex: the knowledge base is unavailable" >&2

# Version pinned in tools.env. The install goes to ~/.local, not ~/.codex, so a new pin keeps the login.
if [ "$(codex --version 2>/dev/null | awk '{print $2}')" != "$CODEX_VERSION" ]; then
  npm install --global --ignore-scripts --prefix "$HOME/.local" "@openai/codex@$CODEX_VERSION"
fi

# Git owns config.toml. The Home Assistant table goes last and is dropped without a token.
config_tmp=$(mktemp "$HOME/.codex/config.toml.XXXXXX")
trap 'rm -f -- "$config_tmp"' EXIT
sed "s/\${KUBERNETES_MCP_SERVER_VERSION}/$KUBERNETES_MCP_SERVER_VERSION/" \
  /scripts/config.toml > "$config_tmp"
if [ -z "${HASS_TOKEN:-}" ]; then
  sed -i '/^\[mcp_servers.home-assistant\]/,$d' "$config_tmp"
fi
mv -fT -- "$config_tmp" "$HOME/.codex/config.toml"
trap - EXIT

# Idle until the interactive bootstrap in README.md is done.
if [ ! -f "$HOME/.codex/auth.json" ]; then
  echo "codex: not logged in; see kubernetes/apps/ai/codex/README.md"
  exec sleep infinity
fi

cd "$REPO"

# Older foreground servers used a private socket. Drop only a dangling alias
# from that workaround. Codex handles stale links from its own listener.
socket="$HOME/.codex/app-server-control/app-server-control.sock"
if [[ -L $socket && ! -e $socket && $(readlink "$socket") == /tmp/codex-rc-*/rc.sock ]]; then
  unlink "$socket"
fi

# Use the same local endpoint as "codex remote-control pair".
exec codex app-server --listen unix:// --remote-control
