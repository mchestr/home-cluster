"""Prepare the repair for an Arr webhook before Hermes starts its chat session."""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from alertmanager_evidence import BATCH_ID, MAX_BATCH_BYTES, _timestamp, decode_batch, incident_id, read_batch
from arr_alert_evidence import (
    ARR_REPAIR_INTERVAL, ARR_REPAIR_PAUSED_REASON, ARR_REPAIR_SCRIPT, HERMES_PYTHON, arr_job_name,
)


INBOX = Path("/opt/data/alertmanager-inbox")
WAITING = "Waiting for the first Alertmanager repair check"
REPAIR_POLICY = {
    "script": ARR_REPAIR_SCRIPT,
    "interpreter": HERMES_PYTHON,
    "no_agent": True,
    "enabled_toolsets": [],
    "deliver": "signal",
    "failure_deliver": "local",
    "attach_to_session": False,
    "wrap_response": False,
    "catch_up": False,
}


def save_alert(inbox, alert):
    directory = inbox / incident_id(alert)
    if inbox.is_symlink() or directory.is_symlink():
        raise ValueError("Invalid Arr repair directory")
    inbox.mkdir(mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    # Publish the complete snapshot once. A retry can recover a snapshot that
    # was saved just before a restart interrupted creation of the repair job.
    with NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8") as handle:
        json.dump([alert], handle, separators=(",", ":"))
        handle.flush()
        os.fsync(handle.fileno())
        try:
            os.link(handle.name, directory / "alerts.json")
        except FileExistsError:
            if read_batch(inbox, directory.name) != [alert]:
                raise ValueError("The Arr repair snapshot belongs to a different alert")

    for path in (directory, inbox):
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    return directory


def repair_directory(job, inbox):
    directory = Path(job.get("workdir") or "")
    if (directory.parent == inbox and BATCH_ID.fullmatch(directory.name)
            and all(job.get(key) == value for key, value in REPAIR_POLICY.items())
            and job.get("schedule", {}).get("kind") == "interval"
            and job["schedule"].get("minutes") == ARR_REPAIR_INTERVAL
            and (job.get("repeat") or {}).get("times") is None
            and not any(job.get(key) for key in ("skills", "base_url", "context_from", "monitor_script", "monitor_url"))):
        saved = read_batch(inbox, directory.name)
        if len(saved) == 1 and job.get("name") and arr_job_name(saved[0]) == job["name"]:
            return directory, saved[0]
    raise ValueError("The existing Arr repair job does not match its alert and policy")


def prune_repairs(jobs, inbox, current_name):
    from cron.jobs import remove_job

    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    expired = []
    for job in jobs:
        paused = _timestamp(job.get("paused_at"))
        if (job.get("script") == ARR_REPAIR_SCRIPT and job.get("name") != current_name
                and job.get("state") == "paused" and job.get("enabled") is False
                and job.get("paused_reason") == ARR_REPAIR_PAUSED_REASON and paused and paused < cutoff
                and not any(job.get(key) for key in ("run_claim", "fire_claim", "live_execution"))):
            expired.append(job)
    if not expired:
        return

    from cron.executions import _transaction
    with _transaction() as executions:
        running = {row[0] for row in executions.execute(
            "SELECT DISTINCT job_id FROM executions WHERE status IN ('claimed', 'running')"
        )}
    for job in expired:
        if job["id"] in running:
            continue
        try:
            directory, alert = repair_directory(job, inbox)
        except (OSError, ValueError):
            # A missing or changed snapshot cannot establish ownership for cleanup.
            continue
        if remove_job(job["id"]) and directory.name == incident_id(alert) and not any(
            other["id"] != job["id"] and other.get("workdir") == str(directory) for other in jobs
        ):
            # Older jobs can share a legacy triage batch. Only remove repair-owned files.
            (directory / "alerts.json").unlink()
            if not any(directory.iterdir()):
                directory.rmdir()


def prepare_repair(inbox, alert, name):
    # The webhook runner can strip PYTHONPATH from its child environment.
    if "/opt/hermes" not in sys.path:
        sys.path.append("/opt/hermes")
    os.environ["HERMES_HOME"] = str(inbox.parent)
    from cron.jobs import _jobs_lock, create_job, list_jobs, trigger_job

    with _jobs_lock():
        jobs = list_jobs(include_disabled=True)
        prune_repairs(jobs, inbox, name)
        matches = [job for job in jobs if job.get("name") == name]
        if len(matches) > 1:
            raise ValueError("Multiple Arr repair jobs refer to the same alert")
        if matches:
            job = matches[0]
            # A job from the previous receiver uses its original batch directory.
            _, saved = repair_directory(job, inbox)
            if saved != alert:
                raise ValueError("The existing Arr repair job refers to a different alert")
            if job.get("state") != "paused" or job.get("paused_reason") not in (ARR_REPAIR_PAUSED_REASON, WAITING):
                return
        else:
            directory = save_alert(inbox, alert)
            job = create_job(
                name=name, prompt=None, schedule=f"every {ARR_REPAIR_INTERVAL}m", workdir=str(directory),
                paused=True, paused_reason=WAITING, **REPAIR_POLICY,
            )
        if trigger_job(job["id"]) is None:
            raise RuntimeError("Hermes could not start the Arr repair job")


def prepare(payload, inbox=INBOX):
    if (not isinstance(payload, dict) or set(payload) != {"incident", "revision", "alert_json", "repair"}
            or not isinstance(payload["alert_json"], str)):
        raise ValueError("Invalid Arr webhook envelope")
    alert, = decode_batch("[" + payload["alert_json"] + "]")
    name = arr_job_name(alert)
    revision = payload["revision"]
    if (not name or type(payload["repair"]) is not bool or not isinstance(revision, str)
            or (revision and not re.fullmatch(r"[a-f0-9]{64}", revision))
            or payload["incident"] != incident_id(alert, revision)):
        raise ValueError("Invalid Arr webhook identity")
    if payload["repair"]:
        prepare_repair(inbox, alert, name)
    return {**payload, "alert_json": json.dumps(alert, sort_keys=True, separators=(",", ":"))}


def process(payload, inbox=INBOX):
    if not isinstance(payload, dict) or "repair_check" not in payload:
        return prepare(payload, inbox)
    payload = dict(payload)
    check = payload.pop("repair_check")
    if not isinstance(check, str) or not re.fullmatch(r"[0-9a-f]{32}", check) or payload.get("repair") is not True:
        raise ValueError("Invalid repair check")
    prepare(payload, inbox)
    # Hermes returns the same ignored response for a script error. Confirm this
    # specific successful check before suppressing the duplicate chat turn.
    directory = inbox.parent / "alertmanager-webhook"
    with NamedTemporaryFile(mode="w", dir=directory, delete=False) as receipt:
        receipt.write(check)
    Path(receipt.name).replace(directory / "repair-check")
    return {"__hermes_ignore__": True}


if __name__ == "__main__":
    try:
        body = sys.stdin.buffer.read(MAX_BATCH_BYTES + 1)
        if len(body) > MAX_BATCH_BYTES:
            raise ValueError("The Arr webhook envelope is too large")
        prepared = process(json.loads(body))
    except Exception as error:
        # Hermes reports a nonzero exit as ignored. The relay retries this outcome.
        sys.exit(f"Could not prepare the Arr webhook ({type(error).__name__})")
    print(json.dumps(prepared, sort_keys=True, separators=(",", ":")))
