"""Serves the protocol on this PC only, to callers that hold the token."""

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re

from connect import proof
from protocol import handle

MAX_BODY = 1_000_000


def make_server(controller, token, port=0):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, *args):
            pass

        def _reply(self, status, body=b"", keep=False):
            self.send_response(status)
            if body:
                self.send_header("Content-Type", "text/plain" if keep else "application/json")
            self.send_header("Content-Length", str(len(body)))
            if not keep:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = not keep

        def do_GET(self):
            # The connector asks this before it sends anything, and goes on over the same connection.
            nonce = self.headers.get("X-Desktop-Nonce", "")
            if self.path != "/hello" or self.headers.get("Origin") or not re.fullmatch(r"[0-9a-f]{64}", nonce):
                return self._reply(405)
            self._reply(200, proof(token, nonce).encode(), keep=True)

        def do_POST(self):
            given = self.headers.get("Authorization", "").encode("utf-8", "replace")
            # Browsers always send Origin on a cross-site POST, and no browser page belongs here.
            if self.headers.get("Origin") or not hmac.compare_digest(given, f"Bearer {token}".encode()):
                return self._reply(403)
            if self.path != "/mcp":
                return self._reply(404)
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or int(length) > MAX_BODY:
                return self._reply(413)
            try:
                message = json.loads(self.rfile.read(int(length)))
            except ValueError:
                return self._reply(400)
            # A connector identifies its own screenshot coordinate space. This header
            # cannot grant access; the token and shared switch still govern every action.
            client_id = self.headers.get("X-Desktop-Client", "")
            if isinstance(message, dict) and "id" in message and message.get("method") == "tools/call":
                if not re.fullmatch(r"[0-9a-f]{32}", client_id):
                    return self._reply(200, json.dumps({"jsonrpc": "2.0", "id": message.get("id"),
                        "error": {"code": -32602, "message": "Desktop connector is missing its session ID. Restart the updated connect.py."}}).encode())
            reply = handle(controller, message, client_id or None)
            self._reply(202) if reply is None else self._reply(200, json.dumps(reply).encode())

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server
