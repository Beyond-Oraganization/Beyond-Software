"""Beyond Software updating itself, and removing every product (what the Windows uninstaller asks for)."""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stdout

from beyond_software import catalog, cli, selfupdate
from beyond_software.packages import PackageError
from beyond_software.versions import parse_version
from beyond_software.web.app import HubApp
from beyond_software.web.jobs import Jobs
from tests.helpers import catalog_with_hub, hub_package_bytes, package_entry, release, write
from tests.test_manager import BASE, HubCase

PORT = 8780
JSON = {"host": f"127.0.0.1:{PORT}", "content-type": "application/json"}


def hub_url(version: str) -> str:
    return f"{BASE}/hub-v{version}/beyond-software-{version}-macos-arm64.tar.gz"


class SelfUpdateCase(HubCase):
    def setUp(self):
        super().setUp()
        self.hub_releases: list = []
        self.hub.d.fetch_catalog = lambda: catalog.parse(catalog_with_hub(self.releases, self.hub_releases))

    def publish_hub(self, version: str, data: bytes | None = None):
        data = data or hub_package_bytes(version)
        self.web.files[hub_url(version)] = data
        self.hub_releases.insert(0, release(version, {"macos-arm64": package_entry(hub_url(version), data)}))


class SelfUpdateTests(SelfUpdateCase):
    def test_a_newer_hub_is_unpacked_next_to_this_one_and_named_in_current(self):
        self.publish_hub("0.2.0")
        self.assertEqual(self.hub.hub_update().version, (0, 2, 0))
        message = self.hub.update_self()
        self.assertIn("updated to 0.2.0", message)
        self.assertEqual(selfupdate.read_current(self.hub.folders), "0.2.0")
        folder = os.path.join(self.hub.folders.hub, "0.2.0")
        self.assertTrue(os.path.isfile(os.path.join(folder, "python", "bin", "python3")))
        self.assertEqual(self.hooks.calls, [])  # no product code runs for a hub update

    def test_nothing_newer_means_nothing_changes(self):
        self.publish_hub("0.1.0")
        self.assertIsNone(self.hub.hub_update())
        self.assertIn("is up to date", self.hub.update_self())
        self.assertIsNone(selfupdate.read_current(self.hub.folders))

    def test_a_package_that_is_not_the_promised_hub_changes_nothing(self):
        self.publish_hub("0.2.0", data=hub_package_bytes("0.2.0", id="evil-hub"))
        with self.assertRaisesRegex(PackageError, "is not Beyond Software 0.2.0"):
            self.hub.update_self()
        self.assertIsNone(selfupdate.read_current(self.hub.folders))
        self.assertFalse(os.path.exists(os.path.join(self.hub.folders.hub, "0.2.0")))

    def test_only_the_running_and_the_new_hub_stay(self):
        for old in ("0.0.5", "0.1.0"):
            os.makedirs(os.path.join(self.hub.folders.hub, old))
        self.publish_hub("0.2.0")
        self.hub.update_self()
        self.assertEqual(sorted(name for name in os.listdir(self.hub.folders.hub) if name != "current.txt"), ["0.1.0", "0.2.0"])

    def test_the_hub_is_never_offered_or_installed_as_a_product(self):
        self.publish("1.0.0")
        self.publish_hub("0.2.0")
        self.assertEqual([offer.product.id for offer in self.hub.offers()], ["beyond-sales"])
        with self.assertRaisesRegex(Exception, "not in the product catalog"):
            self.hub.install("beyond-software")

    def test_windows_hub_folders_have_python_exe(self):
        self.assertTrue(selfupdate.python_of("/h/0.2.0", "windows-x64").endswith(os.path.join("python", "python.exe")))
        self.assertIsNone(selfupdate.available(catalog.parse(catalog_with_hub([], [])), None, parse_version("0.1.0")))


class WindowTests(SelfUpdateCase):
    def test_the_window_offers_the_hub_update_and_closes_after_it(self):
        self.publish("1.0.0")
        self.publish_hub("0.2.0")
        jobs = Jobs(self.hub, start=lambda work: work())
        app = HubApp(self.hub, jobs, PORT)
        state = json.loads(app.dispatch("GET", "/api/state", JSON, b"").body)
        self.assertEqual((state["hub_update"], [p["id"] for p in state["products"]]), ("0.2.0", ["beyond-sales"]))
        response = app.dispatch("POST", "/api/action", JSON, json.dumps({"action": "update-hub"}).encode())
        self.assertEqual(response.status, 202)
        job = json.loads(app.dispatch("GET", "/api/job", JSON, b"").body)["job"]
        self.assertEqual((job["action"], job["state"], job["product"]), ("update-hub", "done", "beyond-software"))
        self.assertIsNotNone(jobs.restart_after)  # the old window ends shortly, so the next start runs 0.2.0

    def test_a_hub_that_is_up_to_date_keeps_its_window(self):
        jobs = Jobs(self.hub, start=lambda work: work())
        jobs.start("update-hub", "beyond-software")
        self.assertIsNone(jobs.restart_after)


class UninstallAllTests(SelfUpdateCase):
    def test_every_product_is_removed_and_failures_are_reported(self):
        self.publish("1.0.0")
        self.hub.install("beyond-sales")
        write(os.path.join(self.data_dir, "config.env"), "x")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["uninstall-all"], hub=self.hub), 0)
        self.assertIn("its data stays", out.getvalue())
        self.assertTrue(os.path.exists(self.data_dir))
        self.assertEqual(self.hub.saved_state().products, {})

    def test_with_delete_data_the_data_goes_too_and_a_failure_exits_1(self):
        self.publish("1.0.0")
        self.hub.install("beyond-sales")
        self.hooks.fail.add(("uninstall", "1.0.0"))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["uninstall-all", "--delete-data"], hub=self.hub), 1)
        self.hooks.fail.clear()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["uninstall-all", "--delete-data"], hub=self.hub), 0)
        self.assertFalse(os.path.exists(self.data_dir))


if __name__ == "__main__":
    unittest.main()
