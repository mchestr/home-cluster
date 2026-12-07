"""Run a bounded Hermes repair check for one Alertmanager queue alert."""

import hashlib
import http.client
import json
import logging
import os
import re
import sqlite3
import sys
from base64 import b64decode
from contextlib import closing, contextmanager
from datetime import datetime
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path, PurePosixPath
from time import time
from urllib.parse import urlencode

# Hermes mounts this repair entry point separately from the Alertmanager helpers.
sys.path.insert(0, str(Path(__file__).with_name("alertmanager")))

from alertmanager_evidence import BATCH_ID, EvidenceUnavailable, _kubernetes_get, _object, read_batch
from alertmanager_investigation import _alert_state
from arr_alert_evidence import QUEUE_URLS, _case_name, queue_alert_app
from arr_diagnostics import ARCHIVE_REASONS, diagnose, queue_reasons, temporary_lock, temporary_metadata
from arr_queue_discovery import discover_blocked, path_warning


APPS = {"sonarr": 8989, "radarr": 7878}
HERMES_HOME = Path("/opt/data")
STATE = Path("/opt/data/arr-repair/alerts.sqlite3")
DOWNLOAD_ROOT = PurePosixPath("/data/downloads")
TERMINAL_EVENTS = {"downloadFolderImported", "downloadFailed"}
ARCHIVE_SUFFIXES = re.compile(r"\.(?:rar|r\d{2}|7z|zip|[0-9]{3})$", re.IGNORECASE)
SIDECAR_EXTENSIONS = {
    ".ass", ".idx", ".jpeg", ".jpg", ".md5", ".nfo", ".png", ".sfv", ".srt",
    ".ssa", ".sub", ".txt", ".vtt", ".webp",
}
MAX_SAMPLE_DIRECTORIES = 16
MAX_ACTIVE = 256
MAX_REPAIRS_PER_RUN = 4
MAX_CLEARANCE_CASES = 5
CLEARANCE_RETRY_WAIT = 5 * 60
PATH_WAIT = 30 * 60
ARCHIVE_WAIT = 60 * 60
LOCK_WAIT = 10 * 60
TITLE_WAIT = 48 * 60 * 60
DISCOVERY_INTERVAL = 60
QUEUE_WAIT = 90
VERIFY_WAIT = 5 * 60
RETENTION = 30 * 24 * 3600
MAX_RESPONSE = 4 * 1024 * 1024
RECHECK = 30


SECRET_PATH = "/api/v1/namespaces/ai/secrets/hermes-arr-secret"
KEY_NAMES = {"sonarr": "SONARR_API_KEY", "radarr": "RADARR_API_KEY"}


def get_arr_key(app):
    name = KEY_NAMES[app]
    secret = _object(_kubernetes_get(SECRET_PATH))
    value = _object(secret.get("data")).get(name)
    try:
        key = b64decode(value, validate=True).decode("ascii").strip()
    except (TypeError, ValueError):
        raise EvidenceUnavailable("Arr credentials are invalid") from None
    if not key or not key.isprintable() or any(char.isspace() for char in key):
        raise EvidenceUnavailable("Arr credentials are invalid")
    return key


def request(connection, method, route, headers, body=None):
    with closing(connection):
        if body is not None:
            body = json.dumps(body).encode()
            headers = {**headers, "Content-Type": "application/json"}
        connection.request(method, route, body, headers)
        response = connection.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        if response.status >= 300 or len(raw) > MAX_RESPONSE:
            raise ValueError(f"Unexpected API response (HTTP {response.status})")
        return json.loads(raw) if raw else None


class Arr:
    def __init__(self, name, alert=None, *, key=None):
        self.name = name
        self.alert = alert
        self.key = key

    def call(self, route, params=None, method="GET", body=None):
        if self.key is None:
            self.key = get_arr_key(self.name)
        query = f"?{urlencode(params)}" if params else ""
        connection = http.client.HTTPConnection(
            f"{self.name}.media.svc.cluster.local", APPS[self.name], timeout=12
        )
        return request(connection, method, f"/api/v3/{route}{query}", {"X-Api-Key": self.key}, body)

    def queue(self, download_id):
        return [
            row for row in self.call("queue/details")
            if (row.get("downloadId") or "").casefold() == download_id.casefold()
        ]

    def history(self, download_id):
        return self.call("history", {"downloadId": download_id, "pageSize": 100})["records"]

    def list_files(self, path):
        return self.call("filesystem", {"path": f"{path}/", "includeFiles": "true"})

    def path_type(self, path):
        listing = self.list_files(path.parent)
        for group, kind in (("files", "file"), ("directories", "folder")):
            if any(item["path"].rstrip("/") == str(path) for item in listing[group]):
                return kind
        return None

    def videos(self, path, path_type):
        if path_type == "file":
            return {str(path)}
        if path_type == "folder":
            return {item["path"] for item in self.call("filesystem/mediafiles", {"path": str(path)})}
        return set()

    def inventory(self, path, path_type):
        if path_type == "file":
            return {str(path)}, True
        if path_type is None:
            return set(), False

        pending = [path]
        seen = set()
        files = set()
        complete = True
        while pending:
            directory = pending.pop()
            if directory in seen or len(seen) >= MAX_SAMPLE_DIRECTORIES:
                return files, False
            seen.add(directory)
            listing = self.list_files(directory)
            if not listing["files"] and not listing["directories"]:
                complete = False
            for item in listing["directories"]:
                child = PurePosixPath(item["path"])
                if child.parent != directory:
                    return files, False
                pending.append(child)
            for item in listing["files"]:
                file = PurePosixPath(item["path"])
                if file.parent != directory:
                    return files, False
                files.add(str(file))
        return files, complete

    def import_candidates(self, row):
        return self.call("manualimport", {
            "downloadId": row["downloadId"], "filterExistingFiles": "false"
        })

    def search_blocker(self, row):
        config = self.call("config/downloadclient")
        if not (config["autoRedownloadFailed"] and config["autoRedownloadFailedFromInteractiveSearch"]):
            return "The app has failed download replacement disabled."
        media_key = "seriesId" if self.name == "sonarr" else "movieId"
        if not row.get(media_key):
            return "The queue has no confirmed movie or series for replacement."
        history = self.history(row["downloadId"])
        if any(item["eventType"] == "downloadFolderImported" for item in history):
            return "This download already imported media."
        if any(item["eventType"] == "downloadFailed" for item in history):
            return "The app already marked this download as failed."
        if not any(
            item["eventType"] == "grabbed" and item.get(media_key) == row[media_key]
            for item in history
        ):
            return "The app has no matching grab in its history."
        indexers = [
            item for item in self.call("indexer")
            if item.get("enableAutomaticSearch") and item.get("supportsSearch") is not False
        ]
        if any(item.get("tags") for item in indexers):
            resource = "series" if self.name == "sonarr" else "movie"
            tags = set(self.call(f"{resource}/{row[media_key]}")["tags"])
        else:
            tags = set()
        indexers = [
            item for item in indexers
            if item.get("tags") == [] or tags.intersection(item.get("tags") or [])
        ]
        alerts = [
            item for item in self.call("health")
            if item.get("source") in {"IndexerStatusCheck", "IndexerLongTermStatusCheck"}
        ]
        if any(health.get("type") == "error" for health in alerts):
            return "The app reports that all indexers are unavailable."
        if not any(
            item.get("name") and not any(item["name"] in (alert.get("message") or "") for alert in alerts)
            for item in indexers
        ):
            return "The app has no eligible automatic-search indexer without an outage warning."
        return None

    def metadata_deadline(self, rows):
        episodes = {row.get("episodeId") for row in rows}
        if None in episodes or not episodes or len(episodes) > 16:
            return None
        details = [self.call(f"episode/{episode}") for episode in episodes]
        dates = [
            episode.get("airDateUtc") for episode in details
            if not (episode.get("title") or "").strip() or episode["title"] == "TBA"
        ]
        if not dates or not all(dates):
            return None
        newest = max(datetime.fromisoformat(date).timestamp() for date in dates)
        return newest + TITLE_WAIT

    def queue_alert_active(self):
        return self.alert is not None and alert_is_active(_alert_state(self.alert))

    def blocklist(self, row):
        self.call(f"queue/{row['id']}", {
            "removeFromClient": "false", "blocklist": "true",
            "skipRedownload": "false", "changeCategory": "false",
        }, method="DELETE")

    def retry_import(self):
        # Use the normal monitored-download task. It applies Arr's regular
        # import checks and keeps the download linked to its client history.
        self.call("command", method="POST", body={"name": "RefreshMonitoredDownloads"})


def database():
    db = sqlite3.connect(STATE, timeout=3)
    db.row_factory = sqlite3.Row
    return db


def initialize():
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                app TEXT NOT NULL,
                download_id TEXT NOT NULL COLLATE NOCASE,
                created REAL NOT NULL,
                due REAL NOT NULL,
                state TEXT NOT NULL DEFAULT 'inspect',
                title TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                path TEXT NOT NULL DEFAULT '',
                action_at REAL,
                review_signature TEXT NOT NULL DEFAULT '',
                occurrence TEXT NOT NULL DEFAULT '',
                retired_at REAL,
                clearance_emitted_at REAL,
                PRIMARY KEY (app, download_id)
            )
        """)
        columns = {column["name"] for column in db.execute("PRAGMA table_info(alerts)")}
        if "review_signature" not in columns:
            db.execute("ALTER TABLE alerts ADD COLUMN review_signature TEXT NOT NULL DEFAULT ''")
        if "occurrence" not in columns:
            db.execute("ALTER TABLE alerts ADD COLUMN occurrence TEXT NOT NULL DEFAULT ''")
        if "retired_at" not in columns:
            db.execute("ALTER TABLE alerts ADD COLUMN retired_at REAL")
        if "clearance_emitted_at" not in columns:
            db.execute("ALTER TABLE alerts ADD COLUMN clearance_emitted_at REAL")
        # The old worker had no alert scope. Let a live queue scan bind these
        # cases without letting unscoped records consume active capacity.
        db.execute(
            "UPDATE alerts SET retired_at = ? WHERE occurrence = '' AND retired_at IS NULL "
            "AND state IN ('inspect', 'review', 'watch')",
            (time(),),
        )
        db.execute("""
            CREATE TABLE IF NOT EXISTS deliveries (
                app TEXT NOT NULL,
                event_id TEXT NOT NULL,
                created REAL NOT NULL,
                PRIMARY KEY (app, event_id)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS discovery (
                app TEXT PRIMARY KEY,
                occurrence TEXT NOT NULL,
                page INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS clearance_notices (
                app TEXT NOT NULL,
                occurrence TEXT NOT NULL,
                cases_json TEXT NOT NULL,
                attempted_at REAL,
                attempt_id TEXT,
                attempt_job_id TEXT,
                PRIMARY KEY (app, occurrence)
            )
        """)


def capacity_available(db, app):
    return db.execute(
        "SELECT count(*) FROM alerts WHERE app = ? AND state != 'done' "
        "AND (retired_at IS NULL OR state IN ('verify-retry', 'verify-blocklist'))",
        (app,),
    ).fetchone()[0] < MAX_ACTIVE


def admit(app, download_id, event_id, occurrence=""):
    now = time()
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "DELETE FROM alerts WHERE due < ? AND (state = 'done' OR "
            "(retired_at < ? AND action_at IS NULL AND state IN ('inspect', 'review', 'watch')))",
            (now - RETENTION, now - RETENTION),
        )
        db.execute("DELETE FROM deliveries WHERE created < ?", (now - RETENTION,))
        job = db.execute(
            "SELECT state, occurrence, retired_at FROM alerts WHERE app = ? AND download_id = ?",
            (app, download_id),
        ).fetchone()
        retired = job is not None and job["retired_at"] is not None
        delivery = db.execute(
            "SELECT 1 FROM deliveries WHERE app = ? AND event_id = ?", (app, event_id)
        ).fetchone()
        if (
            occurrence and job and (retired or occurrence != job["occurrence"])
            and job["state"] in {"inspect", "review", "watch"}
        ):
            if retired and not capacity_available(db, app):
                return False
            # A current queue confirms the blocker. An absent receipt does
            # not establish a new grab or permit another ambiguous repair.
            db.execute(
                "UPDATE alerts SET occurrence = ?, retired_at = NULL WHERE app = ? AND download_id = ?",
                (occurrence, app, download_id),
            )
        elif not delivery and (job is None or job["state"] == "done"):
            if not capacity_available(db, app):
                return False
            db.execute(
                """
                INSERT INTO alerts (app, download_id, created, due, occurrence) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (app, download_id) DO UPDATE SET
                    created = excluded.created, due = excluded.due, state = 'inspect',
                    title = '', note = '', path = '', action_at = NULL, review_signature = '',
                    occurrence = excluded.occurrence, retired_at = NULL, clearance_emitted_at = NULL
                """,
                (app, download_id, now, now, occurrence),
            )
        if not delivery:
            db.execute("INSERT INTO deliveries (app, event_id, created) VALUES (?, ?, ?)", (app, event_id, now))
    return True


def update(job, state, delay=0, **details):
    values = {"state": state, "due": time() + delay, **details}
    assignments = ", ".join(f"{name} = ?" for name in values)
    with closing(database()) as db, db:
        db.execute(
            f"UPDATE alerts SET {assignments} WHERE app = ? AND download_id = ?",
            (*values.values(), job["app"], job["download_id"]),
        )


def review(job, reason, title=None):
    update(
        job, "review", note=reason, title=title if title is not None else job["title"],
        review_signature=job["review_signature"],
    )


def clean_title(value):
    return "".join(char for char in value if char.isprintable()).strip()[:200]


def valid_path(rows):
    paths = {row.get("outputPath") or "" for row in rows}
    if len(paths) != 1:
        return None
    raw = paths.pop()
    path = PurePosixPath(raw)
    if not path.is_relative_to(DOWNLOAD_ROOT) or path == DOWNLOAD_ROOT or ".." in path.parts:
        return None
    return path


def blocked(rows):
    return bool(rows) and all(
        row.get("status") == "completed"
        and row.get("trackedDownloadState") in {"importPending", "importBlocked"}
        and row.get("trackedDownloadStatus") in {"warning", "error"}
        for row in rows
    )


def review_reasons(job, reasons, title, attempt=""):
    finding, next_step = diagnose(reasons)
    review(job, " ".join(filter(None, (attempt, finding, next_step))), title)


def candidate_reasons(candidates):
    return {
        item["reason"] for candidate in candidates for item in candidate["rejections"]
        if isinstance(item.get("reason"), str)
    }


def wait_for_transient(arr, job, rows, reasons, title):
    if temporary_lock(reasons) and time() - job["created"] < LOCK_WAIT:
        update(job, "inspect", RECHECK, title=title)
        return True
    if arr.name == "sonarr" and temporary_metadata(reasons):
        expiry = arr.metadata_deadline(rows)
        remaining = expiry - time() if expiry is not None else None
        if remaining is not None and -2 * RECHECK < remaining <= TITLE_WAIT:
            update(job, "inspect", max(RECHECK, min(300, remaining + RECHECK)), title=title)
            return True
    return False


def sample_blocker(files, complete, videos, candidates):
    if not complete:
        return "The app could not list the complete download."
    if not videos or {candidate["path"] for candidate in candidates} != videos or not videos <= files:
        return f"Manual Import could not account for all video files ({len(videos)} on disk, {len(candidates)} results)."
    other_files = files - videos
    extensions = {
        suffix if re.fullmatch(r"\.[a-z0-9]{1,10}", suffix) else "(unrecognized extension)"
        for entry in other_files if (suffix := PurePosixPath(entry).suffix.lower()) not in SIDECAR_EXTENSIONS
    }
    if extensions:
        return "The download contains other file types: " + ", ".join(sorted(extensions)[:4]) + "."
    if any([item["reason"] for item in candidate["rejections"]] != ["Sample"] for candidate in candidates):
        return "Manual Import did not classify every video as sample-only."
    return None


def matched_candidates(app, rows, videos, candidates):
    candidates = [candidate for candidate in candidates if candidate["path"] in videos]
    if app == "radarr":
        target = rows[0].get("movieId")
        return [
            candidate for candidate in candidates
            if target and (candidate.get("movie") or {}).get("id") == target
        ]
    series = rows[0].get("seriesId")
    episodes = {row.get("episodeId") for row in rows}
    return [
        candidate for candidate in candidates
        if series and None not in episodes and (candidate.get("series") or {}).get("id") == series
        and candidate.get("episodes") and {episode["id"] for episode in candidate["episodes"]} <= episodes
    ]


def retry_import(arr, job, title):
    if not arr.queue_alert_active():
        update(job, "inspect", RECHECK, title=title)
        return
    update(job, "verify-retry", RECHECK, title=title, action_at=time())
    arr.retry_import()


def queue_signature(rows):
    evidence = json.dumps([sorted(queue_reasons(rows)), str(valid_path(rows))])
    return hashlib.sha256(evidence.encode()).hexdigest()


def reconcile_reviews(arr, occurrence=""):
    with closing(database()) as db:
        jobs = db.execute(
            "SELECT * FROM alerts WHERE app = ? AND occurrence = ? AND retired_at IS NULL "
            "AND state IN ('review', 'watch') "
            "ORDER BY due LIMIT ?",
            (arr.name, occurrence, MAX_ACTIVE),
        ).fetchall()
    if not jobs:
        return

    records = {}
    for row in arr.call("queue/details"):
        download_id = row.get("downloadId") or ""
        records.setdefault(download_id.casefold(), []).append(row)
    for job in jobs:
        rows = records.get(job["download_id"].casefold(), [])
        if not rows:
            action_at = job["action_at"]
            if (
                job["state"] == "review" and action_at is not None
                and time() - action_at < PATH_WAIT
                and not has_history(arr, job["download_id"], TERMINAL_EVENTS, action_at - 5)
            ):
                continue
            update(job, "done")
        elif not blocked(rows):
            update(job, "watch")
        else:
            signature = queue_signature(rows)
            changed = job["review_signature"] and signature != job["review_signature"]
            if changed and job["action_at"] is None:
                update(job, "inspect", review_signature=signature)
            elif changed:
                finding, next_step = diagnose(queue_reasons(rows))
                update(
                    job, "review", review_signature=signature,
                    note=f"A repair was already requested for this download. {finding} {next_step}",
                )
            else:
                update(job, "review", review_signature=signature)


def inspect(arr, job):
    rows = arr.queue(job["download_id"])
    job = {**dict(job), "review_signature": queue_signature(rows)}
    elapsed = time() - job["created"]
    if not rows:
        if has_history(arr, job["download_id"], TERMINAL_EVENTS, job["created"] - QUEUE_WAIT):
            update(job, "done")
        elif elapsed < QUEUE_WAIT:
            update(job, "inspect", RECHECK)
        else:
            review(job, "The download left the queue. History shows no import or failure for this download.")
        return

    row = rows[0]
    title = clean_title(row.get("title") or "")
    reasons = queue_reasons(rows)
    if not blocked(rows):
        if elapsed < QUEUE_WAIT:
            update(job, "inspect", RECHECK, title=title)
        elif all(entry.get("trackedDownloadStatus") == "ok" for entry in rows):
            update(job, "done", title=title)
        else:
            review_reasons(job, reasons, title)
        return

    path = valid_path(rows)
    if path is None or (job["path"] and job["path"] != str(path)):
        if reasons:
            review_reasons(job, reasons, title)
        else:
            review(job, "The queue has no stable local download path. Check the download client's reported path.", title)
        return

    if wait_for_transient(arr, job, rows, reasons, title):
        return

    path_issue = path_warning(reasons, path)
    metadata_and_sample = arr.name == "sonarr" and "Sample" in reasons and temporary_metadata(reasons - {"Sample"})
    sample_issue = reasons == {"Sample"} or metadata_and_sample
    archive_issue = bool(reasons & ARCHIVE_REASONS) and reasons <= ARCHIVE_REASONS | {"Sample"}
    if not (path_issue or sample_issue or archive_issue):
        review_reasons(job, reasons, title)
        return

    path_type = arr.path_type(path)
    files, complete = arr.inventory(path, path_type)
    videos = arr.videos(path, path_type)
    archives = sum(bool(ARCHIVE_SUFFIXES.search(entry)) for entry in files)
    candidates = arr.import_candidates(row) if videos else []
    matched = matched_candidates(arr.name, rows, videos, candidates)
    if archive_issue or archives:
        # Extracted videos may still be accompanied by the original
        # archives. Report other rejections from the extracted video now.
        extracted = [
            candidate for candidate in matched
            if "Sample" not in candidate_reasons([candidate])
        ]
        rejected = candidate_reasons(extracted)
        if any(not candidate["rejections"] for candidate in extracted):
            retry_import(arr, job, title)
        elif rejected and not rejected <= ARCHIVE_REASONS:
            if not wait_for_transient(arr, job, rows, rejected, title):
                review_reasons(job, rejected, title)
        elif elapsed < ARCHIVE_WAIT:
            update(job, "inspect", DISCOVERY_INTERVAL, title=title, path=str(path))
        else:
            inventory = f"I found {archives} archive parts." if archives else "The app detected an archive."
            torrent_root = DOWNLOAD_ROOT / "torrents" / "complete" / arr.name
            extractor = "the Unpackerr job" if path.is_relative_to(torrent_root) else "the download client's extraction"
            review(job, f"{inventory} No eligible video appeared within 60 minutes. Do you want me to check {extractor}?", title)
        return

    if path_issue:
        rejected = candidate_reasons(matched or candidates)
        if any(not candidate["rejections"] for candidate in matched):
            retry_import(arr, job, title)
        elif wait_for_transient(arr, job, rows, rejected, title):
            return
        elif not videos and elapsed < PATH_WAIT:
            update(job, "inspect", RECHECK, title=title, path=str(path))
        elif not videos:
            evidence = "The download path is missing or unreadable" if path_type is None else "The download path has no video files"
            review(job, f"{evidence} after 30 minutes. Check the download client and its storage.", title)
        elif rejected:
            review_reasons(job, rejected, title)
        else:
            review(job, f"The path contains {len(videos)} video files. The app could not match an eligible file to the queued item.", title)
        return

    if metadata_and_sample:
        if not wait_for_transient(arr, job, rows, reasons - {"Sample"}, title):
            review_reasons(job, reasons, title)
        return

    problem = sample_blocker(files, complete, videos, candidates)
    if problem:
        review(job, f"{problem} Do you want me to check the files before searching again?", title)
        return
    problem = arr.search_blocker(row)
    if problem:
        review(job, f"All {len(videos)} video files are samples. {problem} Do you want me to check replacement options?", title)
        return
    if arr.queue(job["download_id"]) != rows or not arr.queue_alert_active():
        update(job, "inspect", RECHECK, title=title)
        return
    update(job, "verify-blocklist", RECHECK, title=title, action_at=time())
    arr.blocklist(row)


def has_history(arr, download_id, events, since):
    return any(
        item["eventType"] in events and datetime.fromisoformat(item["date"]).timestamp() >= since
        for item in arr.history(download_id)
    )


def verify(arr, job):
    if job["state"] == "verify-blocklist":
        expected = {"downloadFailed"}
        problem = "I could not verify that the sample release was blocklisted and sent for replacement search."
    else:
        expected = {"downloadFolderImported"}
        problem = "The import retry ran or was requested. I could not confirm that the download finished importing."
    rows = arr.queue(job["download_id"])
    if not rows and has_history(arr, job["download_id"], expected, job["action_at"] - 5):
        update(job, "done")
    elif time() - job["action_at"] >= VERIFY_WAIT:
        job = {**dict(job), "review_signature": queue_signature(rows)}
        reasons = queue_reasons(rows)
        if reasons:
            review_reasons(job, reasons, job["title"], attempt=problem)
        else:
            review(job, problem)
    else:
        update(job, job["state"], RECHECK)



def alert_is_active(state):
    return state["status"] == "active" and not state.get("silenced") and not state.get("inhibited")


@contextmanager
def app_lock(app):
    descriptor = os.open(STATE.parent / f"{app}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def discover(arr, occurrence):
    with closing(database()) as db:
        cursor = db.execute(
            "SELECT page FROM discovery WHERE app = ? AND occurrence = ?", (arr.name, occurrence)
        ).fetchone()
    start_page = cursor["page"] if cursor else 1

    def accept(app, download_id, event_id):
        return admit(app, download_id, event_id, occurrence)

    next_page = discover_blocked(arr, accept, blocked, start_page)
    with closing(database()) as db, db:
        db.execute(
            """
            INSERT INTO discovery VALUES (?, ?, ?)
            ON CONFLICT (app) DO UPDATE SET
                occurrence = excluded.occurrence, page = excluded.page
            """,
            (arr.name, occurrence, next_page),
        )


def run_job(arr, job):
    try:
        if job["state"] == "inspect":
            inspect(arr, job)
        else:
            verify(arr, job)
    except (OSError, ValueError, TypeError, KeyError, http.client.HTTPException) as error:
        logging.warning("%s %s check failed (%s)", arr.name, job["state"], type(error).__name__)
        # An ambiguous API write must remain in verification after any error.
        with closing(database()) as db:
            current = db.execute(
                "SELECT * FROM alerts WHERE app = ? AND download_id = ?",
                (arr.name, job["download_id"]),
            ).fetchone()
        if current["state"] in {"verify-retry", "verify-blocklist"}:
            if time() - current["action_at"] >= VERIFY_WAIT:
                review(current, "I could not check the repair result. Check the queue before trying it again.")
            else:
                update(current, current["state"], RECHECK)
        elif current["state"] == "inspect" and time() - current["created"] >= PATH_WAIT:
            review(current, "I could not check the queue or download path for 30 minutes.")
        else:
            update(current, current["state"], RECHECK)


def alert_occurrence(alert):
    return f"{alert['fingerprint']}/{alert['startsAt']}"


def read_notice(app, occurrence):
    with closing(database()) as db:
        return db.execute(
            "SELECT * FROM clearance_notices WHERE app = ? AND occurrence = ?",
            (app, occurrence),
        ).fetchone()


def run_once(arr, alert, job_id=None):
    """Return true when the occurrence ended and no verification or notice remains."""
    occurrence = alert_occurrence(alert)
    notice = read_notice(arr.name, occurrence)
    if notice is not None and send_clearance_notice(notice, job_id):
        notice = None

    state = _alert_state(alert)
    active = alert_is_active(state)
    if active or state["status"] == "not listed":
        # Legacy worker actions had no stored alert identity. This exact
        # alert can inherit their read-only verification and outcome notices.
        with closing(database()) as db, db:
            db.execute(
                "UPDATE alerts SET occurrence = ? WHERE app = ? AND occurrence = '' "
                "AND action_at IS NOT NULL AND state IN ('verify-retry', 'verify-blocklist', 'review', 'watch')",
                (occurrence, arr.name),
            )
    if active:
        with closing(database()) as db, db:
            db.execute(
                "UPDATE alerts SET retired_at = ? WHERE app = ? AND occurrence != ? "
                "AND retired_at IS NULL AND state IN ('inspect', 'review', 'watch')",
                (time(), arr.name, occurrence),
            )
        try:
            discover(arr, occurrence)
            reconcile_reviews(arr, occurrence)
        except (OSError, ValueError, TypeError, KeyError, http.client.HTTPException) as error:
            logging.warning("%s queue discovery failed (%s)", arr.name, type(error).__name__)

    with closing(database()) as db:
        due = db.execute(
            """
            SELECT * FROM alerts
            WHERE app = ? AND due <= ?
              AND (state IN ('verify-retry', 'verify-blocklist')
                   OR (state = 'inspect' AND occurrence = ? AND retired_at IS NULL AND ?))
            ORDER BY state = 'inspect', due LIMIT ?
            """,
            (arr.name, time(), occurrence, active, MAX_REPAIRS_PER_RUN),
        ).fetchall()
    for job in due:
        run_job(arr, job)

    if state["status"] != "not listed" or notice is not None:
        return False
    if finish_occurrence(arr.name, occurrence):
        return True
    notice = read_notice(arr.name, occurrence)
    if notice is not None:
        send_clearance_notice(notice, job_id)
    return False


def finish_occurrence(app, occurrence):
    with closing(database()) as db, db:
        db.execute(
            "UPDATE alerts SET retired_at = ? WHERE app = ? AND occurrence = ? "
            "AND retired_at IS NULL AND state IN ('inspect', 'review', 'watch')",
            (time(), app, occurrence),
        )
        inflight = db.execute(
            "SELECT 1 FROM alerts WHERE app = ? AND state IN ('verify-retry', 'verify-blocklist') LIMIT 1",
            (app,),
        ).fetchone()
        if inflight is not None:
            return False
        uncertain = db.execute(
            "SELECT download_id, action_at FROM alerts WHERE app = ? AND occurrence = ? "
            "AND action_at IS NOT NULL AND clearance_emitted_at IS NULL AND state IN ('review', 'watch') "
            "ORDER BY download_id",
            (app, occurrence),
        ).fetchall()
        if uncertain:
            db.execute(
                "INSERT INTO clearance_notices (app, occurrence, cases_json) VALUES (?, ?, ?)",
                (app, occurrence, json.dumps([tuple(row) for row in uncertain])),
            )
    return not uncertain


def send_clearance_notice(notice, job_id):
    """Offer a pending notice to Hermes delivery, or confirm its exact prior send."""
    if not job_id:
        return False
    from cron.executions import cancellable_execution, get_execution

    app, occurrence = notice["app"], notice["occurrence"]
    cases = json.loads(notice["cases_json"])
    try:
        previous = get_execution(notice["attempt_id"]) if notice["attempt_id"] else None
        if previous and previous["job_id"] == notice["attempt_job_id"]:
            if previous["status"] == "completed" and previous.get("delivery_outcome") == "delivered":
                with closing(database()) as db, db:
                    db.executemany(
                        "UPDATE alerts SET clearance_emitted_at = ? "
                        "WHERE app = ? AND download_id = ? AND action_at = ?",
                        [(time(), app, download_id, action_at) for download_id, action_at in cases],
                    )
                    db.execute("DELETE FROM clearance_notices WHERE app = ? AND occurrence = ?", (app, occurrence))
                return True
            if previous["status"] in {"claimed", "running"} or previous.get("delivery_outcome") == "queued":
                return False
        now = time()
        if notice["attempted_at"] is not None and now - notice["attempted_at"] < CLEARANCE_RETRY_WAIT:
            return False
        current = cancellable_execution(job_id)
    except (OSError, sqlite3.Error):
        logging.warning("Hermes could not check the Arr notice delivery")
        return False
    if (
        not current or current["job_id"] != job_id or current["status"] != "running"
        or current["pid"] != os.getppid() or current["id"] == notice["attempt_id"]
    ):
        return False

    with closing(database()) as db, db:
        db.execute(
            "UPDATE clearance_notices SET attempted_at = ?, attempt_id = ?, attempt_job_id = ? "
            "WHERE app = ? AND occurrence = ?",
            (now, current["id"], job_id, app, occurrence),
        )
    references = ", ".join(_case_name(app, download_id) for download_id, _ in cases[:MAX_CLEARANCE_CASES])
    more = len(cases) - MAX_CLEARANCE_CASES
    if more > 0:
        references += f" and {more} more"
    suffix = "s" if len(cases) > 1 else ""
    print(
        f"Hermes could not confirm {len(cases)} {app.capitalize()} repair request{suffix}.\n"
        f"Review {references} in Hermes. {QUEUE_URLS[app]}"
    )
    return False


def read_alert(batch_dir):
    alerts = read_batch(batch_dir.parent, batch_dir.name)
    return alerts[0] if len(alerts) == 1 and queue_alert_app(alerts[0]["labels"]) else None


def owned_repair_job(alert, batch_dir):
    from arr_alert_evidence import HERMES_PYTHON, ARR_REPAIR_INTERVAL, ARR_REPAIR_SCRIPT, arr_job_name

    # The script lives on the data volume. Import the cron package installed
    # alongside the Hermes gateway even when Python drops inherited PYTHONPATH.
    if "/opt/hermes" not in sys.path:
        sys.path.append("/opt/hermes")
    os.environ["HERMES_HOME"] = str(HERMES_HOME)
    from cron.jobs import list_jobs

    jobs = [
        job for job in list_jobs(include_disabled=True)
        if job.get("name") == arr_job_name(alert)
        and job.get("script") == ARR_REPAIR_SCRIPT
        and job.get("interpreter") == HERMES_PYTHON
        and job.get("workdir") == str(batch_dir)
        and job.get("no_agent") is True
        and job.get("deliver") == "signal"
        and job.get("failure_deliver") == "local"
        and job.get("wrap_response") is False
        and job.get("schedule", {}).get("kind") == "interval"
        and job["schedule"].get("minutes") == ARR_REPAIR_INTERVAL
        and (job.get("repeat") or {}).get("times") is None
        and job.get("enabled_toolsets") == []
        and job.get("enabled")
    ]
    return jobs[0] if len(jobs) == 1 else None


def pause_repair(alert, batch_dir, job_id):
    from arr_alert_evidence import ARR_REPAIR_PAUSED_REASON
    from cron.jobs import _jobs_lock, pause_job

    with _jobs_lock():
        current = owned_repair_job(alert, batch_dir)
        if current is not None and current["id"] == job_id:
            pause_job(job_id, ARR_REPAIR_PAUSED_REASON)


def main(workdir=None):
    logging.basicConfig(level=logging.INFO)
    batch_dir = (workdir or Path.cwd()).absolute()
    if batch_dir.parent != HERMES_HOME / "alertmanager-inbox" or not BATCH_ID.fullmatch(batch_dir.name):
        return
    try:
        alert = read_alert(batch_dir)
    except (OSError, ValueError, KeyError, TypeError):
        logging.warning("The Arr repair job could not read its alert")
        return
    if alert is None:
        return
    job = owned_repair_job(alert, batch_dir)
    if job is None:
        return

    app = queue_alert_app(alert["labels"])
    initialize()
    with app_lock(app) as acquired:
        if not acquired:
            return
        try:
            finished = run_once(Arr(app, alert), alert, job["id"])
        except EvidenceUnavailable:
            logging.warning("The Arr repair job could not read its credentials")
            return
        if finished:
            pause_repair(alert, batch_dir, job["id"])


if __name__ == "__main__":
    main()
