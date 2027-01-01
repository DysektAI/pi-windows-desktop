"""What each MCP client starts: passes its messages to the one desktop app, and opens the app if needed.

Uses only the standard library and stays small, because every client runs its own copy.
"""

import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

HOME = Path(os.environ.get("AGENT_DESKTOP_HOME") or Path.home() / ".agent-desktop")
APP = Path(__file__).resolve().with_name("app.py")
# One identity per connector process, not a permission or a credential.
CLIENT_ID = secrets.token_hex(16)
# Some clients, such as T3 Code, keep the tool list for hours and would miss an update of the app.
# Sent once per run, after the first use, so the next session asks again.
CHANGED = b'{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n'


def proof(token, nonce):
    """What only a holder of the token can answer to this nonce. It does not give the token away."""
    return hmac.new(token.encode(), f"agent-desktop hello {nonce}".encode(), hashlib.sha256).hexdigest()


def greet(link, token):
    """Raises OSError unless the app itself answers: after a crash, another program may have taken its port."""
    nonce = secrets.token_hex(32)
    link.request("GET", "/hello", headers={"X-Desktop-Nonce": nonce})
    reply = link.getresponse()
    answer = reply.read(65)
    if reply.status != 200 or not hmac.compare_digest(answer, proof(token, nonce).encode()):
        raise ConnectionRefusedError("server.json is from an earlier run")


def send(body, timeout=300):
    """Returns the reply bytes, b'' for a notification. Raises OSError if the app is not there."""
    try:
        state = json.loads((HOME / "server.json").read_text("utf-8"))
        port, token = int(state["port"]), str(state["token"])
    except (ValueError, KeyError, TypeError) as error:
        raise OSError("unreadable server.json") from error
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        link.connect()
        link.auto_open = 0  # Never reconnect by itself: only this connection is proved to reach the app.
        greet(link, token)
        link.request("POST", "/mcp", body, {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "X-Desktop-Client": CLIENT_ID})
        reply = link.getresponse()
        data = reply.read()
        if reply.status == 403:
            raise ConnectionRefusedError("server.json is from an earlier run")
        if reply.status not in (200, 202):
            raise RuntimeError(f"The desktop app answered {reply.status}.")
        return data
    finally:
        link.close()


def running():
    try:
        send(b'{"jsonrpc":"2.0","id":0,"method":"ping"}', timeout=5)
        return True
    except (OSError, http.client.HTTPException, RuntimeError):
        return False


def quit_requested():
    return (HOME / "quit.requested").exists()


def ensure_app(wait=15):
    if quit_requested():
        return False
    if running():
        return True
    python = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen(
        [str(python if python.exists() else sys.executable), str(APP), "--from-connector"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, cwd=str(APP.parent),
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    end = time.monotonic() + wait
    while time.monotonic() < end:
        time.sleep(0.2)
        if quit_requested():
            return False
        if running():
            return True
    return False


def main():
    out, told = sys.stdout.buffer, False
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
            id_, method = message.get("id"), message.get("method")
        except (ValueError, AttributeError):
            continue
        # Never resend after a failure: the click may already have happened.
        try:
            reply = send(line) if ensure_app() else None
            problem = ("The user quit Agents. Open the Agents app manually to restart it."
                       if quit_requested() else "The desktop app did not start. See app.log in .agent-desktop.")
        except (OSError, http.client.HTTPException, RuntimeError) as error:
            reply, problem = None, f"Lost the desktop app ({type(error).__name__}). Take a new screenshot before you continue."
        if reply is None and id_ is not None:
            reply = json.dumps({"jsonrpc": "2.0", "id": id_, "error": {"code": -32000, "message": problem}}).encode()
        if reply:
            out.write(reply + b"\n")
            if not told and method in ("tools/list", "tools/call"):
                out.write(CHANGED)
                told = True
            out.flush()


if __name__ == "__main__":
    main()
