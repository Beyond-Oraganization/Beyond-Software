"""The hub's window as HTTP: one page, its assets and a small JSON API, served only to this computer.

Protections (as in the Beyond Sales panel): only `127.0.0.1:<port>` and `localhost:<port>` as Host (no DNS rebinding),
an Origin, when sent, must be this page, POST only with `application/json` (a foreign page cannot send that without a
preflight, which is never answered), small bodies, and headers that forbid framing, sniffing and outside scripts.
Removing a product together with its data needs the product id typed again, checked here, not only in the page.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from beyond_software import __version__, selfupdate
from beyond_software.catalog import CatalogError, Release
from beyond_software.manager import Hub, Offer
from beyond_software.state import save_state
from beyond_software.versions import format_version
from beyond_software.web.jobs import ACTIONS, JobBusy, Jobs

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
MAX_BODY = 16 * 1024
CATALOG_TTL = 600.0  # the catalog is fetched again at most every 10 minutes (or on "Check for updates")
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".woff2": "font/woff2", ".svg": "image/svg+xml"}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


@dataclass
class Response:
    """What goes back to the browser."""
    status: int
    body: bytes
    content_type: str = "application/json"
    headers: dict = field(default_factory=dict)


def json_response(status: int, data: object) -> Response:
    """A JSON answer."""
    return Response(status, json.dumps(data).encode("utf-8"))


def error(status: int, message: str) -> Response:
    """A JSON error the page shows as text."""
    return json_response(status, {"error": message})


def asset_names() -> dict[str, str]:
    """Every file under assets/ by its URL path (`/assets/hub.js`); nothing else is ever served from disk."""
    found = {}
    for folder, _, files in os.walk(ASSETS):
        for name in files:
            path = os.path.join(folder, name)
            found["/assets/" + os.path.relpath(path, ASSETS).replace(os.sep, "/")] = path
    return found


def offer_json(offer: Offer, hub: Hub) -> dict:
    """A product card's data (all text; the page puts it in the page only as text)."""
    saved = hub.saved_state().products.get(offer.product.id)
    return {"id": offer.product.id, "name": offer.product.name, "description": offer.product.description,
            "installed": offer.installed, "newest": format_version(offer.release.version) if offer.release else None,
            "update_available": offer.update_available, "last_error": saved.last_error if saved else "",
            "data_dir": saved.data_dir if saved else ""}


class HubApp:
    """Routes and protections; `dispatch` is a pure function of the request, so tests need no sockets."""

    def __init__(self, hub: Hub, jobs: Jobs, port: int, clock: Callable[[], float] = time.monotonic):
        self.hub, self.jobs, self.clock = hub, jobs, clock
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.assets = asset_names()
        self.last_seen = clock()
        self._catalog: tuple[float, list[Offer] | None, str] = (-CATALOG_TTL, None, "")
        self._hub_release: Release | None = None

    def dispatch(self, method: str, path: str, headers: dict, body: bytes) -> Response:
        self.last_seen = self.clock()
        refused = self._refuse(method, headers, body)
        response = refused or self._route(method, path.split("?")[0], path, body)
        response.headers = {**SECURITY_HEADERS, **response.headers}
        return response

    def _refuse(self, method: str, headers: dict, body: bytes) -> Response | None:
        host = (headers.get("host") or "").lower()
        if host not in self.allowed_hosts:
            return error(403, "Host not allowed.")
        origin = headers.get("origin")
        if origin is not None and origin != f"http://{host}":
            return error(403, "Origin not allowed.")
        if method not in ("GET", "POST"):
            return error(405, "Method not allowed.")
        if method == "POST":
            if len(body) > MAX_BODY:
                return error(413, "Request too large.")
            if (headers.get("content-type") or "").split(";")[0].strip().lower() != "application/json":
                return error(415, "Content-Type: application/json is required.")
        return None

    def _route(self, method: str, path: str, full: str, body: bytes) -> Response:
        if method == "GET" and path in ("/", "/index.html"):
            return self._file(os.path.join(ASSETS, "index.html"))
        if method == "GET" and path in self.assets:
            return self._file(self.assets[path])
        if method == "GET" and path == "/api/state":
            return json_response(200, self.state(refresh="refresh=1" in full))
        if method == "GET" and path == "/api/job":
            # `executable` says which installed copy answers, so a start of another copy never reuses this window
            return json_response(200, {"job": self.jobs.snapshot(), "executable": sys.executable})
        if method == "POST" and path in ("/api/action", "/api/settings"):
            try:
                data = json.loads(body.decode("utf-8") or "{}")
            except (UnicodeDecodeError, ValueError):
                return error(400, "Invalid JSON.")
            if not isinstance(data, dict):
                return error(400, "The request body must be a JSON object.")
            return self.action(data) if path == "/api/action" else self.settings(data)
        return error(404, "Not found.")

    def _file(self, path: str) -> Response:
        with open(path, "rb") as handle:
            return Response(200, handle.read(), TYPES.get(os.path.splitext(path)[1], "application/octet-stream"))

    # ---- API -------------------------------------------------------------------------------------------------------

    def _offers(self, refresh: bool, automatic: bool) -> tuple[list[Offer] | None, str]:
        """The catalog's offers, fetched on "Check for updates" or, with automatic checks on, when the last fetch is
        older than `CATALOG_TTL`; otherwise the last result (None before the first fetch)."""
        fetched_at, offers, problem = self._catalog
        if refresh or (automatic and self.clock() - fetched_at >= CATALOG_TTL):
            try:
                found = self.hub.d.fetch_catalog()
                offers, problem = self.hub.offers_from(found), ""
                self._hub_release = selfupdate.available(found, self.hub.d.platform, self.hub.d.hub_version)
            except CatalogError as exc:
                offers, problem = None, str(exc)
            self._catalog = (self.clock(), offers, problem)
        return offers, problem

    def state(self, refresh: bool = False) -> dict:
        """Products with what is installed; installed ones stay manageable when the catalog cannot be trusted."""
        saved = self.hub.saved_state()
        offers, problem = self._offers(refresh, saved.check_updates)
        if offers is not None:
            products = [offer_json(offer, self.hub) for offer in offers]
        else:
            products = [{"id": pid, "name": item.name or pid, "description": "", "installed": item.version, "newest": None,
                         "update_available": False, "last_error": item.last_error, "data_dir": item.data_dir}
                        for pid, item in sorted(saved.products.items())]
        hub_update = format_version(self._hub_release.version) if self._hub_release else None
        return {"hub_version": __version__, "platform": self.hub.d.platform, "products": products, "hub_update": hub_update,
                "catalog_error": problem, "check_updates": saved.check_updates, "job": self.jobs.snapshot()}

    def action(self, data: dict) -> Response:
        action, product = data.get("action"), data.get("product")
        if action == "update-hub":
            product = selfupdate.HUB_ID
        if action not in ACTIONS or not isinstance(product, str) or not product:
            return error(400, f"action must be one of {', '.join(ACTIONS)}, with a product.")
        delete_data = data.get("delete_data") is True
        if delete_data and data.get("confirm") != product:
            return error(400, "To delete the data too, type the product id to confirm.")
        try:
            job = self.jobs.start(action, product, delete_data=delete_data and action == "uninstall")
        except JobBusy as exc:
            return error(409, str(exc))
        self._catalog = (-CATALOG_TTL, None, "")  # the next state read fetches fresh versions
        return json_response(202, {"job": job.to_json()})

    def settings(self, data: dict) -> Response:
        if not isinstance(data.get("check_updates"), bool):
            return error(400, "check_updates must be true or false.")
        saved = self.hub.saved_state()
        saved.check_updates = data["check_updates"]
        save_state(self.hub.folders.state, saved)
        return json_response(200, {"check_updates": saved.check_updates})

    def idle_for(self) -> float:
        """Seconds since the page last asked for anything."""
        return self.clock() - self.last_seen
