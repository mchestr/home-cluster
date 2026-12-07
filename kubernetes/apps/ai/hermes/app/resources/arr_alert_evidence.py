"""Read active import review receipts for an existing Arr queue alert."""

import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path


ALERT_APPS = {"SonarrQueueNotEmpty": "sonarr", "RadarrQueueNotEmpty": "radarr"}
DATABASE = Path("/opt/data/arr-repair/alerts.sqlite3")
MAX_REVIEWS = 256
MAX_CASES = 3
QUEUE_URLS = {
    "sonarr": "https://sonarr.chestr.dev/activity/queue",
    "radarr": "https://radarr.chestr.dev/activity/queue",
}
SENSITIVE_TEXT = re.compile(
    r"\S*[/\\@]\S*|\b(?:bearer|cookie|api[ _-]*key|token|pass(?:word|key)?|"
    r"secret|credentials?)\s*[:=]\s*\S*",
    re.IGNORECASE,
)


def _case_name(app, download_id):
    data = f"{app}:{download_id.casefold()}".encode()
    return "ARR-" + hashlib.sha256(data).hexdigest()[:8]


def _message_text(value, download_id, limit):
    if not isinstance(value, str):
        return ""
    identity = rf"(?<![a-zA-Z0-9_-]){re.escape(download_id)}(?![a-zA-Z0-9_-])"
    value = re.sub(identity, "[download ID]", value, flags=re.IGNORECASE)
    value = SENSITIVE_TEXT.sub("[redacted]", value)
    value = "".join(char if char.isprintable() else " " for char in value)
    return " ".join(value.split())[:limit].strip()


def collect_arr_review(labels):
    alert_name = labels.get("alertname")
    app = ALERT_APPS.get(alert_name) if isinstance(alert_name, str) else None
    if not app or labels.get("app") != app or labels.get("namespace") != "media":
        return {"status": "unknown", "error": "Invalid Arr queue alert identity."}

    context = {
        "app": app,
        "queue": QUEUE_URLS[app],
        "scope": "The queue was nonempty for 60 minutes. This does not establish the age or status of any particular download.",
    }
    try:
        with closing(sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            rows = db.execute(
                "SELECT download_id, substr(title, 1, 512), substr(note, 1, 512) "
                "FROM alerts WHERE app = ? AND state = 'review' ORDER BY created, download_id LIMIT ?",
                (app, MAX_REVIEWS + 1),
            ).fetchall()
    except sqlite3.Error:
        return {**context, "status": "unknown", "error": "The Arr review database could not be read."}

    if len(rows) > MAX_REVIEWS or any(not isinstance(row[0], str) or not row[0] for row in rows):
        return {**context, "status": "unknown", "error": "The Arr review result was incomplete."}
    if not rows:
        return {
            **context, "status": "no recorded review",
            "finding": "Hermes has no active review receipt for this app. The status of any import remains unknown.",
        }

    cases = []
    for download_id, title, note in rows[:MAX_CASES]:
        cases.append({
            "case": _case_name(app, download_id),
            "title": _message_text(title, download_id, 160),
            "finding": _message_text(note, download_id, 370) or "Check this download in the queue before changing it.",
        })
    return {**context, "status": "review", "reviewCount": len(rows), "cases": cases}
