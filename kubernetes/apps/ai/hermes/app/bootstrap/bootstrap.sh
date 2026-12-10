#!/usr/bin/env bash
# Runs in an init container before every start. Every step is idempotent.
set -euo pipefail

DATA=/opt/data
BIN=$DATA/.local/bin
REPO=$DATA/home-cluster
REPO_URL=https://github.com/mchestr/home-cluster.git
TRIAGE_SKILL=$DATA/skills/operations/alertmanager-triage
repo_revision=
export PATH="$BIN:$PATH"
. /scripts/tools.env

install -D -m 600 /scripts/kubeconfig.yaml "$DATA/home/.kube/config"
# Hermes never overwrites SOUL.md, so Git owns it from here.
install -D -m 644 /scripts/SOUL.md "$DATA/SOUL.md"
install -D -m 644 /scripts/alertmanager-triage.md "$TRIAGE_SKILL/SKILL.md"
install -D -m 644 -t "$TRIAGE_SKILL/references" /scripts/flux.md /scripts/workload.md
if [[ ! -s "$TRIAGE_SKILL/references/troubleshooting.md" ]]; then
  install -D -m 644 /scripts/troubleshooting.md "$TRIAGE_SKILL/references/troubleshooting.md"
fi
install -D -m 644 /scripts/arr-queue-repair.md "$DATA/skills/operations/arr-queue-repair/SKILL.md"

# git push through GITHUB_TOKEN. The credential is read at use, not written here.
cat > "$DATA/home/.gitconfig" <<GITCONFIG
[user]
    name = Mike Chester
    email = mike@chester.io
[credential "https://github.com"]
    helper = !$BIN/gh auth git-credential
GITCONFIG
export GIT_CONFIG_GLOBAL="$DATA/home/.gitconfig"

# Refresh the public repository without hooks or credentials. Preserve local work.
sync_repo() {
  local changes
  local -x GIT_TERMINAL_PROMPT=0
  local -a public_git=(git --no-replace-objects -c core.hooksPath=/dev/null -c core.fsmonitor=false -c credential.helper= -c submodule.recurse=false)
  local -a repo_git=("${public_git[@]}" -C "$REPO")

  if [[ ! -e "$REPO/.git" ]]; then
    if ! "${public_git[@]}" clone --branch main "$REPO_URL" "$REPO"; then
      echo "hermes: home-cluster clone failed, skipping repository skills" >&2
      return 0
    fi
  elif [[ $("${repo_git[@]}" remote get-url origin) != "$REPO_URL" ]]; then
    echo "hermes: skipping home-cluster sync because origin differs from the configured repository" >&2
    return 0
  elif ! "${repo_git[@]}" fetch --quiet --no-tags --no-recurse-submodules "$REPO_URL" '+refs/heads/main:refs/remotes/origin/main'; then
    echo "hermes: home-cluster fetch failed, using the existing checkout" >&2
    return 0
  fi
  repo_revision=$("${repo_git[@]}" rev-parse --verify 'refs/remotes/origin/main^{commit}') || return 0

  if [[ $("${repo_git[@]}" symbolic-ref --quiet HEAD) != refs/heads/main ]]; then
    echo "hermes: preserving the home-cluster checkout outside main"
    return 0
  fi
  if ! changes=$("${repo_git[@]}" status --porcelain --untracked-files=normal --ignore-submodules=none); then
    echo "hermes: could not check for local changes in home-cluster, skipping the update" >&2
    return 0
  fi
  if [[ -n $changes ]]; then
    echo "hermes: preserving local changes in home-cluster"
    return 0
  fi
  if ! "${repo_git[@]}" merge-base --is-ancestor HEAD refs/remotes/origin/main; then
    echo "hermes: preserving local commits in home-cluster"
    return 0
  fi
  if ! "${repo_git[@]}" merge --quiet --ff-only --no-overwrite-ignore refs/remotes/origin/main; then
    echo "hermes: could not fast-forward home-cluster, using the existing checkout" >&2
  fi
}

sync_repo

if [[ -n "$repo_revision" ]] && git --no-replace-objects -C "$REPO" show \
  "$repo_revision:docs/src/notes/troubleshooting.md" > /tmp/alertmanager-troubleshooting.md; then
  install -D -m 644 /tmp/alertmanager-troubleshooting.md \
    "$TRIAGE_SKILL/references/troubleshooting.md"
fi

# Publish the fetched skills separately from the writable checkout.
repo_skills_root=/repo-skills
repo_skills=$repo_skills_root/.agents/skills
export_repo_skills() {
  local tree modes mode objects stage
  local -a repo_git=(git --no-replace-objects -C "$REPO")
  tree=$("${repo_git[@]}" rev-parse --verify "$repo_revision:.agents/skills") || return 1
  [[ $("${repo_git[@]}" cat-file -t "$tree") == tree ]] || return 1
  modes=$("${repo_git[@]}" ls-tree -r --format='%(objectmode)' "$tree") || return 1
  while IFS= read -r mode; do
    case "$mode" in
      100644|100755) ;;
      *) return 1 ;;
    esac
  done <<< "$modes"

  objects=$("${repo_git[@]}" rev-parse --path-format=absolute --git-path objects) || return 1
  stage=$(mktemp -d "$repo_skills_root/.stage.XXXXXXXX") || return 1
  # Read the pinned tree without the checkout's local attributes or filters.
  if ! git init --quiet --bare --template= "$stage/archive.git" ||
     ! mkdir -p "$stage/.agents/skills" ||
     ! GIT_OBJECT_DIRECTORY="$objects" GIT_ATTR_NOSYSTEM=1 git --no-replace-objects \
       --git-dir="$stage/archive.git" -c core.attributesFile=/dev/null archive --format=tar "$tree" |
       tar -xf - --no-same-owner --no-same-permissions -C "$stage/.agents/skills" ||
     ! rm -rf -- "$repo_skills_root/.agents" ||
     ! mv -T -- "$stage/.agents" "$repo_skills_root/.agents"; then
    rm -rf -- "$stage"
    return 1
  fi
  rm -rf -- "$stage"
}

register_repo_skills=false
if [[ -n "$repo_revision" ]]; then
  if export_repo_skills; then
    register_repo_skills=true
  else
    echo "hermes: could not export verified repository skills" >&2
  fi
fi

# Merge the Git-owned keys and replace provider settings left by LiteLLM.
if [ ! -s "$DATA/config.yaml" ]; then
  printf '{}\n' > "$DATA/config.yaml"
fi
# The local webhook routes and the receiver share a private key across restarts.
install -d -m 700 "$DATA/alertmanager-webhook" "$DATA/alertmanager-inbox" "$DATA/alertmanager-followups" "$DATA/arr-repair" "$DATA/scripts"
if ! "${HERMES_PYTHON:-/opt/hermes/.venv/bin/python}" /scripts/export_webhook_receipts.py; then
  echo "hermes: webhook receipt export unavailable, continuing with native admission" >&2
fi
keyfile=$DATA/alertmanager-webhook/key
if [[ ! -s $keyfile ]]; then
  (umask 077; "${HERMES_PYTHON:-/opt/hermes/.venv/bin/python}" -c 'import secrets; print(secrets.token_hex(32))' > "$keyfile.tmp")
  mv -f "$keyfile.tmp" "$keyfile"
fi
sed "s/\${KUBERNETES_MCP_SERVER_VERSION}/$KUBERNETES_MCP_SERVER_VERSION/" \
  /scripts/config-managed.yaml > /tmp/config-managed.yaml
REPO_SKILLS="$repo_skills" REGISTER_REPO_SKILLS="$register_repo_skills" yq eval -i '
  load("/tmp/config-managed.yaml") as $managed |
  (. * ($managed | del(.command_allowlist))) |
  .platforms.webhook.extra.routes.alertmanager = $managed.platforms.webhook.extra.routes.alertmanager |
  .platforms.webhook.extra.routes."alertmanager-signal" = $managed.platforms.webhook.extra.routes."alertmanager-signal" |
  .platforms.webhook.extra.routes."arr-queue" = $managed.platforms.webhook.extra.routes."arr-queue" |
  (load_str("/opt/data/alertmanager-webhook/key") | trim) as $key |
  .platforms.webhook.extra.routes.alertmanager.secret = $key |
  .platforms.webhook.extra.routes."alertmanager-signal".secret = $key |
  .platforms.webhook.extra.routes."arr-queue".secret = $key |
  .mcp_servers."alert-evidence" = $managed.mcp_servers."alert-evidence" |
  .mcp_servers."flux-alerts" = $managed.mcp_servers."flux-alerts" |
  .model = $managed.model |
  .dashboard.oauth = $managed.dashboard.oauth |
  del(.dashboard.basic_auth) |
  .platforms.whatsapp = $managed.platforms.whatsapp |
  del(.whatsapp) |
  del(.base_url, .api_base, .fallback_model, .fallback_models, .fallback_providers) |
  strenv(REPO_SKILLS) as $repo_skills |
  .skills.external_dirs as $current |
  ([$current | select(tag == "!!str")] + [$current | select(tag == "!!seq") | .[]]) as $dirs |
  (select(env(REGISTER_REPO_SKILLS) or ($dirs | any_c(. == $repo_skills))) | .skills.external_dirs) = (
    ($dirs | map(select(. != $repo_skills))) + [$repo_skills | select(env(REGISTER_REPO_SKILLS))]
  )
' "$DATA/config.yaml"

"${HERMES_PYTHON:-/opt/hermes/.venv/bin/python}" /scripts/merge_approval_grants.py \
  "$DATA/config.yaml" /tmp/config-managed.yaml "$DATA/managed-approval-grants.json"

PYTHONPATH=/opt/hermes "${HERMES_PYTHON:-/opt/hermes/.venv/bin/python}" - <<'PY'
import sys

from hermes_cli.config import load_env, remove_env_value

for key, value in load_env().items():
    # Webapp sign-in reads nonempty dashboard dotenv overrides before the managed configuration.
    if key.startswith(("HERMES_DASHBOARD_BASIC_AUTH_", "HERMES_DASHBOARD_OIDC_")) or key in (
        "HERMES_DASHBOARD_OAUTH_CLIENT_ID", "HERMES_DASHBOARD_PUBLIC_URL",
    ):
        if value.strip() and not remove_env_value(key):
            raise SystemExit(f"hermes: could not clear saved dashboard override {key}")
    elif key.startswith("WHATSAPP_") and not key.startswith("WHATSAPP_CLOUD_"):
        try:
            remove_env_value(key)
        except Exception:
            print(f"hermes: could not remove retired WhatsApp setting {key}", file=sys.stderr)
PY
