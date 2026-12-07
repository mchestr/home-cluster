"""Read active import review receipts for an existing Arr queue alert."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from time import time

from alertmanager_evidence import _timestamp


ALERT_APPS = {"SonarrQueueNotEmpty": "sonarr", "RadarrQueueNotEmpty": "radarr"}
DATABASE = Path("/opt/data/arr-repair/alerts.sqlite3")
MAX_REVIEWS = 256
MAX_CASES = 3
REVIEW_FRESHNESS_SECONDS = 5 * 60
ARR_RECEIPT_SEPARATOR = "/arr/"
ARR_REPAIR_SCRIPT = "arr-repair.py"
HERMES_PYTHON = "/opt/hermes/.venv/bin/python"
ARR_REPAIR_INTERVAL = 1
ARR_REPAIR_PAUSED_REASON = "The Alertmanager queue alert cleared"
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


def queue_alert_app(labels):
    name = labels.get("alertname")
    app = ALERT_APPS.get(name) if isinstance(name, str) else None
    return app if app and labels.get("app") == app and labels.get("namespace") == "media" else None


def arr_job_name(alert):
    app = queue_alert_app(alert.get("labels") or {})
    if not app:
        return None
    identity = json.dumps([alert["fingerprint"], alert["startsAt"]], separators=(",", ":"))
    reference = hashlib.sha256(identity.encode()).hexdigest()[:16]
    return f"Arr repair · {app} · {reference}"


def _read_reviews(app, starts_at):
    started = _timestamp(starts_at)
    if started is None:
        return [], "Invalid Arr queue alert start time."
    now = time()
    fresh_since = max(started.timestamp(), now - REVIEW_FRESHNESS_SECONDS)
    try:
        with closing(sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            columns = {column[1] for column in db.execute("PRAGMA table_info(alerts)")}
            active_only = " AND retired_at IS NULL" if "retired_at" in columns else ""
            rows = db.execute(
                "SELECT download_id, created, due, substr(title, 1, 512), substr(note, 1, 512) "
                f"FROM alerts WHERE app = ? AND state = 'review'{active_only} ORDER BY created, download_id LIMIT ?",
                (app, MAX_REVIEWS + 1),
            ).fetchall()
    except sqlite3.Error:
        return [], "The Arr review database could not be read."

    if len(rows) > MAX_REVIEWS or any(
        not isinstance(row[0], str) or not row[0]
        or not isinstance(row[1], (int, float)) or not isinstance(row[2], (int, float))
        for row in rows
    ):
        return [], "The Arr review result was incomplete."

    reviews = []
    for download_id, created, checked_at, title, note in rows:
        if not fresh_since <= checked_at <= now:
            continue
        finding = _message_text(note, download_id, 370) or "Check this download in the queue before changing it."
        identity = (app, download_id.casefold(), created, finding)
        token = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
        reviews.append((token, {
            "case": _case_name(app, download_id),
            "title": _message_text(title, download_id, 160),
            "finding": finding,
        }))
    if rows and not reviews:
        return [], "The repair job has not recently refreshed an Arr review for this queue alert."
    return reviews, None


def review_revisions(alert):
    """Return private, stable revision keys for the current alert receipt."""
    app = queue_alert_app(alert["labels"])
    if not app:
        return ()
    reviews, _ = _read_reviews(app, alert["startsAt"])
    return tuple(token for token, _ in reviews)


@dataclass(frozen=True)
class _EmptyReviewReceipt:
    database: Path
    batch_id: str
    fingerprint: str
    prefix: str


def _saved_revisions(database, receipt):
    rows = database.execute(
        "SELECT starts_at FROM occurrences WHERE batch_id = ? AND fingerprint = ? "
        "AND starts_at >= ? AND starts_at < ? LIMIT ?",
        (receipt.batch_id, receipt.fingerprint, receipt.prefix, receipt.prefix + "g", MAX_REVIEWS + 1),
    ).fetchall()
    if len(rows) > MAX_REVIEWS:
        raise sqlite3.DatabaseError("Too many stored Arr revisions")
    return {value[len(receipt.prefix):] for value, in rows}


def preferred_reviews(inbox, batch_id, alert):
    """Return saved revisions, a deferred empty receipt, or None for old jobs."""
    if not queue_alert_app(alert["labels"]):
        return None
    receipt = _EmptyReviewReceipt(
        inbox / "receipts.sqlite3", batch_id, alert["fingerprint"], alert["startsAt"] + ARR_RECEIPT_SEPARATOR,
    )
    try:
        with closing(sqlite3.connect(f"{receipt.database.as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            revisions = _saved_revisions(db, receipt)
    except sqlite3.Error:
        return None
    return receipt if revisions == {"empty"} else revisions or None


def _bind_empty_receipt(receipt, reviews):
    with closing(sqlite3.connect(f"{receipt.database.as_uri()}?mode=rw", uri=True, timeout=1)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        saved = _saved_revisions(db, receipt)
        if saved != {"empty"} or not reviews:
            return saved - {"empty"}

        # A webhook may have already assigned a newly found case to a follow-up.
        # Keep that ownership. Record only cases this initial brief can report.
        added = db.executemany(
            "INSERT INTO occurrences (fingerprint, starts_at, batch_id) VALUES (?, ?, ?) "
            "ON CONFLICT(fingerprint, starts_at) DO NOTHING",
            [(receipt.fingerprint, receipt.prefix + token, receipt.batch_id) for token, _ in reviews],
        ).rowcount
        if added == 0:
            return set()
        db.execute(
            "DELETE FROM occurrences WHERE fingerprint = ? AND starts_at = ? AND batch_id = ?",
            (receipt.fingerprint, receipt.prefix + "empty", receipt.batch_id),
        )
        return _saved_revisions(db, receipt)


def collect_arr_review(labels, starts_at, state, preferred=None):
    app = queue_alert_app(labels)
    if not app:
        return {"status": "unknown", "error": "Invalid Arr queue alert identity."}

    context = {
        "app": app,
        "queue": QUEUE_URLS[app],
        "scope": "The queue was nonempty for 60 minutes. This does not establish the age or status of any particular download.",
    }
    if state.get("status") != "active" or state.get("silenced") or state.get("inhibited"):
        return {
            **context, "status": "unknown",
            "error": "Alertmanager did not confirm this queue alert is currently active. The import outcome is unknown.",
        }
    reviews, error = _read_reviews(app, starts_at)
    if error:
        return {**context, "status": "unknown", "error": error}
    if isinstance(preferred, _EmptyReviewReceipt):
        try:
            preferred = _bind_empty_receipt(preferred, reviews)
        except sqlite3.Error:
            return {**context, "status": "unknown", "error": "The Arr review receipt could not be updated."}
    cases = [review for token, review in reviews if preferred is None or token in preferred]
    if not cases:
        finding = "Hermes has no active review receipt for this app." if not reviews else (
            "No current review matches the cases saved for this brief."
        )
        return {
            **context, "status": "no recorded review",
            "finding": f"{finding} The status of any import remains unknown.",
        }

    return {**context, "status": "review", "reviewCount": len(cases), "cases": cases[:MAX_CASES]}
