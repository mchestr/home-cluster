"""Forward firing Alertmanager occurrences to the native Hermes webhook."""

import hashlib
import hmac
import http.client
import json
import logging
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
from collections import OrderedDict
from contextlib import closing, contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from time import sleep, time

import alertmanager_followups as followups
from alertmanager_evidence import incident_id, normalize_notifications
from arr_alert_evidence import queue_alert_app, review_revisions


MAX_BODY_BYTES = 1024 * 1024
REQUEST_SECONDS = 15
SIGNAL_CONFIRMATION_SECONDS = 45
WEBHOOK_KEY = Path("/run/hermes-webhook/key")
# Restore admissions made before this pod started, including under older route prompts.
completed_receipts = set()
# Native admission can precede completion. Keep these only while retrying an interrupted group.
partial_deliveries = OrderedDict()
MAX_CONFIRMED_DELIVERIES = 16384


def restore_receipts(path):
    try:
        rows = json.loads(path.read_text())
        if not isinstance(rows, list) or len(rows) > MAX_CONFIRMED_DELIVERIES:
            raise ValueError("invalid receipt list")
        restored = set()
        for route, incident, digest in rows:
            if (route not in ("alertmanager", "arr-queue") or not re.fullmatch(r"[0-9a-f]{32}", incident)
                    or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                raise ValueError("invalid receipt")
            restored.add((route, incident, digest))
    except (OSError, TypeError, ValueError) as error:
        logging.warning("Starting without restored webhook receipts (%s)", type(error).__name__)
        return
    completed_receipts.update(restored)


def deliveries(payload):
    alerts = normalize_notifications(payload)
    singleton = len(payload["alerts"]) == 1 and payload.get("truncatedAlerts", 0) == 0
    for alert in alerts:
        repair = singleton and bool(queue_alert_app(alert["labels"]))
        route = "arr-queue" if repair else "alertmanager"
        revisions = review_revisions(alert) if repair else ()
        for revision in revisions or ("",):
            yield route, {
                "alert_json": json.dumps(alert, sort_keys=True, separators=(",", ":")),
                "incident": incident_id(alert, revision),
                "revision": revision,
                "repair": repair,
            }


@contextmanager
def _signed_post(route, delivery, secret, delivery_id, *, timeout=REQUEST_SECONDS):
    body = json.dumps(delivery, sort_keys=True, separators=(",", ":")).encode()
    timestamp = str(int(time()))
    headers = {
        "Content-Type": "application/json",
        "X-Request-ID": delivery_id,
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature-V2": hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest(),
    }
    with closing(http.client.HTTPConnection("127.0.0.1", 8644, timeout=timeout)) as connection:
        connection.request("POST", "/webhooks/" + route, body=body, headers=headers)
        with connection.getresponse() as response:
            yield response


def deliver(route, delivery, secret, *, repair_check=None, delivery_id=None):
    if repair_check is not None:
        delivery = {**delivery, "repair_check": repair_check}
    delivery_id = delivery_id or delivery["incident"]
    with _signed_post(route, delivery, secret, delivery_id) as response:
        if repair_check is not None and response.status == HTTPStatus.OK:
            receipt = json.loads(response.read(4096))
            if (receipt == {"status": "ignored", "reason": "script", "route": route}
                    and WEBHOOK_KEY.with_name("repair-check").read_text() == repair_check):
                return
            raise ValueError("Hermes did not confirm the repair job check")
        if repair_check is not None:
            raise ValueError("Unexpected repair check response")
        expected = {HTTPStatus.ACCEPTED: "accepted", HTTPStatus.OK: "duplicate"}.get(response.status)
        if expected is None:
            raise ValueError(f"Hermes returned HTTP {response.status}")
        receipt = json.loads(response.read(4096))
    if (not isinstance(receipt, dict) or receipt.get("status") != expected
            or receipt.get("delivery_id") != delivery_id):
        raise ValueError("Hermes did not acknowledge this occurrence")


def forward(payload):
    secret = None
    group = []
    repair_checked = False  # Only singleton queue alerts use this route, even with multiple revisions.
    for route, delivery in deliveries(payload):
        key = (route, delivery["incident"], hashlib.sha256(delivery["alert_json"].encode()).hexdigest())
        group.append(key)
        if key in partial_deliveries:
            partial_deliveries.move_to_end(key)
            continue
        confirmed = key in completed_receipts
        current = followups.schedule(
            followups.DATABASE, delivery["incident"], delivery["alert_json"], time(),
            track=route == "alertmanager" and not confirmed,
        )
        if route == "alertmanager" and not current:
            continue
        if confirmed and (route != "arr-queue" or repair_checked):
            continue
        if secret is None:
            secret = WEBHOOK_KEY.read_bytes().strip()
        if confirmed:
            deliver(route, delivery, secret, repair_check=secrets.token_hex(16))
        else:
            deliver(route, delivery, secret)
        repair_checked = route == "arr-queue"
        if not confirmed:
            partial_deliveries[key] = None
            if len(partial_deliveries) > MAX_CONFIRMED_DELIVERIES:
                partial_deliveries.popitem(last=False)
    for key in group:
        partial_deliveries.pop(key, None)


def dispatch_followup():
    pending = followups.due_followup(followups.DATABASE, time())
    if pending is None:
        return
    incident, alert_json, attempt = pending
    delivery_id = followups.delivery_id(incident, attempt)
    receipt = ("alertmanager", delivery_id, hashlib.sha256(alert_json.encode()).hexdigest())
    if receipt in completed_receipts:
        followups.advance(followups.DATABASE, incident, attempt, time(), accepted=True)
        return
    delivery = {"incident": incident, "alert_json": alert_json, "revision": "", "repair": False}
    try:
        deliver("alertmanager", delivery, WEBHOOK_KEY.read_bytes().strip(), delivery_id=delivery_id)
    except (OSError, ValueError, http.client.HTTPException):
        followups.advance(followups.DATABASE, incident, attempt, time(), accepted=False)
        raise
    followups.advance(followups.DATABASE, incident, attempt, time(), accepted=True)


def dispatch_signal():
    pending = followups.due_signal(followups.DATABASE, time())
    if pending is None:
        return
    incident, alert_json, brief, uncertain = pending
    collector = Path(__file__).with_name("alert_evidence_mcp.py")
    try:
        result = subprocess.run(
            [sys.executable, str(collector), "--alert-state"], input=alert_json, text=True, capture_output=True,
            timeout=7, check=True,
        )
        state = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        followups.defer_signal(followups.DATABASE, incident, time())
        raise
    if isinstance(state, dict) and "newerOccurrence" in state:
        followups.observe_newer(followups.DATABASE, json.loads(alert_json), state["newerOccurrence"].get("startsAt"))
        followups.complete_signal(followups.DATABASE, incident, "superseded")
        return
    if not isinstance(state, dict) or state.get("status") not in ("active", "not listed"):
        followups.defer_signal(followups.DATABASE, incident, time())
        return
    secret = WEBHOOK_KEY.read_bytes().strip()
    if not followups.begin_signal(followups.DATABASE, incident, time):
        return
    if uncertain:
        brief += "\nSignal delivery retry. You may have received this brief."
    # The native direct route consumes each request ID before it attempts delivery.
    # Use a fresh one on retry and wait for an explicit Signal delivery receipt.
    delivery_id = secrets.token_hex(16)
    route = "alertmanager-signal"
    try:
        with _signed_post(route, {"brief": brief}, secret, delivery_id, timeout=SIGNAL_CONFIRMATION_SECONDS) as response:
            if response.status != HTTPStatus.OK:
                if response.status in (404, 429, 503):
                    followups.signal_rejected(followups.DATABASE, incident, uncertain)
                raise ValueError(f"Hermes Signal route returned HTTP {response.status}")
            receipt = json.loads(response.read(4096))
    except ConnectionRefusedError:
        followups.signal_rejected(followups.DATABASE, incident, uncertain)
        raise
    if receipt != {"status": "delivered", "route": route, "target": "signal", "delivery_id": delivery_id}:
        raise ValueError("Hermes did not confirm Signal delivery")
    followups.complete_signal(followups.DATABASE, incident, "delivered")


def run_dispatch(dispatch):
    while True:
        try:
            dispatch()
        except (OSError, ValueError, sqlite3.Error, http.client.HTTPException, subprocess.SubprocessError) as error:
            logging.warning("Hermes alert dispatch failed (%s)", type(error).__name__)
        sleep(5)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        # Request lines and alert text can contain private data.
        pass

    def respond(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def do_GET(self):
        self.respond(HTTPStatus.OK if self.path == "/health" else HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if self.path != "/alerts":
            return self.respond(HTTPStatus.NOT_FOUND)
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) != 1:
            return self.respond(HTTPStatus.BAD_REQUEST)
        length = lengths[0]
        if not length.isascii() or not length.isdecimal() or len(length) > 10:
            return self.respond(HTTPStatus.BAD_REQUEST)
        length = int(length)
        if length > MAX_BODY_BYTES:
            return self.respond(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if self.headers.get_content_type() != "application/json":
            return self.respond(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                return self.respond(HTTPStatus.BAD_REQUEST)
            payload = json.loads(raw)
            if not isinstance(payload, dict) or not isinstance(payload.get("alerts"), list):
                return self.respond(HTTPStatus.BAD_REQUEST)
        except (ValueError, RecursionError):
            return self.respond(HTTPStatus.BAD_REQUEST)
        except TimeoutError:
            return self.respond(HTTPStatus.SERVICE_UNAVAILABLE)
        try:
            forward(payload)
        except (OSError, ValueError, sqlite3.Error, http.client.HTTPException, RecursionError) as error:
            logging.warning("Hermes webhook could not accept an alert (%s)", type(error).__name__)
            return self.respond(HTTPStatus.SERVICE_UNAVAILABLE)
        self.respond(HTTPStatus.ACCEPTED)


def request_deadline(_number, _frame):
    raise TimeoutError("Alertmanager request timed out")


class Receiver(HTTPServer):
    def finish_request(self, request, address):
        request.settimeout(REQUEST_SECONDS)
        signal.setitimer(signal.ITIMER_REAL, REQUEST_SECONDS)
        try:
            super().finish_request(request, address)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)

    def handle_error(self, _request, _address):
        logging.warning("Alertmanager receiver could not finish the connection")


if __name__ == "__main__":
    restore_receipts(Path("/receipt-snapshot/receipts.json"))
    signal.signal(signal.SIGALRM, request_deadline)
    for dispatch in (dispatch_followup, dispatch_signal):
        Thread(target=run_dispatch, args=(dispatch,), daemon=True).start()
    with Receiver(("0.0.0.0", 9088), Handler) as server:
        server.serve_forever()
