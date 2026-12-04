#!/usr/bin/env bash
# Run in the application image with the same mounted configuration as the pod.
set -euo pipefail
export HOME
HOME=$(mktemp -d)
export PATH="$HOME/.local/bin:$PATH"
. /scripts/tools.env

bash -n /scripts/entrypoint.sh
sh -n /scripts/install-tools.sh
sh /scripts/install-tools.sh --check-lock
mkdir -p "$HOME/.local/bin"
printf '%s\n' '#!/bin/sh' 'exit 99' > "$HOME/.local/bin/task"
printf '%s' v3.54.0 > "$HOME/.local/bin/.taskver"
chmod +x "$HOME/.local/bin/task"
CODEX_TOOLS_BIN_DIR="$HOME/.local/bin" sh /scripts/install-tools.sh --cleanup-only
[[ ! -e "$HOME/.local/bin/task" && ! -e "$HOME/.local/bin/.taskver" ]]

for repo in home-cluster knowledgebase; do
  git init -q "$HOME/$repo"
  git -C "$HOME/$repo" remote add origin "$HOME/fixture"
done
# Complete the logged-out bootstrap without waiting for interactive sign-in.
printf '%s\n' '#!/bin/sh' '[ "$1" = infinity ]' > "$HOME/.local/bin/sleep"
chmod +x "$HOME/.local/bin/sleep"

for token in '' test-token; do
  HASS_TOKEN="$token" bash /scripts/entrypoint.sh
  codex app-server --strict-config --print-startup-config > /dev/null
  if [[ -n "$token" ]]; then
    grep -Fxq '[mcp_servers.home-assistant]' "$HOME/.codex/config.toml"
  elif grep -Fxq '[mcp_servers.home-assistant]' "$HOME/.codex/config.toml"; then
    exit 1
  fi
done

[[ $(codex --version) == "codex-cli $CODEX_VERSION" ]]
codex remote-control --help > "$HOME/remote-help"
grep -Fq -- '--no-daemon' "$HOME/remote-help"
codex execpolicy check --rules /rules/default.rules -- terraform apply > "$HOME/rule-result"
grep -Fq '"decision":"prompt"' "$HOME/rule-result"
