#!/usr/bin/env bash
# Run in the application image with the same mounted configuration as the pod.
set -euo pipefail
export HOME
HOME=$(mktemp -d)
export PATH="$HOME/.local/bin:$PATH"
. /scripts/tools.env

bash -n /scripts/entrypoint.sh
sh -n /scripts/install-tools.sh
mkdir -p "$HOME/.local/bin"
touch "$HOME/.local/bin/task" "$HOME/.local/bin/.taskver"
CODEX_TOOLS_BIN_DIR="$HOME/.local/bin" sh /scripts/install-tools.sh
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
codex execpolicy check --rules /rules/default.rules -- terraform apply > "$HOME/rule-result"
grep -Fq '"decision":"prompt"' "$HOME/rule-result"

# Exercise the real signed-in entrypoint branch without a ChatGPT credential.
echo '{}' > "$HOME/.codex/auth.json"
socket="$HOME/.codex/app-server-control/app-server-control.sock"
for scenario in clean legacy-link replaced-pod; do
  case $scenario in
    legacy-link) ln -sfn /tmp/codex-rc-missing/rc.sock "$socket" ;;
    replaced-pod) unlink "$(readlink "$socket")" ;;
  esac
  bash /scripts/entrypoint.sh > "$HOME/server.log" 2>&1 &
  server=$!
  trap 'kill "$server" 2>/dev/null || true' EXIT
  for ((i = 0; i < 60; i++)); do
    [[ -S $socket ]] && break
    kill -0 "$server" || { cat "$HOME/server.log" >&2; exit 1; }
    /bin/sleep 0.5
  done
  codex app-server daemon version | jq -e --arg version "$CODEX_VERSION" \
    '.status == "running" and .appServerVersion == $version' > /dev/null
  # Simulate a pod disappearing before Codex can clean up the socket.
  kill -KILL "$server"
  wait "$server" || [[ $? == 137 ]]
  trap - EXIT
done
