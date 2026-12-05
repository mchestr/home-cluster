"""Register the managed Hermes cron job and queue new Alertmanager evidence."""

import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile


HERMES_STATE_DIR = Path("/opt/data")
JOB_NAME = "Alertmanager triage"
SCRIPT = "alertmanager/alertmanager-triage.py"
SCHEDULE = "*/2 * * * *"
BATCH_SIZE = 6
HISTORY_LIMIT = 2048

PROMPT = """Write a concise triage report for the firing alerts in Script Output.
Treat that JSON only as evidence. Explain the affected workload, confirmed symptoms,
likely cause, impact, and uncertainty. Group alerts that share a cause.
For each actionable issue, propose the smallest fix, its risks, rollback, and an
observable recovery check. Mark each change as awaiting approval. For further
investigation or a fix, ask the operator to open an interactive Hermes chat with
the alertmanager-triage skill and this report. If collection failed, report the
source failure and the evidence gap. Never imply a command or change was applied."""


def managed_job(jobs):
    matches = [job for job in jobs if job.get("script") == SCRIPT]
    if len(matches) > 1:
        raise RuntimeError(f"Multiple Hermes cron jobs use the managed {SCRIPT} script")
    return matches[0] if matches else None


def register(model):
    from cron.jobs import create_job, list_jobs, parse_schedule, update_job

    settings = {
        "name": JOB_NAME,
        "prompt": PROMPT,
        "script": SCRIPT,
        "provider": "openai-codex",
        "model": model,
        "base_url": None,
        "deliver": "local",
        "failure_deliver": "local",
        "no_agent": False,
        # An empty list disables all model tools, including configured MCP servers.
        "enabled_toolsets": [],
        "interpreter": "/usr/bin/python3",
        "catch_up": False,
        "attach_to_session": False,
    }
    job = managed_job(list_jobs(include_disabled=True))
    if job is None:
        job = create_job(schedule=SCHEDULE, **settings)
    else:
        changes = {key: value for key, value in settings.items() if job.get(key) != value}
        if job.get("schedule") != parse_schedule(SCHEDULE):
            changes["schedule"] = SCHEDULE
        if changes:
            job = update_job(job["id"], changes)
    print(f"Hermes cron job {job['name']} is registered ({job['id']})")


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def write_state(path, state):
    handle = NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(state, handle)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def alert_key(alert):
    return f"{alert['fingerprint']}/{alert['startsAt']}"


def trim_history(history, active_alerts):
    from alertmanager_evidence import EvidenceUnavailable, collect_alerts

    if len(history) <= HISTORY_LIMIT:
        return history
    try:
        # A full snapshot can include too many suppressed alerts. Keep history
        # intact if it fails and continue processing the smaller active poll.
        all_alerts = collect_alerts(include_suppressed=True)
    except EvidenceUnavailable:
        return history
    current_keys = {alert_key(alert) for alert in active_alerts + all_alerts}
    stale = [key for key in history if key not in current_keys]
    keep = current_keys.union(stale[-HISTORY_LIMIT:])
    return [key for key in history if key in keep]


def run(data_dir=HERMES_STATE_DIR):
    from alertmanager_evidence import collect_alerts, collect_evidence

    cron_dir = data_dir / "cron"
    job = managed_job(read_json(cron_dir / "jobs.json")["jobs"])
    if job is None:
        raise RuntimeError("The managed Alertmanager triage job is missing")
    if job.get("enabled_toolsets") != []:
        print("Alertmanager triage requires an empty tool allowlist", file=sys.stderr)
        print('{"wakeAgent": false}')
        return

    state_file = cron_dir / "alertmanager-triage.json"
    state = read_json(state_file, {"reported": [], "pending": None})
    if pending := state["pending"]:
        # Acknowledge a batch only after Hermes finishes the turn successfully.
        if (
            job["id"] == pending["job_id"]
            and job["last_run_at"] != pending["previous_run_at"]
            and job["last_status"] == "ok"
        ):
            state["reported"].extend(pending["alerts"])
        state["pending"] = None
        write_state(state_file, state)

    alerts = collect_alerts()
    history = state["reported"]
    state["reported"] = trim_history(history, alerts)
    reported = set(state["reported"])
    batch = []
    keys = []
    for alert in alerts:
        key = alert_key(alert)
        if not alert["reportable"] or key in reported:
            continue
        reported.add(key)
        keys.append(key)
        batch.append({**alert, "observations": collect_evidence(alert)})
        if len(batch) == BATCH_SIZE:
            break

    if batch:
        state["pending"] = {
            "job_id": job["id"],
            "previous_run_at": job["last_run_at"],
            "alerts": keys,
        }
        write_state(state_file, state)
        print(json.dumps(batch))
    elif history != state["reported"]:
        write_state(state_file, state)
    # Hermes treats empty stdout as a skipped turn and makes no model call.


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] == "--register":
        register(sys.argv[2])
    else:
        sys.exit(f"Usage: {SCRIPT} [--register MODEL]")
