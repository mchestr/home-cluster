#!/usr/bin/env bash
# Starts the Codex remote control server. Every step is idempotent.
set -euo pipefail

REPO="$HOME/home-cluster"
KB="$HOME/knowledgebase"
. /scripts/tools.env

install -D -m 600 /scripts/kubeconfig.yaml "$HOME/.kube/config"
install -D -m 644 /scripts/AGENTS.md "$HOME/.codex/AGENTS.md"
install -D -m 644 /scripts/kubernetes-mcp-server.toml "$HOME/.config/kubernetes-mcp-server/conf.d/10-read-only.toml"

git config --global user.name "Mike Chester"
git config --global user.email "mike@chester.io"
# git push via GITHUB_TOKEN.
gh auth setup-git >/dev/null 2>&1 || true
[ -d "$REPO/.git" ] || git clone https://github.com/mchestr/home-cluster.git "$REPO"
[ -d "$KB/.git" ] || git clone https://github.com/mchestr/knowledgebase.git "$KB" || true

# Version pinned in tools.env. The install goes to ~/.local, not ~/.codex, so a new pin keeps the login.
if [ "$(codex --version 2>/dev/null | awk '{print $2}')" != "$CODEX_VERSION" ]; then
  npm install --global --prefix "$HOME/.local" "@openai/codex@$CODEX_VERSION"
fi

# Git owns config.toml. The Home Assistant table goes last and is dropped without a token.
sed "s/\${KUBERNETES_MCP_SERVER_VERSION}/$KUBERNETES_MCP_SERVER_VERSION/" \
  /scripts/config.toml > "$HOME/.codex/config.toml"
if [ -z "${HASS_TOKEN:-}" ]; then
  sed -i '/^\[mcp_servers.home-assistant\]/,$d' "$HOME/.codex/config.toml"
fi

# Idle until the interactive bootstrap in README.md is done.
if [ ! -f "$HOME/.codex/auth.json" ]; then
  echo "codex: not logged in; see kubernetes/apps/ai/codex/README.md"
  exec sleep infinity
fi

git -C "$KB" pull --ff-only -q || true
cd "$REPO"
git pull --ff-only -q || true
# A project config could weaken the approval policy. The tracked files in .codex stay.
rm -f "$REPO/.codex/config.toml"

# Tool calls that are not allowed by .codex/rules wait for approval in the ChatGPT app.
# A command that matches a prompt rule in .codex/rules waits for approval in the ChatGPT app.
exec codex remote-control --no-daemon
