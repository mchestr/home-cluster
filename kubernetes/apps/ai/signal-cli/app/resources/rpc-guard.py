"""Relay Hermes text-message RPCs to signal-cli without exposing account administration."""

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json


RPC_PATH = "/api/v1/rpc"
MAX_REQUEST = 128 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
ACCOUNT = {"account": str}
DESTINATION = {"recipient": list, "groupId": str}
# The parameter names match the pinned Hermes Signal adapter. signal-cli also
# accepts files in attachment, quote, and link-preview fields, which are excluded.
METHODS = {
    "send": ACCOUNT | DESTINATION | {"message": str, "textStyle": str, "textStyles": list},
    "sendTyping": ACCOUNT | DESTINATION | {"stop": bool},
    "sendReaction": ACCOUNT | DESTINATION | {
        "emoji": str, "targetAuthor": str, "targetTimestamp": int, "remove": bool,
    },
    "listContacts": ACCOUNT | {"allRecipients": bool},
    "getContact": ACCOUNT | {"contactAddress": str},
}
REQUIRED_PARAMS = {
    "send": {"message"},
    "sendTyping": set(),
    "sendReaction": {"emoji", "targetAuthor", "targetTimestamp"},
    "listContacts": set(),
    "getContact": {"contactAddress"},
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("invalid JSON constant")


def validated_request(raw):
    request = json.loads(
        raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant,
    )
    if not isinstance(request, dict) or request.keys() != {"jsonrpc", "id", "method", "params"}:
        raise ValueError("a single JSON-RPC request is required")
    version, request_id, method, params = (request[key] for key in ("jsonrpc", "id", "method", "params"))
    if version != "2.0" or not isinstance(request_id, str) or not isinstance(method, str):
        raise ValueError("invalid JSON-RPC envelope")
    if method not in METHODS:
        raise PermissionError("RPC method is unavailable")

    fields = METHODS[method]
    if not isinstance(params, dict) or not ({"account"} | REQUIRED_PARAMS[method]) <= params.keys():
        raise ValueError("required parameters are missing")
    if params.keys() - fields.keys():
        raise PermissionError("RPC parameter is unavailable")
    if "recipient" in fields and len(params.keys() & DESTINATION.keys()) != 1:
        raise ValueError("exactly one destination is required")
    for key, value in params.items():
        expected = fields[key]
        if type(value) is not expected or (expected is list and any(not isinstance(item, str) for item in value)):
            raise ValueError("invalid RPC parameter value")
    if "recipient" in params and len(params["recipient"]) != 1:
        raise ValueError("exactly one recipient is required")
    return json.dumps(request, ensure_ascii=True).encode("ascii")


class RpcGuard(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *_args):
        # RPC payloads and phone numbers stay out of HTTP logs.
        pass

    def send_json(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status, code, message):
        payload = {"jsonrpc": "2.0", "id": None, "error": {"code": code, "message": message}}
        self.send_json(status, json.dumps(payload).encode())

    def do_POST(self):
        if self.path != RPC_PATH:
            self.error(404, -32601, "RPC endpoint is unavailable")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1
                or not lengths[0].isascii() or not lengths[0].isdecimal() or len(lengths[0]) > 6):
            self.error(400, -32600, "One Content-Length is required")
            return
        length = int(lengths[0])
        if not 0 < length <= MAX_REQUEST:
            self.error(413, -32600, "RPC request length is out of range")
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("incomplete body")
            request = validated_request(raw)
        except PermissionError:
            self.error(403, -32601, "RPC method or parameter is unavailable")
            return
        except (ValueError, RecursionError, TimeoutError):
            self.error(400, -32600, "Invalid RPC request")
            return

        connection = http.client.HTTPConnection("127.0.0.1", 18080, timeout=30)
        try:
            connection.request("POST", RPC_PATH, body=request, headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            status, body = response.status, response.read(MAX_RESPONSE + 1)
        except (OSError, http.client.HTTPException):
            self.error(502, -32000, "Signal daemon is unavailable")
            return
        finally:
            connection.close()
        if len(body) > MAX_RESPONSE:
            self.error(502, -32000, "Signal daemon response too large")
            return
        self.send_json(status, body)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18081), RpcGuard).serve_forever()
