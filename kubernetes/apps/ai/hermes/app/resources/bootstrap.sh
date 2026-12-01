#!/usr/bin/env bash
# Runs in an init container before every start. Every step is idempotent.
set -euo pipefail

DATA=/opt/data
BIN=$DATA/.local/bin
REPO=$DATA/home-cluster
KB=$DATA/knowledgebase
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
[ -d "$KB/.git" ] || git clone https://github.com/mchestr/knowledgebase.git "$KB" || true
git -C "$REPO" pull --ff-only -q || true
git -C "$KB" pull --ff-only -q || true

# Merge the Git-owned keys over config.yaml and keep the rest.
touch "$DATA/config.yaml"
sed "s/\${KUBERNETES_MCP_SERVER_VERSION}/$KUBERNETES_MCP_SERVER_VERSION/" \
  /scripts/config-managed.yaml > /tmp/config-managed.yaml
yq eval-all -i 'select(fileIndex == 0) * select(fileIndex == 1)' \
  "$DATA/config.yaml" /tmp/config-managed.yaml
