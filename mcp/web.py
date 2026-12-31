"""Serves the protocol on this PC only, to callers that hold the token."""

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json

from protocol import handle

MAX_BODY = 1_000_000


def make_server(controller, token, port=0):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, *args):
            pass

        def _reply(self, status, body=b""):
            self.send_response(status)
            if body:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def do_GET(self):
            self._reply(405)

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
            reply = handle(controller, message)
            self._reply(202) if reply is None else self._reply(200, json.dumps(reply).encode())

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server
