"""Store a bounded series of follow-up investigations per alert occurrence."""

import hashlib
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


DATABASE = Path("/opt/data/alertmanager-followups/followups.db")
INTERVAL = 300
MAX_FOLLOWUPS = 3
MAX_AGE = 1800
RETRY_INTERVAL = 15


@contextmanager
def _store(path):
    with closing(sqlite3.connect(path, timeout=1)) as connection, connection:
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
        yield connection


def schedule(path, incident, alert_json, now):
    with _store(path) as store:
        store.execute("INSERT OR IGNORE INTO followups(incident, alert_json, due, expires) VALUES (?, ?, ?, ?)",
                      (incident, alert_json, now + INTERVAL, now + MAX_AGE))


def due_followup(path, now):
    with _store(path) as store:
        store.execute("UPDATE followups SET alert_json = NULL WHERE expires <= ? AND alert_json IS NOT NULL", (now,))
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
                WHERE incident = ? AND attempt = ? AND outcome IS NULL
            """, (now + INTERVAL, MAX_FOLLOWUPS, incident, attempt))
        else:
            store.execute("UPDATE followups SET due = ? WHERE incident = ? AND attempt = ? AND outcome IS NULL",
                          (now + RETRY_INTERVAL, incident, attempt))


def finish(path, incident, outcome):
    if outcome not in ("recovered", "actionable"):
        raise ValueError("Unknown alert outcome")
    with _store(path) as store:
        changed = store.execute("""
            UPDATE followups SET outcome = ?, alert_json = NULL
            WHERE incident = ? AND outcome IS NULL
        """, (outcome, incident)).rowcount
    return changed == 1
