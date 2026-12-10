"""Collect read-only cluster evidence for an Alertmanager webhook session."""

import asyncio
import json
import re
import sys
from pathlib import Path
from time import monotonic, sleep

from alertmanager_evidence import MAX_BATCH_BYTES, decode_batch
from alertmanager_investigation import _alert_state, collect_investigation
from arr_alert_evidence import queue_alert_app


def collect(alert, revision):
    alert, = decode_batch(json.dumps([alert]))
    if revision:
        if not re.fullmatch(r"[a-f0-9]{64}", revision) or not queue_alert_app(alert["labels"]):
            raise ValueError("Expected a review revision from an Arr queue alert")
        return collect_investigation(alert, arr_revisions={revision})
    if queue_alert_app(alert["labels"]):
        return collect_investigation(alert, arr_revisions=())
    return collect_investigation(alert)


def recheck(alert):
    alert, = decode_batch(json.dumps([alert]))
    deadline = monotonic() + 120
    while (remaining := deadline - monotonic()) > 0:
        sleep(min(15, remaining))
        state = _alert_state(alert)
        if state["status"] == "not listed" and "newerOccurrence" not in state:
            break
    return collect_investigation(alert)


async def _run_collector(command, args, timeout):
    payload = json.dumps(args).encode()
    if len(payload) > MAX_BATCH_BYTES:
        raise ValueError("Alert exceeds the collector size limit")
    # Each collector installs SIGALRM in its main thread for bounded network reads.
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), command,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(payload), timeout=timeout)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise ValueError("The collector could not validate the alert or read its evidence")
    return json.loads(output)


async def get_alert_evidence(alert: dict, revision: str = "") -> dict:
    """Check one normalized firing alert against its incident logs and current cluster state."""
    return await _run_collector("--collect", [alert, revision], 60)


async def recheck_alert(alert: dict) -> dict:
    """Wait up to two minutes for this Alertmanager occurrence to clear, then refresh workload evidence."""
    return await _run_collector("--recheck", alert, 190)


if __name__ == "__main__":
    if sys.argv[1:] == ["--collect"]:
        print(json.dumps(collect(*json.load(sys.stdin))))
    elif sys.argv[1:] == ["--recheck"]:
        print(json.dumps(recheck(json.load(sys.stdin))))
    else:
        from mcp.server.mcpserver import MCPServer
        from mcp.types import ToolAnnotations

        server = MCPServer("Alertmanager evidence")
        server.tool(annotations=ToolAnnotations(readOnlyHint=True))(get_alert_evidence)
        server.tool(annotations=ToolAnnotations(readOnlyHint=True))(recheck_alert)
        server.run()
