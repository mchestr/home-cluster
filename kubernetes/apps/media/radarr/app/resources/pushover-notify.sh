#!/usr/bin/env bash
# shellcheck disable=SC2154
set -euo pipefail

PUSHOVER_DEBUG="${PUSHOVER_DEBUG:-"false"}"
# kubectl port-forward service/radarr -n media 7878:80
# export PUSHOVER_TOKEN="";
# export PUSHOVER_USER_KEY="";
# export radarr_eventtype=Download;
# ./pushover-notify.sh

ERRORS=()

#
# Configurable variables
#
# Required
PUSHOVER_USER_KEY="${PUSHOVER_USER_KEY:-}" && [[ -z "${PUSHOVER_USER_KEY}" ]] && ERRORS+=("PUSHOVER_USER_KEY not defined")
PUSHOVER_TOKEN="${PUSHOVER_TOKEN:-}" && [[ -z "${PUSHOVER_TOKEN}" ]] && ERRORS+=("PUSHOVER_TOKEN not defined")
# Optional
PUSHOVER_DEVICE="${PUSHOVER_DEVICE:-}"
PUSHOVER_PRIORITY="${PUSHOVER_PRIORITY:-"-2"}"
PUSHOVER_SOUND="${PUSHOVER_SOUND:-}"
# Set per event below
PUSHOVER_TITLE=""
PUSHOVER_MESSAGE=""
PUSHOVER_URL=""
PUSHOVER_URL_TITLE=""

#
# Print defined variables
#
for pushover_vars in ${!PUSHOVER_*}
do
    case "${pushover_vars}" in
        PUSHOVER_TOKEN|PUSHOVER_USER_KEY) continue ;;
    esac
    declare -n var="${pushover_vars}"
    [[ -n "${var}" && "${PUSHOVER_DEBUG}" = "true" ]] && printf "%s - %s=%s\n" "$(date)" "${!var}" "${var}"
done

#
# Validate required variables are set
#
if [ ${#ERRORS[@]} -gt 0 ]; then
    for err in "${ERRORS[@]}"; do printf "%s - Undefined variable %s\n" "$(date)" "${err}" >&2; done
    exit 1
fi

#
# Send Notification on Test
#
if [[ "${radarr_eventtype:-}" == "Test" ]]; then
    PUSHOVER_TITLE="Test Notification"
    PUSHOVER_MESSAGE="Howdy this is a test notification from ${radarr_instancename:-Radarr}"
fi

#
# Send notification on Download or Upgrade
#
if [[ "${radarr_eventtype:-}" == "Download" ]]; then
    if [[ "${radarr_isupgrade}" == "True" ]]; then pushover_title="Upgraded"; else pushover_title="Downloaded"; fi
    printf -v PUSHOVER_TITLE "Movie %s" "${pushover_title}"
    printf -v PUSHOVER_MESSAGE "<b>%s (%s)</b><small>\n%s</small><small>\n\n<b>Client:</b> %s</small><small>\n<b>Quality:</b> %s</small><small>\n<b>Size:</b> %s</small>" \
        "${radarr_movie_title}" \
        "${radarr_movie_year}" \
        "${radarr_movie_overview}" \
        "${radarr_download_client}" \
        "${radarr_moviefile_quality}" \
        "$(numfmt --to iec --format "%8.2f" "${radarr_release_size}")"
    printf -v PUSHOVER_URL "%s/movie/%s" "${radarr_applicationurl:-localhost}" "${radarr_movie_tmdbid}"
    printf -v PUSHOVER_URL_TITLE "View movie in %s" "${radarr_instancename:-Radarr}"
fi

#
# Send notification on Manual Interaction Required
#
if [[ "${radarr_eventtype:-}" == "ManualInteractionRequired" ]]; then
    PUSHOVER_PRIORITY="1"
    printf -v PUSHOVER_TITLE "Movie requires manual interaction"
    printf -v PUSHOVER_MESSAGE "<b>%s (%s)</b><small>\n<b>Client:</b> %s</small>" \
        "${radarr_movie_title:-Unknown movie}" \
        "${radarr_movie_year:-Unknown year}" \
        "${radarr_download_client:-Unknown}"
    printf -v PUSHOVER_URL "%s/activity/queue" "${radarr_applicationurl:-localhost}"
    printf -v PUSHOVER_URL_TITLE "View queue in %s" "${radarr_instancename:-Radarr}"
fi

if [[ -z "${PUSHOVER_TITLE}" ]]; then
    printf "%s - No notification for event type %s\n" "$(date)" "${radarr_eventtype:-unknown}"
    exit 0
fi

notification=$(jq -n \
    --arg token "${PUSHOVER_TOKEN}" \
    --arg user "${PUSHOVER_USER_KEY}" \
    --arg title "${PUSHOVER_TITLE}" \
    --arg message "${PUSHOVER_MESSAGE}" \
    --arg url "${PUSHOVER_URL}" \
    --arg url_title "${PUSHOVER_URL_TITLE}" \
    --arg priority "${PUSHOVER_PRIORITY}" \
    --arg sound "${PUSHOVER_SOUND}" \
    --arg device "${PUSHOVER_DEVICE}" \
    --arg html "1" \
    '{token: $token, user: $user, title: $title, message: $message, url: $url, url_title: $url_title, priority: $priority, sound: $sound, device: $device, html: $html}' \
)

status_code=$(curl \
    --write-out "%{http_code}" \
    --silent \
    --output /dev/null \
    --header "Content-Type: application/json" \
    --data-binary "${notification}" \
    --request POST "https://api.pushover.net/1/messages.json" \
)

if [[ "${status_code}" -ne 200 ]] ; then
    printf "%s - Unable to send notification with status code %s\n" "$(date)" "${status_code}" >&2
    exit 1
else
    printf "%s - Sent notification with status code %s\n" "$(date)" "${status_code}"
fi

if [[ "${radarr_eventtype:-}" == "ManualInteractionRequired" ]]; then
    if [[ -z "${radarr_download_id:-}" || -z "${HERMES_ARR_KEY:-}" ]]; then
        printf "%s - Cannot send event to Hermes without a download ID and relay key\n" "$(date)" >&2
    elif ! IFS= read -r event_id < /proc/sys/kernel/random/uuid ||
        ! hermes_event=$(jq -cn --arg downloadId "${radarr_download_id}" --arg eventId "${event_id}" \
            '{downloadId: $downloadId, eventId: $eventId}') ||
        ! curl --silent --show-error --fail --connect-timeout 2 --max-time 5 \
            --retry 2 --retry-connrefused --retry-delay 1 --retry-max-time 12 \
            --output /dev/null \
            --header "Content-Type: application/json" \
            --header @- \
            --noproxy "hermes-arr-repair.chestr.dev" \
            --connect-to "hermes-arr-repair.chestr.dev:9089:hermes-arr-repair.ai.svc.cluster.local:9089" \
            --data-binary "${hermes_event}" "https://hermes-arr-repair.chestr.dev:9089/radarr" \
            <<< "X-Hermes-Key: ${HERMES_ARR_KEY}"; then
        printf "%s - Cannot send event to Hermes\n" "$(date)" >&2
    fi
fi
