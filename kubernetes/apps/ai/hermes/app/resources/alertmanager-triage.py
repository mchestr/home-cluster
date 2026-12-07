"""Prepare push delivery and gather evidence for a queued Alertmanager report."""

import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from alertmanager_evidence import ARR_TRIAGE_SKILL, BATCH_ID, TRIAGE_TOOLSETS, TRIAGE_SKILL, read_batch


HERMES_STATE_DIR = Path("/opt/data")
SCRIPT = "alertmanager/alertmanager-push.py"
POLL_SCRIPT = "alertmanager/alertmanager-triage.py"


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


def skill_writes_require_approval(data_dir):
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    try:
        config = YAML(typ="safe").load((data_dir / "config.yaml").read_text(encoding="utf-8"))
        return config["skills"]["write_approval"] is True
    except (OSError, KeyError, TypeError, ValueError, YAMLError):
        return False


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
    if len(batch_jobs) != 1:
        print("Alertmanager triage requires one batch job", file=sys.stderr)
        print('{"wakeAgent": false}')
        return
    job = batch_jobs[0]
    policy = (job.get("enabled_toolsets"), job.get("skills") or [])
    if policy not in (([], []), ([], [ARR_TRIAGE_SKILL]), (list(TRIAGE_TOOLSETS), [TRIAGE_SKILL])):
        print("Alertmanager triage requires the approved read-only tool allowlist", file=sys.stderr)
        print('{"wakeAgent": false}')
        return

    if policy[0] and not skill_writes_require_approval(data_dir):
        print("Alertmanager triage requires approval for skill changes", file=sys.stderr)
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
