#!/bin/sh
# Install the pinned Linux amd64 tools at pod startup.
set -eu

scripts=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck disable=SC1091
. "$scripts/tools.env"

bin=${CLAUDE_TOOLS_BIN_DIR:-/home/claude/.local/bin}
GH=https://github.com

mkdir -p -- "$bin"
# The final rename must stay on the same filesystem as the executable.
stage=$(mktemp -d -- "$bin/.install-tools.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 1' HUP INT TERM
# Archives can be large. Keep them off the home PVC.
release=$(mktemp -- "${TMPDIR:-/tmp}/claude-release.XXXXXXXX")
trap 'rm -f -- "$release"; rm -rf -- "$stage"' EXIT

# One record per tool: "<version> <sha256 of the installed binary>", written by this installer only.
records=$bin/.installed
mkdir -p -- "$records"

install() {
  name=$1
  version=$2
  url=$3
  member=${4:-}
  target=$bin/$name
  record=$records/$name
  # Older installers trust this stamp. Remove it so a rollback checks the version again.
  rm -f -- "$bin/.${name}ver"
  # Reuse the binary when this installer put this version there and it is unchanged.
  if [ -x "$target" ] && [ -f "$record" ] &&
    [ "$(cat -- "$record")" = "$version $(sha256sum -- "$target" | cut -d' ' -f1)" ]; then
    echo "$name $version already installed"
    return 0
  fi
  echo "installing $name $version"
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --retry 3 --connect-timeout 15 --max-time 300 --output "$release" "$url"
  case "$url" in
    *.zip) unzip -p "$release" "$member" > "$stage/binary" ;;
    *.tar.gz|*.tar.xz) tar -xOf "$release" -- "$member" > "$stage/binary" ;;
    *) cp -- "$release" "$stage/binary" ;;
  esac
  if [ ! -s "$stage/binary" ]; then
    echo "Empty executable for $name $version" >&2
    exit 1
  fi
  chmod 0755 "$stage/binary"
  sum=$(sha256sum -- "$stage/binary" | cut -d' ' -f1)
  mv -T -- "$stage/binary" "$target"
  printf '%s %s\n' "$version" "$sum" > "$stage/record"
  mv -T -- "$stage/record" "$record"
}

install kubectl "$KUBECTL_VERSION" \
  "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl"
install flux "$FLUX_VERSION" \
  "$GH/fluxcd/flux2/releases/download/$FLUX_VERSION/flux_${FLUX_VERSION#v}_linux_amd64.tar.gz" flux
install flux-operator-mcp "$FLUX_OPERATOR_VERSION" \
  "$GH/controlplaneio-fluxcd/flux-operator/releases/download/$FLUX_OPERATOR_VERSION/flux-operator-mcp_${FLUX_OPERATOR_VERSION#v}_linux_amd64.tar.gz" flux-operator-mcp
install talosctl "$TALOS_VERSION" \
  "$GH/siderolabs/talos/releases/download/$TALOS_VERSION/talosctl-linux-amd64"
install task "$TASK_VERSION" \
  "$GH/go-task/task/releases/download/$TASK_VERSION/task_linux_amd64.tar.gz" task
install gh "$GH_VERSION" \
  "$GH/cli/cli/releases/download/$GH_VERSION/gh_${GH_VERSION#v}_linux_amd64.tar.gz" "gh_${GH_VERSION#v}_linux_amd64/bin/gh"
install helm "$HELM_VERSION" \
  "https://get.helm.sh/helm-$HELM_VERSION-linux-amd64.tar.gz" linux-amd64/helm
install kustomize "$KUSTOMIZE_VERSION" \
  "$GH/kubernetes-sigs/kustomize/releases/download/kustomize%2F$KUSTOMIZE_VERSION/kustomize_${KUSTOMIZE_VERSION}_linux_amd64.tar.gz" kustomize
install yq "$YQ_VERSION" \
  "$GH/mikefarah/yq/releases/download/$YQ_VERSION/yq_linux_amd64"
install jq "$JQ_VERSION" \
  "$GH/jqlang/jq/releases/download/jq-$JQ_VERSION/jq-linux-amd64"
install flate "$FLATE_VERSION" \
  "$GH/home-operations/flate/releases/download/$FLATE_VERSION/flate_${FLATE_VERSION#v}_linux_amd64.tar.gz" flate
install minijinja-cli "$MINIJINJA_VERSION" \
  "$GH/mitsuhiko/minijinja/releases/download/$MINIJINJA_VERSION/minijinja-cli-x86_64-unknown-linux-musl.tar.xz" \
  minijinja-cli-x86_64-unknown-linux-musl/minijinja-cli
install terraform "$TERRAFORM_VERSION" \
  "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION#v}/terraform_${TERRAFORM_VERSION#v}_linux_amd64.zip" terraform
