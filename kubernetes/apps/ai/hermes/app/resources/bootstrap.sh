#!/usr/bin/env bash
# Runs in an init container before every start. Every step is idempotent.
set -euo pipefail

DATA=/opt/data
BIN=$DATA/.local/bin
REPO=$DATA/home-cluster
export PATH="$BIN:$PATH"
. /scripts/tools.env

install -D -m 600 /scripts/kubeconfig.yaml "$DATA/home/.kube/config"
# Hermes never overwrites SOUL.md, so Git owns it from here.
install -D -m 644 /scripts/SOUL.md "$DATA/SOUL.md"

# git push through GITHUB_TOKEN. The credential is read at use, not written here.
cat > "$DATA/home/.gitconfig" <<GITCONFIG
[user]
	name = Mike Chester
	email = mike@chester.io
[credential "https://github.com"]
	helper = !$BIN/gh auth git-credential
GITCONFIG
export GIT_CONFIG_GLOBAL="$DATA/home/.gitconfig"

[ -d "$REPO/.git" ] || git clone https://github.com/mchestr/home-cluster.git "$REPO"
git -C "$REPO" pull --ff-only -q || true

# Merge the Git-owned keys and replace provider settings left by LiteLLM.
if [ ! -s "$DATA/config.yaml" ]; then
  printf '{}\n' > "$DATA/config.yaml"
fi
sed "s/\${KUBERNETES_MCP_SERVER_VERSION}/$KUBERNETES_MCP_SERVER_VERSION/" \
  /scripts/config-managed.yaml > /tmp/config-managed.yaml
yq eval -i '
  load("/tmp/config-managed.yaml") as $managed |
  (. * $managed) |
  .model = $managed.model |
  del(.base_url, .api_base, .fallback_model, .fallback_models)
' "$DATA/config.yaml"
