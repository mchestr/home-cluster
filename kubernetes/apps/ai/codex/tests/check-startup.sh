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
export CODEX_TOOLS_BIN_DIR="$HOME/.local/bin"
sh /scripts/install-tools.sh --task-only
task_version=$(node -p 'require("/scripts/task/package.json").dependencies["@go-task/cli"]')
[[ $(task --version) == "$task_version" ]]

for repo in home-cluster knowledgebase; do
  git init -q "$HOME/$repo"
  git -C "$HOME/$repo" remote add origin "$HOME/fixture"
done
# Complete the logged-out bootstrap without waiting for interactive sign-in.
mkdir -p "$HOME/.local/bin"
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
codex execpolicy check --rules /rules/default.rules -- task --list > "$HOME/rule-result"
grep -Fq '"decision":"prompt"' "$HOME/rule-result"
