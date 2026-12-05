#!/bin/sh
# Install the pinned Linux amd64 tools, or check their Git checksum records offline.
set -eu

# Restored state may contain old commands. Installer utilities come from the image.
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
scripts=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck disable=SC1091
. "$scripts/tools.env"

bin=${HERMES_TOOLS_BIN_DIR:-/opt/hermes-tools}
cache=${HERMES_TOOLS_CACHE_DIR:-/opt/data/.local/bin}
GH=https://github.com

case "$#:${1:-}" in
  0:) check_only=false ;;
  1:--check-lock) check_only=true ;;
  *) echo "usage: $0 [--check-lock]" >&2; exit 2 ;;
esac

if [ "$check_only" = false ]; then
  mkdir -p -- "$bin"
  # The final rename must stay on the same filesystem as the executable.
  stage=$(mktemp -d -- "$bin/.install-tools.XXXXXXXX")
  cache_stage=
  release=
  trap 'rm -f -- "$release"; rm -rf -- "$stage" "$cache_stage"' EXIT
  trap 'exit 1' HUP INT TERM
  if [ "$(realpath -m -- "$cache")" = "$cache" ] && mkdir -p -- "$cache"; then
    cache_stage=$(mktemp -d -- "$cache/.install-tools.XXXXXXXX") || cache_stage=
  fi
  [ -n "$cache_stage" ] || echo "Skipping unavailable tools cache: $cache" >&2
  # Archives can be large. Keep them off the data PVC.
  release=$(mktemp -- "${TMPDIR:-/tmp}/hermes-release.XXXXXXXX")
fi

matches_checksum() {
  result=$(sha256sum < "$1") && [ "${result%% *}" = "$2" ]
}

download_verified() {
  echo "installing $name $version"
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --retry 3 --connect-timeout 15 --max-time 300 --output "$release" "$url"
  if ! matches_checksum "$release" "$release_sha"; then
    echo "Release checksum mismatch for $name $version" >&2
    exit 1
  fi
  case "$url" in
    *.zip) unzip -p "$release" "$member" > "$stage/binary" ;;
    *.tar.gz|*.tar.xz) tar -xOf "$release" -- "$member" > "$stage/binary" ;;
    *) cp -- "$release" "$stage/binary" ;;
  esac
  if ! matches_checksum "$stage/binary" "$binary_sha"; then
    echo "Executable checksum mismatch for $name $version" >&2
    exit 1
  fi
}

install() {
  name=$1
  version=$2
  url=$3
  member=${4:-}
  if ! sums=$(awk -v name="$name" -v version="$version" '
    $1 == name {
      if (++count > 1 || NF != 4 || $2 != version ||
          length($3) != 64 || $3 ~ /[^0-9a-f]/ ||
          length($4) != 64 || $4 ~ /[^0-9a-f]/) exit 1
      print $3, $4
    }
    END { if (count != 1) exit 1 }
  ' "$scripts/tools.sha256"); then
    echo "Missing or invalid checksum record for $name $version in tools.sha256" >&2
    exit 1
  fi
  [ "$check_only" = false ] || return 0
  release_sha=${sums% *}
  binary_sha=${sums#* }
  cached=$cache/$name
  target=$bin/$name
  if [ -n "$cache_stage" ] && [ ! -L "$cached" ] && [ -f "$cached" ] &&
    cp -- "$cached" "$stage/binary" && matches_checksum "$stage/binary" "$binary_sha"; then
    chmod 0755 "$stage/binary"
  else
    download_verified
    chmod 0755 "$stage/binary"
    if [ -n "$cache_stage" ] &&
      ! (rm -f -- "$cache/.${name}ver" && cp -- "$stage/binary" "$cache_stage/binary" &&
        mv -T -- "$cache_stage/binary" "$cached"); then
      echo "Could not cache the verified $name executable" >&2
    fi
  fi
  mv -T -- "$stage/binary" "$target"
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
