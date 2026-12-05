#!/usr/bin/env bash
# Runs in an init container before every start. Every step is idempotent.
set -euo pipefail

DATA=/opt/data
BIN=$DATA/.local/bin
REPO=$DATA/home-cluster
REPO_URL=https://github.com/mchestr/home-cluster.git
export PATH="$BIN:$PATH"
. /scripts/tools.env

install -D -m 600 /scripts/kubeconfig.yaml "$DATA/home/.kube/config"
# Hermes never overwrites SOUL.md, so Git owns it from here.
install -D -m 644 /scripts/SOUL.md "$DATA/SOUL.md"
install -D -m 644 /scripts/alertmanager-triage.md "$DATA/skills/operations/alertmanager-triage/SKILL.md"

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
  local -a public_git=(git -c core.hooksPath=/dev/null -c core.fsmonitor=false -c credential.helper= -c submodule.recurse=false)
  local -a repo_git=("${public_git[@]}" -C "$REPO")

  if [[ ! -e "$REPO/.git" ]]; then
    "${public_git[@]}" clone --branch main "$REPO_URL" "$REPO"
    return $?
  fi
  if [[ $("${repo_git[@]}" remote get-url origin) != "$REPO_URL" ]]; then
    echo "hermes: skipping home-cluster sync because origin differs from the configured repository" >&2
    return 0
  fi
  if ! "${repo_git[@]}" fetch --quiet --no-tags --no-recurse-submodules "$REPO_URL" '+refs/heads/main:refs/remotes/origin/main'; then
    echo "hermes: home-cluster fetch failed, using the existing checkout" >&2
    return 0
  fi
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

# Dashboard catalog discovery does not depend on the working directory.
repo_skills=$REPO/.agents/skills
register_repo_skills=false
if [[ -e "$REPO/.git" && -d "$repo_skills" && -r "$repo_skills" && -x "$repo_skills" ]] &&
   [[ $(realpath -e -- "$repo_skills") == "$repo_skills" ]] &&
   [[ $(git -C "$REPO" remote get-url origin 2>/dev/null) == "$REPO_URL" ]] &&
   [[ $(git -C "$REPO" ls-tree -d --name-only HEAD -- .agents/skills 2>/dev/null) == .agents/skills ]]; then
  register_repo_skills=true
fi

# Merge the Git-owned keys and replace provider settings left by LiteLLM.
if [ ! -s "$DATA/config.yaml" ]; then
  printf '{}\n' > "$DATA/config.yaml"
fi
sed "s/\${KUBERNETES_MCP_SERVER_VERSION}/$KUBERNETES_MCP_SERVER_VERSION/" \
  /scripts/config-managed.yaml > /tmp/config-managed.yaml
REPO_SKILLS="$repo_skills" REGISTER_REPO_SKILLS="$register_repo_skills" yq eval -i '
  load("/tmp/config-managed.yaml") as $managed |
  (. * $managed) |
  .model = $managed.model |
  del(.base_url, .api_base, .fallback_model, .fallback_models, .fallback_providers) |
  strenv(REPO_SKILLS) as $repo_skills |
  .skills.external_dirs as $current |
  ([$current | select(tag == "!!str")] + [$current | select(tag == "!!seq") | .[]]) as $dirs |
  (select(env(REGISTER_REPO_SKILLS) or ($dirs | any_c(. == $repo_skills))) | .skills.external_dirs) = (
    ($dirs | map(select(. != $repo_skills))) + [$repo_skills | select(env(REGISTER_REPO_SKILLS))]
  )
' "$DATA/config.yaml"

# Give the receiver its scoped PVC directories before the app containers start.
if ! mkdir -p "$DATA/scripts" ||
  ! triage_model=$(yq -er '.model.default // "" | select(length > 0)' "$DATA/config.yaml") ||
  ! PYTHONPATH=/opt/hermes "${HERMES_PYTHON:-/opt/hermes/.venv/bin/python}" \
    /alert-triage/alertmanager-triage.py --configure "$triage_model"; then
  echo "hermes: Alertmanager webhook setup failed" >&2
fi
