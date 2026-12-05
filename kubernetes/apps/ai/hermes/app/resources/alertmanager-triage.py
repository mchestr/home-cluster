"""Prepare push delivery and gather evidence for a queued Alertmanager report."""

import json
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile


HERMES_STATE_DIR = Path("/opt/data")
SCRIPT = "alertmanager/alertmanager-push.py"
POLL_SCRIPT = "alertmanager/alertmanager-triage.py"
BATCH_ID = re.compile(r"[a-f0-9]{32}")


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


def run(data_dir=HERMES_STATE_DIR, *, workdir=None):
    from alertmanager_evidence import collect_evidence

    batch_dir = (workdir or Path.cwd()).resolve()
    if batch_dir.parent != (data_dir / "alertmanager-inbox").resolve() or not BATCH_ID.fullmatch(batch_dir.name):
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

    alerts = json.loads((batch_dir / "alerts.json").read_text(encoding="utf-8"))
    if not isinstance(alerts, list) or not 1 <= len(alerts) <= 6:
        raise ValueError("Expected a batch of one to six pushed alerts")
    print(json.dumps([{**alert, "observations": collect_evidence(alert)} for alert in alerts]))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] == "--configure":
        configure(sys.argv[2])
    else:
        sys.exit("Usage: alertmanager-triage.py [--configure MODEL]")
