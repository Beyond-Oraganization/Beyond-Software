"""Starting the window: a local HTTP server on 127.0.0.1 and the user's browser pointed at it.

One window per user: `ui.json` in the hub folder records the running server; starting again only opens the browser
there. The server ends by itself once the page has been closed for `IDLE_SECONDS` and no operation is running.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from beyond_software.manager import Hub
from beyond_software.web.app import MAX_BODY, HubApp, Response
from beyond_software.web.jobs import Jobs

IDLE_SECONDS = 90.0  # the page asks every 2 s while it is open
WATCH_SECONDS = 5.0


class Handler(BaseHTTPRequestHandler):
    """Hands each request to `HubApp.dispatch`."""
    server: WindowServer

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _handle(self) -> None:
        length = max(0, int(self.headers.get("content-length") or 0))
        body = self.rfile.read(min(length, MAX_BODY + 1)) if length else b""  # dispatch refuses anything over MAX_BODY
        headers = {name.lower(): value for name, value in self.headers.items()}
        self._write(self.server.app.dispatch(self.command, self.path, headers, body))

    def _write(self, response: Response) -> None:
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        for name, value in response.headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(response.body)

    do_GET = do_POST = do_PUT = do_DELETE = _handle


class WindowServer(ThreadingHTTPServer):
    """The HTTP server carrying the app (the handler reads it from `self.server.app`)."""
    daemon_threads = True
    app: HubApp


def ui_file(hub: Hub) -> str:
    """Where the running window records its port."""
    return os.path.join(hub.folders.root, "ui.json")


def local_opener() -> Callable:
    """`urlopen` that never goes through a proxy: the window is on this computer, and a system or corporate proxy
    would otherwise get the request (or refuse it)."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def running_window(hub: Hub, opener: Callable | None = None, executable: str | None = None) -> str | None:
    """The address of a window of this same installed copy that is already running, or None. A window of another copy
    (an older version, a test build) is never reused: it would show that copy's products and keys."""
    opener = opener or local_opener()
    try:
        with open(ui_file(hub), encoding="utf-8") as handle:
            port = int(json.load(handle)["port"])
        with opener(f"http://127.0.0.1:{port}/api/job", timeout=2) as response:
            answer = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    same = isinstance(answer, dict) and answer.get("executable") == (executable or sys.executable)
    return f"http://127.0.0.1:{port}/" if same else None


RESTART_GRACE = 5.0  # after a hub update the page has this long to show the message, then the old hub ends


def _watch(server: WindowServer, jobs: Jobs, idle: float) -> None:
    while True:
        time.sleep(WATCH_SECONDS)
        updated = jobs.restart_after is not None and time.monotonic() - jobs.restart_after > RESTART_GRACE
        if updated or (server.app.idle_for() > idle and not jobs.running()):
            server.shutdown()
            return


def run_window(hub: Hub, *, port: int = 0, open_browser: bool = True, idle: float = IDLE_SECONDS) -> str:
    """Serves the window until it has been idle long enough; returns the address it used."""
    existing = running_window(hub)
    if existing:
        if open_browser:
            webbrowser.open(existing)
        return existing
    server = WindowServer(("127.0.0.1", port), Handler)
    actual = server.server_address[1]
    jobs = Jobs(hub)
    server.app = HubApp(hub, jobs, int(actual))
    url = f"http://127.0.0.1:{actual}/"
    os.makedirs(hub.folders.root, exist_ok=True)
    with open(ui_file(hub), "w", encoding="utf-8") as handle:
        json.dump({"port": actual, "pid": os.getpid()}, handle)
    threading.Thread(target=_watch, args=(server, jobs, idle), name="idle-watch", daemon=True).start()
    if open_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    print(f"Beyond Software: {url}", flush=True)  # noqa: T201 — the address for whoever started it from a terminal
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if os.path.exists(ui_file(hub)):
            os.unlink(ui_file(hub))
    return url
