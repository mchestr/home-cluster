"""Export recent admitted alert identities without exposing the Hermes database to the receiver."""

import base64
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path


def receipts(database):
    if not database.exists():
        return
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='session_admissions'").fetchone():
            return
        rows = connection.execute("""
            SELECT request_id, principal_id, json_extract(payload_json, '$.text')
            FROM session_admissions
            WHERE principal_id LIKE 'messaging:%"webhook:arr-queue"]'
               OR principal_id LIKE 'messaging:%"webhook:alertmanager"]'
            ORDER BY seq DESC LIMIT 16384
        """)
        for incident, principal, prompt in rows:
            if not re.fullmatch(r"[0-9a-f]{32}", incident) or not isinstance(prompt, str):
                continue
            for route in ("arr-queue", "alertmanager"):
                identity = json.dumps(["default", route, incident], separators=(",", ":")).encode()
                chat = "webhook:v2:" + base64.urlsafe_b64encode(identity).decode().rstrip("=")
                expected = [None, "webhook", chat, None, "webhook:" + route]
                if principal != "messaging:" + json.dumps(expected, separators=(",", ":")):
                    continue
                alert_lines = [line for line in prompt.splitlines()
                               if line.startswith('{"fingerprint":') and '"startsAt":' in line]
                if len(alert_lines) == 1:
                    yield [route, incident, hashlib.sha256(alert_lines[0].encode()).hexdigest()]


if __name__ == "__main__":
    directory = Path("/opt/data/alertmanager-webhook")
    temporary = directory / "receipts.tmp"
    temporary.write_text(json.dumps(list(receipts(Path("/opt/data/state.db")))))
    temporary.replace(directory / "receipts.json")
