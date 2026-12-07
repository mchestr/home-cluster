"""Prepare push delivery and gather evidence for a queued Alertmanager report."""

import json
import os
import re
import stat
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import NamedTemporaryFile


HERMES_STATE_DIR = Path("/opt/data")
SCRIPT = "alertmanager/alertmanager-push.py"
POLL_SCRIPT = "alertmanager/alertmanager-triage.py"
BATCH_ID = re.compile(r"[a-f0-9]{32}")
MAX_BATCH_BYTES = 64 * 1024


def configure(model, data_dir=HERMES_STATE_DIR):
    from cron.jobs import list_jobs, pause_job

    (data_dir / "cron").mkdir(exist_ok=True)
    inbox = data_dir / "alertmanager-inbox"
    inbox.mkdir(exist_ok=True)
    handle = NamedTemporaryFile(mode="w", dir=inbox, encoding="utf-8", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            print(model, file=handle)
        temporary.replace(inbox / "model")
    finally:
        temporary.unlink(missing_ok=True)

    for job in list_jobs(include_disabled=True):
        if (
            job.get("name") == "Alertmanager triage"
            and job.get("script") == POLL_SCRIPT
            and job.get("schedule", {}).get("kind") == "cron"
            and job.get("enabled")
        ):
            pause_job(job["id"], "Replaced by Alertmanager webhook delivery")
            print("Paused the previous Alertmanager polling job")


def read_batch(inbox, batch_id):
    from alertmanager_evidence import normalize_notifications

    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as files:
        inbox_fd = os.open(inbox, directory_flags)
        files.callback(os.close, inbox_fd)
        batch_fd = os.open(batch_id, directory_flags, dir_fd=inbox_fd)
        files.callback(os.close, batch_fd)
        descriptor = os.open("alerts.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=batch_fd)
        with os.fdopen(descriptor, "rb") as evidence:
            if not stat.S_ISREG(os.fstat(evidence.fileno()).st_mode):
                raise ValueError("Expected a regular alert evidence file")
            body = evidence.read(MAX_BATCH_BYTES + 1)
    if len(body) > MAX_BATCH_BYTES:
        raise ValueError("Alert evidence is too large")
    alerts = json.loads(body)
    if not isinstance(alerts, list) or not 1 <= len(alerts) <= 6 or not all(isinstance(alert, dict) for alert in alerts):
        raise ValueError("Expected a batch of one to six pushed alerts")
    normalized = normalize_notifications({"alerts": [{**alert, "status": "firing"} for alert in alerts]})
    if normalized != alerts:
        raise ValueError("The alert evidence does not match the normalized schema")
    return normalized


def run(data_dir=HERMES_STATE_DIR, *, workdir=None):
    from alertmanager_investigation import collect_investigation
    from arr_alert_evidence import preferred_reviews, queue_alert_app

    inbox = data_dir.absolute() / "alertmanager-inbox"
    batch_dir = (workdir or Path.cwd()).absolute()
    if batch_dir.parent != inbox or not BATCH_ID.fullmatch(batch_dir.name):
        # An old polling job left in the store cannot start a model turn.
        print('{"wakeAgent": false}')
        return

    jobs = json.loads((data_dir / "cron" / "jobs.json").read_text(encoding="utf-8"))["jobs"]
    batch_jobs = [
        job for job in jobs
        if job.get("script") == SCRIPT and job.get("workdir") == str(batch_dir)
    ]
    if len(batch_jobs) != 1 or batch_jobs[0].get("enabled_toolsets") != []:
        print("Alertmanager triage requires one batch job with an empty tool allowlist", file=sys.stderr)
        print('{"wakeAgent": false}')
        return

    try:
        alerts = read_batch(inbox, batch_dir.name)
    except (OSError, ValueError, RecursionError):
        print("Alertmanager triage could not validate the batch evidence", file=sys.stderr)
        print('{"wakeAgent": false}')
        return
    reports = []
    for alert in alerts:
        if queue_alert_app(alert["labels"]):
            revisions = preferred_reviews(inbox, batch_dir.name, alert)
            observations = collect_investigation(alert, arr_revisions=revisions)
        else:
            observations = collect_investigation(alert)
        reports.append({**alert, "observations": observations})
    print(json.dumps(reports, separators=(",", ":")))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] == "--configure":
        configure(sys.argv[2])
    else:
        sys.exit("Usage: alertmanager-triage.py [--configure MODEL]")
