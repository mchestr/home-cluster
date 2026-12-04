#!/bin/sh
# Install the pinned Linux amd64 tools, or check their local checksum records offline.
set -eu

scripts=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck disable=SC1091
. "$scripts/tools.env"

bin=${CODEX_TOOLS_BIN_DIR:-/home/codex/.local/bin}
GH=https://github.com
task_manifest=$scripts/task-package.json
task_lock=$scripts/task-package-lock.json
# CI mounts the source directory instead of the rendered ConfigMap.
if [ ! -f "$task_manifest" ]; then
  task_manifest=$scripts/task/package.json
  task_lock=$scripts/task/package-lock.json
fi

case "$#:${1:-}" in
  0:) check_only=false; task_only=false ;;
  1:--check-lock) check_only=true; task_only=false ;;
  1:--task-only) check_only=false; task_only=true ;;
  *) echo "usage: $0 [--check-lock|--task-only]" >&2; exit 2 ;;
esac

if [ "$check_only" = false ]; then
  mkdir -p -- "$bin"
  # The final rename must stay on the same filesystem as the executable.
  stage=$(mktemp -d -- "$bin/.install-tools.XXXXXXXX")
  trap 'rm -rf -- "$stage"' EXIT
  trap 'exit 1' HUP INT TERM
  # Archives can be large. Keep them off the home PVC.
  release=$(mktemp -- "${TMPDIR:-/tmp}/codex-release.XXXXXXXX")
  trap 'rm -f -- "$release"; rm -rf -- "$stage"' EXIT
fi

matches_checksum() {
  result=$(sha256sum < "$1") && [ "${result%% *}" = "$2" ]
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
  target=$bin/$name
  # Older installers trust this stamp. Remove it so a rollback checks the version again.
  rm -f -- "$bin/.${name}ver"
  if [ ! -L "$target" ] && [ -f "$target" ] && [ -x "$target" ] && matches_checksum "$target" "$binary_sha"; then
    return 0
  fi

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
  chmod 0755 "$stage/binary"
  mv -T -- "$stage/binary" "$target"
}

install_task() {
  if ! task_version=$(node -e '
    const manifest = require(process.argv[1]);
    const lock = require(process.argv[2]);
    const version = manifest.dependencies["@go-task/cli"];
    const entry = lock.packages["node_modules/@go-task/cli"];
    if (!entry || entry.version !== version || !entry.integrity?.startsWith("sha512-")) process.exit(1);
    process.stdout.write(version);
  ' "$task_manifest" "$task_lock"); then
    echo "Task package lock does not match its version pin" >&2
    exit 1
  fi
  [ "$check_only" = false ] || return 0

  echo "installing task $task_version"
  task_prefix=$stage/task
  task_npm_cache=$bin/.task-npm-cache
  mkdir -p -- "$task_prefix" "$task_npm_cache"
  cp -- "$task_manifest" "$task_prefix/package.json"
  cp -- "$task_lock" "$task_prefix/package-lock.json"
  if ! (cd "$task_prefix" && npm ci --ignore-scripts --no-audit --no-fund \
      --cache "$task_npm_cache" --offline >/dev/null 2>&1); then
    (cd "$task_prefix" && npm ci --ignore-scripts --no-audit --no-fund \
      --cache "$task_npm_cache" --prefer-offline)
  fi

  task_package=$task_prefix/node_modules/@go-task/cli/package.json
  task_archive_url=$(node -e '
    const archive = require(process.argv[1]).archives["linux-x64"];
    if (!archive || archive.checksum.algorithm !== "sha256") process.exit(1);
    process.stdout.write(archive.url);
  ' "$task_package")
  task_archive_sha=$(node -e '
    const archive = require(process.argv[1]).archives["linux-x64"];
    if (!archive || !/^[0-9a-f]{64}$/.test(archive.checksum.digest)) process.exit(1);
    process.stdout.write(archive.checksum.digest);
  ' "$task_package")
  task_archive=$bin/.task-$task_version.tar.gz
  if [ ! -f "$task_archive" ] || ! matches_checksum "$task_archive" "$task_archive_sha"; then
    task_download=$stage/task-release
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
      --retry 3 --connect-timeout 15 --max-time 300 --output "$task_download" "$task_archive_url"
    if ! matches_checksum "$task_download" "$task_archive_sha"; then
      echo "Release checksum mismatch for task $task_version" >&2
      exit 1
    fi
    mv -T -- "$task_download" "$task_archive"
  fi

  tar -xOf "$task_archive" -- task > "$stage/binary"
  chmod 0755 "$stage/binary"
  if [ "$("$stage/binary" --version 2>/dev/null)" != "$task_version" ]; then
    echo "Executable version mismatch for task $task_version" >&2
    exit 1
  fi
  mv -T -- "$stage/binary" "$bin/task"
}

if [ "$task_only" = false ]; then
  install kubectl "$KUBECTL_VERSION" \
    "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl"
  install flux "$FLUX_VERSION" \
    "$GH/fluxcd/flux2/releases/download/$FLUX_VERSION/flux_${FLUX_VERSION#v}_linux_amd64.tar.gz" flux
  install flux-operator-mcp "$FLUX_OPERATOR_VERSION" \
    "$GH/controlplaneio-fluxcd/flux-operator/releases/download/$FLUX_OPERATOR_VERSION/flux-operator-mcp_${FLUX_OPERATOR_VERSION#v}_linux_amd64.tar.gz" flux-operator-mcp
  install talosctl "$TALOS_VERSION" \
    "$GH/siderolabs/talos/releases/download/$TALOS_VERSION/talosctl-linux-amd64"
fi
install_task
if [ "$task_only" = false ]; then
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
  # For task terraform:*.
  install terraform "$TERRAFORM_VERSION" \
    "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION#v}/terraform_${TERRAFORM_VERSION#v}_linux_amd64.zip" terraform
fi
