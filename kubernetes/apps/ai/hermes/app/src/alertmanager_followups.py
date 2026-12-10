"""Store a bounded series of follow-up investigations per alert occurrence."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from alertmanager_evidence import _instant


DATABASE = Path("/opt/data/alertmanager-followups/followups.db")
INTERVAL = 300
MAX_FOLLOWUPS = 3
# The normal counter advances once after its final follow-up.
LEGACY_REFRESH = MAX_FOLLOWUPS + 2
MAX_AGE = 1800
RETRY_INTERVAL = 15
SIGNAL_RETRY_INTERVAL = 30


@contextmanager
def _store(path):
    with closing(sqlite3.connect(path, timeout=1)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS followups (
                incident TEXT PRIMARY KEY,
                alert_json TEXT,
                due REAL NOT NULL,
                expires REAL NOT NULL,
                attempt INTEGER NOT NULL DEFAULT 1,
                outcome TEXT
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS followups_due
            ON followups(due) WHERE alert_json IS NOT NULL
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS followups_expires
            ON followups(expires) WHERE alert_json IS NOT NULL
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS signal_briefs (
                incident TEXT PRIMARY KEY,
                alert_json TEXT NOT NULL,
                brief TEXT NOT NULL,
                due REAL NOT NULL,
                expires REAL NOT NULL,
                uncertain INTEGER NOT NULL DEFAULT 0
            )
        """)
        first_occurrence_table = connection.execute("""
            SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'latest_occurrences'
        """).fetchone() is None
        connection.execute("""
            CREATE TABLE IF NOT EXISTS latest_occurrences (
                fingerprint TEXT PRIMARY KEY,
                starts_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS legacy_replays (
                incident TEXT PRIMARY KEY,
                alert_json TEXT
            )
        """)
        if first_occurrence_table:
            latest = {}
            for snapshot, in _snapshots(connection):
                alert = json.loads(snapshot)
                previous = latest.get(alert["fingerprint"])
                if previous is None or _instant(previous["startsAt"]) < _instant(alert["startsAt"]):
                    latest[alert["fingerprint"]] = alert
            for alert in latest.values():
                _observe(connection, alert)
        yield connection


def _latest_start(store, fingerprint):
    latest = store.execute("SELECT starts_at FROM latest_occurrences WHERE fingerprint = ?",
                           (fingerprint,)).fetchone()
    return _instant(latest[0]) if latest else None


def _is_superseded(store, alert):
    latest = _latest_start(store, alert["fingerprint"])
    return latest is not None and _instant(alert["startsAt"]) < latest


def _snapshots(store):
    return store.execute("""
        SELECT alert_json FROM followups WHERE alert_json IS NOT NULL
        UNION SELECT alert_json FROM signal_briefs
        UNION SELECT alert_json FROM legacy_replays WHERE alert_json IS NOT NULL
    """)


def _observe(store, alert):
    fingerprint = alert["fingerprint"]
    started = _instant(alert["startsAt"])
    latest = _latest_start(store, fingerprint)
    if latest is not None and started <= latest:
        return started == latest
    store.execute("""
        INSERT INTO latest_occurrences(fingerprint, starts_at) VALUES (?, ?)
        ON CONFLICT(fingerprint) DO UPDATE SET starts_at = excluded.starts_at
    """, (fingerprint, alert["startsAt"]))
    older = store.execute("""
        SELECT incident, alert_json FROM followups
        WHERE alert_json IS NOT NULL AND json_extract(alert_json, '$.fingerprint') = ?
        UNION SELECT incident, alert_json FROM signal_briefs WHERE json_extract(alert_json, '$.fingerprint') = ?
        UNION SELECT incident, alert_json FROM legacy_replays
        WHERE alert_json IS NOT NULL AND json_extract(alert_json, '$.fingerprint') = ?
    """, (fingerprint, fingerprint, fingerprint))
    retired = {(incident,) for incident, snapshot in older if _instant(json.loads(snapshot)["startsAt"]) < started}
    store.executemany("UPDATE followups SET outcome = 'superseded', alert_json = NULL WHERE incident = ?", retired)
    store.executemany("DELETE FROM signal_briefs WHERE incident = ?", retired)
    store.executemany("UPDATE legacy_replays SET alert_json = NULL WHERE incident = ?", retired)
    return True


def observe_newer(path, alert, starts_at):
    started = _instant(starts_at)
    if started is not None and started > _instant(alert["startsAt"]):
        with _store(path) as store:
            _observe(store, {"fingerprint": alert["fingerprint"], "startsAt": starts_at})


def schedule(path, incident, alert_json, now, *, track=True):
    alert = json.loads(alert_json)
    with _store(path) as store:
        if not _observe(store, alert):
            return False
        if track:
            store.execute("INSERT OR IGNORE INTO followups(incident, alert_json, due, expires) VALUES (?, ?, ?, ?)",
                          (incident, alert_json, now + INTERVAL, now + MAX_AGE))
    return True


def refresh_legacy(path, incident, alert_json):
    with _store(path) as store:
        if _is_superseded(store, json.loads(alert_json)):
            return False
        changed = store.execute("""
            INSERT OR IGNORE INTO legacy_replays(incident, alert_json)
            SELECT incident, ? FROM followups WHERE incident = ? AND outcome IS NULL
        """, (alert_json, incident)).rowcount
    return changed == 1


def due_followup(path, now):
    with _store(path) as store:
        store.execute("UPDATE followups SET alert_json = NULL WHERE expires <= ? AND alert_json IS NOT NULL", (now,))
        for incident, snapshot in store.execute("""
            SELECT legacy_replays.incident, legacy_replays.alert_json
            FROM legacy_replays JOIN followups USING (incident)
            WHERE legacy_replays.alert_json IS NOT NULL AND followups.alert_json IS NULL AND followups.outcome IS NULL
        """).fetchall():
            store.execute("UPDATE followups SET alert_json = ?, due = ?, expires = ?, attempt = ? WHERE incident = ?",
                          (snapshot, now, now + MAX_AGE, LEGACY_REFRESH, incident))
            store.execute("UPDATE legacy_replays SET alert_json = NULL WHERE incident = ?", (incident,))
        return store.execute("""
            SELECT incident, alert_json, attempt FROM followups
            WHERE alert_json IS NOT NULL AND due <= ?
            ORDER BY due, incident LIMIT 1
        """, (now,)).fetchone()


def delivery_id(incident, attempt):
    return hashlib.sha256(f"alertmanager-followup:{incident}:{attempt}".encode()).hexdigest()[:32]


def advance(path, incident, attempt, now, *, accepted):
    with _store(path) as store:
        if accepted:
            store.execute("""
                UPDATE followups SET attempt = attempt + 1, due = ?,
                    alert_json = CASE WHEN attempt >= ? THEN NULL ELSE alert_json END
                WHERE incident = ? AND attempt = ? AND (outcome IS NULL OR outcome = 'pending')
            """, (now + INTERVAL, MAX_FOLLOWUPS, incident, attempt))
        else:
            store.execute("""
                UPDATE followups SET due = ?
                WHERE incident = ? AND attempt = ? AND (outcome IS NULL OR outcome = 'pending')
            """, (now + RETRY_INTERVAL, incident, attempt))


def finish(path, incident, outcome):
    if outcome not in ("recovered", "superseded"):
        raise ValueError("Unknown alert outcome")
    with _store(path) as store:
        changed = store.execute("""
            UPDATE followups SET outcome = ?, alert_json = NULL
            WHERE incident = ? AND (outcome IS NULL OR outcome = 'pending')
        """, (outcome, incident)).rowcount
        if changed:
            store.execute("DELETE FROM signal_briefs WHERE incident = ?", (incident,))
            store.execute("UPDATE legacy_replays SET alert_json = NULL WHERE incident = ?", (incident,))
    return changed == 1


def queue_signal(path, incident, alert_json, brief, now):
    with _store(path) as store:
        if _is_superseded(store, json.loads(alert_json)):
            return False
        changed = store.execute("""
            UPDATE followups SET outcome = 'pending'
            WHERE incident = ? AND outcome IS NULL
        """, (incident,)).rowcount
        if changed:
            store.execute("INSERT INTO signal_briefs(incident, alert_json, brief, due, expires) VALUES (?, ?, ?, ?, ?)",
                          (incident, alert_json, brief, now, now + MAX_AGE))
            store.execute("UPDATE legacy_replays SET alert_json = NULL WHERE incident = ?", (incident,))
    return changed == 1


def due_signal(path, now):
    with _store(path) as store:
        store.execute("""
            UPDATE followups SET outcome = 'expired', alert_json = NULL
            WHERE incident IN (SELECT incident FROM signal_briefs WHERE expires <= ?)
        """, (now,))
        store.execute("DELETE FROM signal_briefs WHERE expires <= ?", (now,))
        return store.execute("""
            SELECT incident, alert_json, brief, uncertain FROM signal_briefs
            WHERE due <= ? ORDER BY due, incident LIMIT 1
        """, (now,)).fetchone()


def begin_signal(path, incident, clock):
    # Preserve ambiguous attempts across restarts. A retry carries a visible note.
    with _store(path) as store:
        now = clock()
        changed = store.execute("""
            UPDATE signal_briefs SET due = ?, uncertain = 1 WHERE incident = ? AND expires > ?
        """, (now + SIGNAL_RETRY_INTERVAL, incident, now)).rowcount
    return changed == 1


def defer_signal(path, incident, now):
    with _store(path) as store:
        store.execute("UPDATE signal_briefs SET due = ? WHERE incident = ?",
                      (now + SIGNAL_RETRY_INTERVAL, incident))


def signal_rejected(path, incident, uncertain):
    with _store(path) as store:
        store.execute("UPDATE signal_briefs SET uncertain = ? WHERE incident = ?", (uncertain, incident))


def complete_signal(path, incident, outcome):
    with _store(path) as store:
        store.execute("UPDATE followups SET outcome = ?, alert_json = NULL WHERE incident = ? AND outcome = 'pending'",
                      (outcome, incident))
        store.execute("DELETE FROM signal_briefs WHERE incident = ?", (incident,))
