"""Handle the two approved repairs for Sonarr and Radarr import alerts."""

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
from time import sleep, time
from urllib.parse import urlencode, urlsplit


APPS = {"sonarr": 8989, "radarr": 7878}
STATE = Path("/opt/data/arr-repair/alerts.sqlite3")
SIGNAL_ENV = Path("/etc/hermes-signal/.env")
RELAY_TLS = Path("/arr-repair-tls")
EVENT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DOWNLOAD_ROOT = PurePosixPath("/data/downloads")
TERMINAL_EVENTS = {"downloadFolderImported", "downloadFailed"}
SUMMARY_TITLES = {
    "One or more episodes expected in this release were not imported or missing from the release",
    "One or more movies expected in this release were not imported or missing",
}
SIDECAR_EXTENSIONS = {
    ".ass", ".idx", ".jpeg", ".jpg", ".md5", ".nfo", ".png", ".sfv", ".srt",
    ".ssa", ".sub", ".txt", ".vtt", ".webp",
}
MAX_SAMPLE_DIRECTORIES = 16
DOWNLOAD_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
MAX_ACTIVE = 256
PATH_WAIT = 30 * 60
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

    def only_videos_and_metadata(self, path, videos):
        # Reject archives and unknown payloads. A bounded scan keeps a path
        # with an unexpectedly large directory tree out of automatic repair.
        pending = [path]
        seen = set()
        files = set()
        while pending:
            directory = pending.pop()
            if directory in seen or len(seen) >= MAX_SAMPLE_DIRECTORIES:
                return False
            seen.add(directory)
            listing = self.list_files(directory)
            if not listing["files"] and not listing["directories"]:
                return False
            for item in listing["directories"]:
                child = PurePosixPath(item["path"])
                if child.parent != directory:
                    return False
                pending.append(child)
            for item in listing["files"]:
                file = PurePosixPath(item["path"])
                allowed_file = str(file) in videos or file.suffix.lower() in SIDECAR_EXTENSIONS
                if file.parent != directory or not allowed_file:
                    return False
                files.add(str(file))
        return videos <= files

    def import_candidates(self, row):
        return self.call("manualimport", {
            "downloadId": row["downloadId"], "filterExistingFiles": "false"
        })

    def sample_only(self, row, path, path_type):
        candidates = self.import_candidates(row)
        inventory = self.videos(path, path_type)

        # Manual Import can omit extras. Compare its results with the app's
        # recursive video inventory before treating the release as sample-only.
        return (
            bool(candidates)
            and {item["path"] for item in candidates} == inventory
            and all(
                [entry["reason"] for entry in item["rejections"]] == ["Sample"]
                for item in candidates
            )
            and (path_type == "file" or self.only_videos_and_metadata(path, inventory))
        )

    def can_search(self, row):
        config = self.call("config/downloadclient")
        if not (config["autoRedownloadFailed"] and config["autoRedownloadFailedFromInteractiveSearch"]):
            return False
        # A grab in history gives failed download handling the original release
        # and its movie or episodes. A manually added torrent may lack this.
        media_key = "seriesId" if self.name == "sonarr" else "movieId"
        if not row.get(media_key):
            return False
        history = self.history(row["downloadId"])
        if any(item["eventType"] in TERMINAL_EVENTS for item in history) or not any(
            item["eventType"] == "grabbed" and item.get(media_key) == row[media_key]
            for item in history
        ):
            return False
        indexers = [item for item in self.call("indexer") if item.get("enableAutomaticSearch")]
        if any(item.get("tags") == [] for item in indexers):
            return True
        resource = "series" if self.name == "sonarr" else "movie"
        tags = set(self.call(f"{resource}/{row[media_key]}")["tags"])
        return any(tags.intersection(item["tags"]) for item in indexers)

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
        f"Reply to this message with your decision. https://{host}.chestr.dev/activity/queue"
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
    return all(
        row.get("status") == "completed"
        and row.get("trackedDownloadState") in {"importPending", "importBlocked"}
        and row.get("trackedDownloadStatus") in {"warning", "error"}
        for row in rows
    )


def inspect(arr, job):
    rows = arr.queue(job["download_id"])
    if not rows:
        if time() - job["created"] < QUEUE_WAIT:
            update(job, "inspect", RECHECK)
        elif has_history(arr, job["download_id"], TERMINAL_EVENTS, job["created"] - QUEUE_WAIT):
            update(job, "done")
        else:
            review(job, "I could not find this download in the queue or confirm what happened to it.")
        return

    row = rows[0]
    title = clean_title(row.get("title") or "")
    if not blocked(rows):
        # The alert can arrive while the automatic import still runs.
        if time() - job["created"] < QUEUE_WAIT:
            update(job, "inspect", RECHECK, title=title)
        elif all(entry.get("trackedDownloadStatus") == "ok" for entry in rows):
            update(job, "done", title=title)
        else:
            review(job, "I could not confirm that the download is ready for either repair.", title)
        return

    path = valid_path(rows)
    if path is None or (job["path"] and job["path"] != str(path)):
        review(job, "I could not confirm a stable download path.", title)
        return

    reasons = {
        detail for entry in rows for status in entry.get("statusMessages", [])
        for detail in (status["messages"] or [status["title"]])
        if status["messages"] or detail not in SUMMARY_TITLES
    }
    path_issue = {reason.rstrip("/") for reason in reasons} == {f"No files found are eligible for import in {path}"}
    path_type = arr.path_type(path)
    videos = arr.videos(path, path_type) if path_issue else set()
    if path_issue and not videos:
        if time() - job["created"] < PATH_WAIT:
            update(job, "inspect", RECHECK, title=title, path=str(path))
        else:
            review(job, "The download path was still inaccessible after 30 minutes.", title)
        return

    # A sample decision must be specific to this download. Other warnings,
    # incomplete evidence, and downloads without a grab history go to review.
    if path_type and reasons == {"Sample"}:
        if arr.sample_only(row, path, path_type) and arr.can_search(row):
            latest = arr.queue(job["download_id"])
            if latest == rows:
                update(job, "verify-blocklist", RECHECK, title=title, action_at=time())
                arr.blocklist(row)
                return
        review(job, "I could not confirm that every video was a sample and that replacement search was available.", title)
    elif path_issue and any(
        item["path"] in videos and not item["rejections"] for item in arr.import_candidates(row)
    ):
        update(job, "verify-retry", RECHECK, title=title, action_at=time())
        arr.retry_import()
    else:
        review(job, "The import needs a decision outside the two automatic repairs. Check the queue for the import reason.", title)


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
        review(job, problem)
    else:
        update(job, job["state"], RECHECK)


def process_jobs(apps):
    while True:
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
