"""Local control panel: a single page plus a small JSON API.

Only listens on 127.0.0.1. POSTs must be JSON, which stops other websites
from changing your lights (a cross-site form can't send that content type),
and the Host header is checked to block DNS-rebinding tricks.
"""

from __future__ import annotations

import http.client
import json
import logging
import socketserver
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .bulbs import METHODS, TRANSITIONS
from .color import AREAS, STYLES
from .paths import resource

log = logging.getLogger("screen_sync.server")

ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


class _LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        # HTTPServer looks up a host name for its address here (socket.getfqdn), which
        # can hang for half a minute on a Mac with slow DNS, so the panel and menu-bar
        # icon would be late. We only ever serve 127.0.0.1, so skip the lookup.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # the window may drop a connection at any time
            super().handle_error(request, client_address)


def ask_to_quit(port: int) -> bool:
    """Ask the copy of Ambient Sync on this port to quit. False if something else has the port."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", "/api/state")
        reply = conn.getresponse()
        reply.read()
        if not reply.getheader("Server", "").startswith("AmbientSync"):
            return False
        conn.request("POST", "/api/quit", "{}", {"Content-Type": "application/json"})
        return conn.getresponse().status == HTTPStatus.OK
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def claim_port(start, port: int, timeout: float = 15.0):
    """start(port), even if the port is taken: the copy of the app you just opened wins.

    Another copy (say, the old version after an update) is asked to quit. It restores the
    lights first, and its port is free once it has exited. If a different program has the
    port, use any free one: the app's own window doesn't need a fixed address.
    """
    try:
        return start(port)
    except OSError as exc:
        log.info("Port %d is taken (%s)", port, exc)
    if ask_to_quit(port):
        log.info("Another copy of Ambient Sync was running: taking over from it")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.2)
            try:
                return start(port)
            except OSError:
                pass
        log.warning("The other copy did not quit")
    return start(0)


class PanelServer:
    def __init__(self, engine, port: int, *, on_settings_changed, on_quit, info=None,
                 on_cloud_setup=None, on_open=None, setup_errors=()) -> None:
        self.engine = engine
        self.on_settings_changed = on_settings_changed
        self.on_quit = on_quit
        self.info = info or (lambda: {})
        self.on_cloud_setup = on_cloud_setup
        self.on_open = on_open
        self.setup_errors = tuple(setup_errors)
        self._setup_lock = threading.Lock()
        self.httpd = _LocalServer(("127.0.0.1", port), self._make_handler())
        self.port = self.httpd.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def serve_forever(self) -> None:
        self.httpd.serve_forever(poll_interval=0.25)

    def stop(self) -> None:
        threading.Thread(target=self.httpd.shutdown, daemon=True).start()

    def state(self) -> dict:
        data = self.engine.snapshot()
        data.update(self.info())
        data["choices"] = {
            "areas": list(AREAS), "styles": list(STYLES),
            "transitions": list(TRANSITIONS), "methods": list(METHODS),
        }
        return data

    # ------------------------------------------------------------- handler
    def _make_handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "AmbientSync"

            def log_message(self, fmt, *args):  # keep the console quiet
                log.debug("%s - %s", self.address_string(), fmt % args)

            def _host_ok(self) -> bool:
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
                return host in ALLOWED_HOSTS

            def _send(self, status: int, body: bytes, ctype: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, data, status: int = 200) -> None:
                self._send(status, json.dumps(data).encode(), "application/json")

            def _error(self, status: int, message: str) -> None:
                self._json({"error": message}, status)

            def do_GET(self):
                if not self._host_ok():
                    return self._error(HTTPStatus.FORBIDDEN, "bad host")
                if self.path in ("/", "/index.html"):
                    with open(resource("panel.html"), "rb") as fh:
                        return self._send(200, fh.read(), "text/html; charset=utf-8")
                if self.path == "/api/state":
                    return self._json(server.state())
                return self._error(HTTPStatus.NOT_FOUND, "not found")

            def do_POST(self):
                if not self._host_ok():
                    return self._error(HTTPStatus.FORBIDDEN, "bad host")
                if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                    return self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send JSON")
                try:
                    length = min(int(self.headers.get("Content-Length") or 0), 65536)
                    body = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(body, dict):
                        raise ValueError("expected a JSON object")
                except ValueError as exc:
                    return self._error(HTTPStatus.BAD_REQUEST, f"bad JSON: {exc}")

                engine = server.engine
                extra = {}
                try:
                    if self.path == "/api/settings":
                        if engine.settings.update(body):
                            server.on_settings_changed()
                    elif self.path == "/api/sync":
                        engine.set_syncing(bool(body.get("on")))
                    elif self.path == "/api/quit":
                        self._json({"ok": True})
                        server.on_quit()
                        return
                    elif self.path == "/api/open" and server.on_open:
                        server.on_open(str(body.get("what", "")))
                    elif self.path == "/api/setup/cloud" and server.on_cloud_setup:
                        if not server._setup_lock.acquire(blocking=False):
                            return self._error(HTTPStatus.CONFLICT, "setup is already running")
                        try:
                            extra = server.on_cloud_setup(body)
                        except server.setup_errors as exc:
                            return self._error(HTTPStatus.BAD_REQUEST, str(exc))
                        finally:
                            server._setup_lock.release()
                    elif self.path.startswith("/api/bulbs/"):
                        parts = self.path.split("/")  # ['', 'api', 'bulbs', id, action?]
                        bulb = engine.find_bulb(parts[3]) if len(parts) > 3 else None
                        if bulb is None:
                            return self._error(HTTPStatus.NOT_FOUND, "no such bulb")
                        action = parts[4] if len(parts) > 4 else ""
                        if action == "test":
                            bulb.request_test()
                        elif action == "":
                            if "area" in body:
                                area = body["area"] or None
                                if area is not None and area not in AREAS:
                                    raise ValueError(f"area must be one of {', '.join(AREAS)}")
                                bulb.cfg.area = area
                            if "method" in body:
                                bulb.set_method(str(body["method"]))
                            server.on_settings_changed()  # remember per-bulb choices
                        else:
                            return self._error(HTTPStatus.NOT_FOUND, "unknown action")
                    else:
                        return self._error(HTTPStatus.NOT_FOUND, "not found")
                except ValueError as exc:
                    return self._error(HTTPStatus.BAD_REQUEST, str(exc))
                data = server.state()
                data.update(extra or {})
                return self._json(data)

        return Handler
