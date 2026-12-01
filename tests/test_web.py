"""The window: protections, the JSON API, background jobs and the real HTTP server (no browser opens)."""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request

from beyond_software import catalog
from beyond_software.catalog import CatalogError
from beyond_software.web import app as web_app
from beyond_software.web import server as web_server
from beyond_software.web.app import HubApp
from beyond_software.web.jobs import Jobs
from tests.helpers import write
from tests.test_manager import HubCase

PORT = 8780
HOST = {"host": f"127.0.0.1:{PORT}"}
JSON = {**HOST, "content-type": "application/json"}


class WebCase(HubCase):
    def setUp(self):
        super().setUp()
        self.publish("1.0.0")
        self.started = []
        self.jobs = Jobs(self.hub, start=self.run_now)
        self.app = HubApp(self.hub, self.jobs, PORT)

    def run_now(self, work):
        self.started.append(work)
        work()

    def get(self, path, headers=None):
        return self.app.dispatch("GET", path, HOST if headers is None else headers, b"")

    def post(self, path, data, headers=None):
        return self.app.dispatch("POST", path, JSON if headers is None else headers, json.dumps(data).encode())

    def data(self, response):
        return json.loads(response.body)


class ProtectionTests(WebCase):
    def test_only_this_computer_and_this_page_may_ask(self):
        self.assertEqual(self.get("/", {"host": "evil.example:8780"}).status, 403)  # DNS rebinding
        self.assertEqual(self.get("/", {**HOST, "origin": "https://evil.example"}).status, 403)
        self.assertEqual(self.get("/", {**HOST, "origin": f"http://127.0.0.1:{PORT}"}).status, 200)
        self.assertEqual(self.get("/", {"host": f"localhost:{PORT}"}).status, 200)

    def test_posts_must_be_small_json(self):
        self.assertEqual(self.post("/api/action", {"action": "install", "product": "beyond-sales"}, HOST).status, 415)
        big = self.app.dispatch("POST", "/api/action", JSON, b" " * (web_app.MAX_BODY + 1))
        self.assertEqual(big.status, 413)
        self.assertEqual(self.app.dispatch("POST", "/api/action", JSON, b"[1]").status, 400)
        self.assertEqual(self.app.dispatch("DELETE", "/api/action", JSON, b"").status, 405)

    def test_every_answer_forbids_framing_and_outside_scripts(self):
        for response in (self.get("/"), self.get("/api/state"), self.get("/nope")):
            self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
            self.assertEqual(response.headers["X-Frame-Options"], "DENY")

    def test_only_the_listed_assets_are_served(self):
        self.assertEqual(self.get("/assets/hub.js").content_type, "text/javascript; charset=utf-8")
        self.assertEqual(self.get("/assets/fonts/ibm-plex-sans-latin.woff2").content_type, "font/woff2")
        for path in ("/assets/../app.py", "/assets/%2e%2e/app.py", "/assets/", "/app.py"):
            self.assertEqual(self.get(path).status, 404, path)

    def test_the_page_never_puts_server_text_in_as_html(self):
        with open(os.path.join(web_app.ASSETS, "hub.js"), encoding="utf-8") as handle:
            script = handle.read()
        self.assertNotIn("innerHTML", script)
        with open(os.path.join(web_app.ASSETS, "index.html"), encoding="utf-8") as handle:
            page = handle.read()
        self.assertNotIn("<script>", page)  # no inline script: the CSP would block it anyway
        self.assertNotIn("style=", page)


class ApiTests(WebCase):
    def test_state_lists_products_with_what_is_installed(self):
        state = self.data(self.get("/api/state"))
        self.assertEqual([(p["id"], p["installed"], p["newest"]) for p in state["products"]], [("beyond-sales", None, "1.0.0")])
        self.assertEqual((state["platform"], state["catalog_error"], state["job"]), ("macos-arm64", "", None))

    def test_install_runs_as_a_job_and_the_state_follows(self):
        response = self.post("/api/action", {"action": "install", "product": "beyond-sales"})
        self.assertEqual(response.status, 202)
        job = self.data(self.get("/api/job"))["job"]
        self.assertEqual((job["action"], job["state"], job["message"]), ("install", "done", "Beyond Sales 1.0.0 is installed."))
        self.assertEqual(self.data(self.get("/api/state"))["products"][0]["installed"], "1.0.0")

    def test_a_failure_is_shown_with_the_products_own_output(self):
        self.hooks.fail.add(("setup", "1.0.0"))
        self.post("/api/action", {"action": "install", "product": "beyond-sales"})
        job = self.data(self.get("/api/job"))["job"]
        self.assertEqual(job["state"], "failed")
        self.assertIn("ERROR: something broke", job["message"])

    def test_one_operation_at_a_time(self):
        self.jobs._start = lambda work: None  # the first job stays running
        self.assertEqual(self.post("/api/action", {"action": "install", "product": "beyond-sales"}).status, 202)
        self.assertEqual(self.post("/api/action", {"action": "install", "product": "beyond-sales"}).status, 409)

    def test_bad_actions_are_refused(self):
        for body in ({"action": "format-disk", "product": "beyond-sales"}, {"action": "install"}, {"action": "install", "product": 5}):
            self.assertEqual(self.post("/api/action", body).status, 400, body)

    def test_deleting_data_needs_the_id_typed_again_on_the_server(self):
        self.post("/api/action", {"action": "install", "product": "beyond-sales"})
        write(os.path.join(self.data_dir, "config.env"), "x")
        refused = self.post("/api/action", {"action": "uninstall", "product": "beyond-sales", "delete_data": True, "confirm": "yes"})
        self.assertEqual(refused.status, 400)
        self.assertTrue(os.path.exists(self.data_dir))
        self.post("/api/action", {"action": "uninstall", "product": "beyond-sales", "delete_data": True, "confirm": "beyond-sales"})
        self.assertFalse(os.path.exists(self.data_dir))

    def test_removing_without_asking_for_data_keeps_it(self):
        self.post("/api/action", {"action": "install", "product": "beyond-sales"})
        write(os.path.join(self.data_dir, "config.env"), "x")
        self.post("/api/action", {"action": "uninstall", "product": "beyond-sales", "confirm": "beyond-sales"})
        self.assertTrue(os.path.exists(os.path.join(self.data_dir, "config.env")))

    def test_without_automatic_checks_the_catalog_is_read_only_on_request(self):
        calls = []
        real = self.hub.d.fetch_catalog
        self.hub.d.fetch_catalog = lambda: calls.append(1) or real()
        self.assertEqual(self.post("/api/settings", {"check_updates": False}).status, 200)
        self.app = HubApp(self.hub, self.jobs, PORT)
        self.assertEqual(self.data(self.get("/api/state"))["products"], [])
        self.assertEqual(calls, [])
        self.assertEqual(len(self.data(self.get("/api/state?refresh=1"))["products"]), 1)
        self.assertEqual(calls, [1])
        self.assertEqual(self.post("/api/settings", {"check_updates": "yes"}).status, 400)

    def test_an_untrusted_catalog_still_lets_installed_products_open(self):
        self.post("/api/action", {"action": "install", "product": "beyond-sales"})

        def untrusted():
            raise CatalogError("The product catalog's signature is not valid; nothing was installed.")

        self.hub.d.fetch_catalog = untrusted
        state = self.data(self.get("/api/state?refresh=1"))
        self.assertIn("signature is not valid", state["catalog_error"])
        self.assertEqual([(p["id"], p["installed"]) for p in state["products"]], [("beyond-sales", "1.0.0")])

    def test_the_catalog_is_not_fetched_on_every_poll(self):
        calls = []
        real = self.hub.d.fetch_catalog
        self.hub.d.fetch_catalog = lambda: calls.append(1) or real()
        for _ in range(5):
            self.get("/api/state")
            self.get("/api/job")
        self.assertEqual(len(calls), 1)


class JobTests(WebCase):
    def test_progress_reaches_the_job(self):
        seen = []
        self.jobs._start = lambda work: (seen.append(self.jobs.snapshot()), work())
        self.hub.d.report("ignored", 1, 2)  # no job yet: nothing to update
        self.post("/api/action", {"action": "install", "product": "beyond-sales"})
        self.assertEqual(seen[0]["state"], "running")

    def test_an_unexpected_error_does_not_leave_a_hung_job(self):
        def boom(*args, **kwargs):
            raise RuntimeError("disk on fire")

        self.hub.install = boom
        self.post("/api/action", {"action": "install", "product": "beyond-sales"})
        job = self.data(self.get("/api/job"))["job"]
        self.assertEqual((job["state"], job["message"]), ("failed", "Unexpected error: RuntimeError: disk on fire"))


class ServerTests(WebCase):
    def test_the_real_server_answers_and_ends_when_the_page_is_gone(self):
        self.hub.d.fetch_catalog = lambda: catalog.parse(b'{"schema": 1, "products": {}}')
        saved_watch = web_server.WATCH_SECONDS
        web_server.WATCH_SECONDS = 0.05
        self.addCleanup(setattr, web_server, "WATCH_SECONDS", saved_watch)
        done = []
        thread = threading.Thread(target=lambda: done.append(web_server.run_window(self.hub, open_browser=False, idle=0.5)))
        thread.start()
        address = None
        for _ in range(400):  # up to 20 s: a busy CI machine starts the server slowly
            address = web_server.running_window(self.hub)
            if address:
                break
            time.sleep(0.05)
        self.assertIsNotNone(address)
        opener = web_server.local_opener()
        with opener(address, timeout=5) as response:
            self.assertIn(b"Beyond Software", response.read())
        request = urllib.request.Request(address + "api/action", data=b"{}", method="POST")  # no JSON type: refused
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            opener(request, timeout=5)
        self.assertEqual(ctx.exception.code, 415)
        self.assertEqual(web_server.run_window(self.hub, open_browser=False), address)  # a second start reuses it
        self.assertIsNone(web_server.running_window(self.hub, executable="/other/copy/python3"))  # another copy does not
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())  # ended by itself after the idle time
        self.assertIsNone(web_server.running_window(self.hub))


if __name__ == "__main__":
    unittest.main()
