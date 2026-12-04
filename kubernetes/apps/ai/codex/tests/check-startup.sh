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

# Run the normal installer with checksum-valid local executables.
fixture_dir=$(mktemp -d)
fixture_bin="$fixture_dir/bin"
mkdir -p "$fixture_bin"
cp /scripts/install-tools.sh /scripts/tools.env "$fixture_dir/"
printf '%s\n' '#!/bin/sh' 'exit 0' > "$fixture_dir/tool"
chmod +x "$fixture_dir/tool"
fixture_sha=$(sha256sum "$fixture_dir/tool" | awk '{print $1}')
{
  echo '# Tool version release_sha256 executable_sha256'
  while read -r tool version; do
    printf '%s %s %s %s\n' "$tool" "$version" "$fixture_sha" "$fixture_sha"
    cp "$fixture_dir/tool" "$fixture_bin/$tool"
  done <<EOF
kubectl $KUBECTL_VERSION
flux $FLUX_VERSION
flux-operator-mcp $FLUX_OPERATOR_VERSION
talosctl $TALOS_VERSION
gh $GH_VERSION
helm $HELM_VERSION
kustomize $KUSTOMIZE_VERSION
yq $YQ_VERSION
jq $JQ_VERSION
flate $FLATE_VERSION
minijinja-cli $MINIJINJA_VERSION
terraform $TERRAFORM_VERSION
EOF
} > "$fixture_dir/tools.sha256"
cp "$fixture_dir/tool" "$fixture_bin/task"
printf '%s' v3.54.0 > "$fixture_bin/.taskver"
CODEX_TOOLS_BIN_DIR="$fixture_bin" sh "$fixture_dir/install-tools.sh"
[[ ! -e "$fixture_bin/task" && ! -e "$fixture_bin/.taskver" ]]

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
codex execpolicy check --rules /rules/default.rules -- terraform apply > "$HOME/rule-result"
grep -Fq '"decision":"prompt"' "$HOME/rule-result"
