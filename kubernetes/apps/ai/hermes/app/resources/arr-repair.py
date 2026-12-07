"""Diagnose and handle Sonarr and Radarr import alerts."""

import base64
import hashlib
import hmac
import http.client
import json
import logging
import os
import re
import sqlite3
import ssl
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PurePosixPath
from threading import Thread
from time import monotonic, sleep, time
from urllib.parse import urlencode, urlsplit

from arr_diagnostics import ARCHIVE_REASONS, diagnose, queue_reasons, temporary_lock, temporary_metadata
from arr_path_discovery import discover_paths, path_warning


APPS = {"sonarr": 8989, "radarr": 7878}
STATE = Path("/opt/data/arr-repair/alerts.sqlite3")
SIGNAL_ENV = Path("/etc/hermes-signal/.env")
RELAY_TLS = Path("/arr-repair-tls")
EVENT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DOWNLOAD_ROOT = PurePosixPath("/data/downloads")
TERMINAL_EVENTS = {"downloadFolderImported", "downloadFailed"}
ARCHIVE_SUFFIXES = re.compile(r"\.(?:rar|r\d{2}|7z|zip|[0-9]{3})$", re.IGNORECASE)
SIDECAR_EXTENSIONS = {
    ".ass", ".idx", ".jpeg", ".jpg", ".md5", ".nfo", ".png", ".sfv", ".srt",
    ".ssa", ".sub", ".txt", ".vtt", ".webp",
}
MAX_SAMPLE_DIRECTORIES = 16
DOWNLOAD_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
MAX_ACTIVE = 256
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
    def __init__(self, name):
        self.name = name
        self.key = os.environ[f"{name.upper()}_API_KEY"]
        self.relay_key = os.environ[f"{name.upper()}_HERMES_KEY"]

    def call(self, route, params=None, method="GET", body=None):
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
                PRIMARY KEY (app, download_id)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS deliveries (
                app TEXT NOT NULL,
                event_id TEXT NOT NULL,
                created REAL NOT NULL,
                PRIMARY KEY (app, event_id)
            )
        """)


def admit(app, download_id, event_id):
    now = time()
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM alerts WHERE state = 'done' AND due < ?", (now - RETENTION,))
        db.execute("DELETE FROM deliveries WHERE created < ?", (now - RETENTION,))
        if db.execute(
            "SELECT 1 FROM deliveries WHERE app = ? AND event_id = ?", (app, event_id)
        ).fetchone():
            return True
        job = db.execute(
            "SELECT state FROM alerts WHERE app = ? AND download_id = ?", (app, download_id)
        ).fetchone()
        if job is None or job["state"] == "done":
            if db.execute("SELECT count(*) FROM alerts WHERE state != 'done'").fetchone()[0] >= MAX_ACTIVE:
                return False
            db.execute(
                """
                INSERT INTO alerts (app, download_id, created, due) VALUES (?, ?, ?, ?)
                ON CONFLICT (app, download_id) DO UPDATE SET
                    created = excluded.created, due = excluded.due, state = 'inspect',
                    title = '', note = '', path = '', action_at = NULL
                """,
                (app, download_id, now, now + 10),
            )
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
    update(job, "review", note=reason, title=title if title is not None else job["title"])


def clean_title(value):
    return "".join(char for char in value if char.isprintable()).strip()[:200]


def notify_review(job):
    raw_url = next((
        line.partition("=")[2] for line in SIGNAL_ENV.read_text().splitlines()
        if line.startswith("SIGNAL_HTTP_URL=")
    ), "")
    url = urlsplit(raw_url)
    if url.scheme != "https" or url.hostname != "signal-cli.ai.svc.cluster.local":
        raise ValueError("Unexpected Signal RPC host")
    account = os.environ["HERMES_1PASS_SIGNAL_ACCOUNT"].strip()
    allowed = {
        item.strip() for item in os.environ["HERMES_1PASS_SIGNAL_ALLOWED_USERS"].split(",") if item.strip()
    }
    recipient = os.environ.get("ARR_REVIEW_RECIPIENT", "").strip()
    if not recipient and len(allowed) == 1:
        recipient = next(iter(allowed))
    if not account or recipient not in allowed:
        raise ValueError("Signal needs one approved operator")
    auth = base64.b64encode(f"{url.username}:{url.password}".encode()).decode()
    host = job["app"]
    reference = hashlib.sha256(f"{host}:{job['download_id'].casefold()}".encode()).hexdigest()[:8]
    message = (
        f"{host.capitalize()} import needs your review (ARR-{reference}).\n"
        f"{job['title'] or 'Download ' + job['download_id']}\n"
        f"{job['note']}\n"
        f"Queue: https://{host}.chestr.dev/activity/queue"
    )
    connection = http.client.HTTPSConnection(
        url.hostname, url.port, timeout=12, context=ssl.create_default_context()
    )
    reply = request(connection, "POST", "/api/v1/rpc", {"Authorization": f"Basic {auth}"}, {
        "jsonrpc": "2.0", "id": reference, "method": "send",
        "params": {"account": account, "recipient": [recipient], "message": message},
    })
    results = (reply.get("result") or {}).get("results", [])
    if reply.get("id") != reference or "error" in reply or not any(
        item.get("type") == "SUCCESS" or item.get("success") is True for item in results
    ):
        raise ValueError("Signal rejected the review message")
    update(job, "done")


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
    update(job, "verify-retry", RECHECK, title=title, action_at=time())
    arr.retry_import()


def inspect(arr, job):
    rows = arr.queue(job["download_id"])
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
    if arr.queue(job["download_id"]) != rows:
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
        reasons = queue_reasons(rows)
        if reasons:
            review_reasons(job, reasons, job["title"], attempt=problem)
        else:
            review(job, problem)
    else:
        update(job, job["state"], RECHECK)


def process_jobs(apps):
    next_discovery = monotonic() + DISCOVERY_INTERVAL
    next_pages = dict.fromkeys(apps, 1)
    while True:
        if monotonic() >= next_discovery:
            next_discovery = monotonic() + DISCOVERY_INTERVAL
            for arr in apps.values():
                try:
                    next_pages[arr.name] = discover_paths(
                        arr, admit, blocked, valid_path, queue_reasons, next_pages[arr.name]
                    )
                except (OSError, ValueError, TypeError, KeyError, http.client.HTTPException) as error:
                    logging.warning("%s path discovery failed (%s)", arr.name, type(error).__name__)
        with closing(database()) as db:
            job = db.execute(
                "SELECT * FROM alerts WHERE state != 'done' AND due <= ? ORDER BY due LIMIT 1",
                (time(),),
            ).fetchone()
        if job is None:
            sleep(2)
            continue
        try:
            if job["state"] == "review":
                notify_review(job)
            elif job["state"] == "inspect":
                inspect(apps[job["app"]], job)
            else:
                verify(apps[job["app"]], job)
        except (OSError, ValueError, TypeError, KeyError, http.client.HTTPException) as error:
            logging.warning("%s %s check failed (%s)", job["app"], job["state"], type(error).__name__)
            # State may have advanced before an ambiguous API write failure.
            # Leave that action in verification instead of sending it twice.
            with closing(database()) as db:
                current = db.execute(
                    "SELECT * FROM alerts WHERE app = ? AND download_id = ?",
                    (job["app"], job["download_id"]),
                ).fetchone()
            if current["state"] in {"verify-retry", "verify-blocklist"}:
                if time() - current["action_at"] >= VERIFY_WAIT:
                    review(current, "I could not check the result of the repair. Check the queue before trying it again.")
                else:
                    update(current, current["state"], RECHECK)
            elif current["state"] == "inspect" and time() - current["created"] >= PATH_WAIT:
                review(current, "I could not check the queue or download path for 30 minutes.")
            else:
                update(current, current["state"], RECHECK)


class Receiver(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *_args):
        pass

    def reply(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404)

    def do_POST(self):
        app = self.path.removeprefix("/")
        if app not in self.server.apps:
            self.reply(404)
            return
        provided = self.headers.get("X-Hermes-Key", "").encode()
        if not hmac.compare_digest(provided, self.server.apps[app].relay_key.encode()):
            self.reply(401)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length)) if 0 < length <= 512 else None
            download_id, event_id = data["downloadId"], data["eventId"]
            if set(data) != {"downloadId", "eventId"} or not (
                DOWNLOAD_ID.fullmatch(download_id) and EVENT_ID.fullmatch(event_id)
            ):
                raise ValueError("Invalid alert")
        except (ValueError, TypeError, KeyError, OSError):
            self.reply(400)
            return
        try:
            self.reply(202 if admit(app, download_id, event_id) else 503)
        except sqlite3.Error:
            logging.error("Could not save %s import alert", app)
            self.reply(503)


def main():
    logging.basicConfig(level=logging.INFO)
    apps = {name: Arr(name) for name in APPS}
    if not all(arr.key and arr.relay_key for arr in apps.values()):
        raise ValueError("Missing Arr API or webhook key")
    initialize()
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(RELAY_TLS / "tls.crt", RELAY_TLS / "tls.key")
    with HTTPServer(("0.0.0.0", 9089), Receiver) as server:
        server.apps = apps
        server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        Thread(target=server.serve_forever, daemon=True).start()
        process_jobs(apps)


if __name__ == "__main__":
    main()
