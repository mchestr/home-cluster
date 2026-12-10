"""Forward firing Alertmanager occurrences to the native Hermes webhook."""

import hashlib
import hmac
import http.client
import json
import logging
import signal
from collections import OrderedDict
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import time

from alertmanager_evidence import incident_id, normalize_notifications
from arr_alert_evidence import queue_alert_app, review_revisions


MAX_BODY_BYTES = 1024 * 1024
REQUEST_SECONDS = 15
WEBHOOK_KEY = Path("/run/hermes-webhook/key")
# Restore admissions made before this pod started, including under older route prompts.
confirmed_deliveries = OrderedDict()
MAX_CONFIRMED_DELIVERIES = 16384


def restore_receipts(path):
    for route, incident, digest in reversed(json.loads(path.read_text())):
        confirmed_deliveries[(route, incident, digest)] = None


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


def deliver(route, delivery, secret):
    body = json.dumps(delivery, sort_keys=True, separators=(",", ":")).encode()
    timestamp = str(int(time()))
    headers = {
        "Content-Type": "application/json",
        "X-Request-ID": delivery["incident"],
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature-V2": hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest(),
    }
    with closing(http.client.HTTPConnection("127.0.0.1", 8644, timeout=REQUEST_SECONDS)) as connection:
        connection.request("POST", "/webhooks/" + route, body=body, headers=headers)
        with connection.getresponse() as response:
            expected = {HTTPStatus.ACCEPTED: "accepted", HTTPStatus.OK: "duplicate"}.get(response.status)
            if expected is None:
                raise ValueError(f"Hermes returned HTTP {response.status}")
            receipt = json.loads(response.read(4096))
    if (not isinstance(receipt, dict) or receipt.get("status") != expected
            or receipt.get("delivery_id") != delivery["incident"]):
        raise ValueError("Hermes did not acknowledge this occurrence")


def forward(payload):
    secret = None
    for route, delivery in deliveries(payload):
        # The native receipt also checks the original body. Keep different bodies distinct here.
        key = (route, delivery["incident"], hashlib.sha256(delivery["alert_json"].encode()).hexdigest())
        if key in confirmed_deliveries:
            confirmed_deliveries.move_to_end(key)
            continue
        if secret is None:
            secret = WEBHOOK_KEY.read_bytes().strip()
        deliver(route, delivery, secret)
        confirmed_deliveries[key] = None
        if len(confirmed_deliveries) > MAX_CONFIRMED_DELIVERIES:
            confirmed_deliveries.popitem(last=False)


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
        except (OSError, ValueError, http.client.HTTPException, RecursionError) as error:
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
    restore_receipts(WEBHOOK_KEY.with_name("receipts.json"))
    signal.signal(signal.SIGALRM, request_deadline)
    with Receiver(("0.0.0.0", 9088), Handler) as server:
        server.serve_forever()
