"""Read the current review receipt for one Arr alert without changing worker state."""

import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path


ALERT_NAME = "ArrImportNeedsReview"
DATABASE = Path("/opt/data/arr-repair/alerts.sqlite3")
MAX_REVIEWS = 256
CASE_NAME = re.compile(r"[a-f0-9]{16}")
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
    return hashlib.sha256(data).hexdigest()[:16]


def _message_text(value, download_id, limit):
    if not isinstance(value, str):
        return ""
    identity = rf"(?<![a-zA-Z0-9_-]){re.escape(download_id)}(?![a-zA-Z0-9_-])"
    value = re.sub(identity, "[download ID]", value, flags=re.IGNORECASE)
    value = SENSITIVE_TEXT.sub("[redacted]", value)
    value = "".join(char if char.isprintable() else " " for char in value)
    return " ".join(value.split())[:limit].strip()


def collect_arr_review(labels):
    app, case = labels.get("app"), labels.get("name")
    if (labels.get("alertname") != ALERT_NAME or labels.get("namespace") != "media"
            or not isinstance(app, str) or app not in QUEUE_URLS
            or not isinstance(case, str) or not CASE_NAME.fullmatch(case)):
        return {"status": "unknown", "error": "Invalid Arr review identity."}

    context = {"app": app, "case": f"ARR-{case[:8]}", "queue": QUEUE_URLS[app]}
    try:
        with closing(sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            rows = db.execute(
                "SELECT download_id, substr(title, 1, 512), substr(note, 1, 512) "
                "FROM alerts WHERE app = ? AND state = 'review' LIMIT ?",
                (app, MAX_REVIEWS + 1),
            ).fetchall()
    except sqlite3.Error:
        return {**context, "status": "unknown", "error": "The Arr review database could not be read."}

    if len(rows) > MAX_REVIEWS or any(not isinstance(row[0], str) or not row[0] for row in rows):
        return {**context, "status": "unknown", "error": "The Arr review result was incomplete."}
    matches = [row for row in rows if _case_name(app, row[0]) == case]
    if not matches:
        return {
            **context, "status": "cleared",
            "finding": "This download no longer has an active review. Check its queue or history for the import outcome.",
        }
    if len(matches) != 1:
        return {**context, "status": "unknown", "error": "The Arr review identity matched more than one row."}

    download_id, title, note = matches[0]
    result = {
        **context,
        "status": "review",
        "title": _message_text(title, download_id, 160),
        "finding": _message_text(note, download_id, 370),
    }
    if not result["finding"]:
        result["finding"] = "The worker recorded a manual review. Check the exact queue item before changing it."
    return result
