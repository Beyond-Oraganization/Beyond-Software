"""Installing, updating with rollback and removing products, with real small packages and fake hooks."""

from __future__ import annotations

import io
import os
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from functools import partial

from beyond_software import catalog, cli, hooks, packages, state
from beyond_software.manager import Hub, HubDeps, HubError
from beyond_software.packages import PackageError
from beyond_software.platforms import Folders
from beyond_software.versions import parse_version
from tests.helpers import FakeHooks, FakeWeb, catalog_bytes, package_bytes, package_entry, release, write

BASE = "https://github.com/Beyond-Oraganization/Beyond-Software/releases/download"


def url(version: str) -> str:
    return f"{BASE}/beyond-sales-v{version}/beyond-sales-{version}-macos-arm64.tar.gz"


class HubCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.web = FakeWeb({})
        self.releases: list = []
        self.hooks = FakeHooks()
        self.data_dir = os.path.join(self.root, "user-data", "Beyond Sales")
        self.hub = Hub(HubDeps(folders=Folders(os.path.join(self.root, "hub")), platform="macos-arm64",
                               hub_version=parse_version("0.1.0"), fetch_catalog=lambda: catalog.parse(catalog_bytes(self.releases)),
                               download=partial(packages.download, opener=self.web), run_hook=self.hooks,
                               data_dir=lambda name: self.data_dir))

    def publish(self, version: str, data: bytes | None = None, **changes):
        data = data or package_bytes("beyond-sales", version, "macos-arm64", **changes)
        self.web.files[url(version)] = data
        self.releases.insert(0, release(version, {"macos-arm64": package_entry(url(version), data)}))

    def current(self) -> str | None:
        return state.current_target(self.hub.folders.current("beyond-sales"))

    def versions_on_disk(self) -> list:
        folder = self.hub.folders.product("beyond-sales")
        return sorted(name for name in os.listdir(folder) if name != "current") if os.path.isdir(folder) else []


class InstallTests(HubCase):
    def test_install_unpacks_sets_up_opens_and_records(self):
        self.publish("1.0.0")
        self.assertEqual(self.hub.install("beyond-sales"), "Beyond Sales 1.0.0 is installed.")
        self.assertEqual(self.hooks.calls, [("setup", "1.0.0"), ("open", "1.0.0")])
        self.assertEqual(self.current(), "1.0.0")
        saved = self.hub.saved_state().products["beyond-sales"]
        self.assertEqual((saved.version, saved.versions, saved.data_dir), ("1.0.0", ["1.0.0"], self.data_dir))
        self.assertEqual(os.listdir(self.hub.folders.downloads), [])  # the archive does not stay around

    def test_progress_is_reported_phase_by_phase(self):
        self.publish("1.0.0")
        seen = []
        self.hub.d.report = lambda phase, done, total: seen.append((phase, done, total))
        self.hub.install("beyond-sales")
        size = self.releases[0]["packages"]["macos-arm64"]["size"]
        self.assertEqual(seen[0], ("download", 0, size))
        self.assertIn(("download", size, size), seen)
        self.assertEqual([phase for phase, _, _ in seen if phase != "download"], ["unpack", "setup", "open"])

    def test_a_failed_setup_leaves_nothing_installed(self):
        self.publish("1.0.0")
        self.hooks.fail.add(("setup", "1.0.0"))
        with self.assertRaisesRegex(HubError, "could not be set up:\nsetup of 1.0.0 failed"):
            self.hub.install("beyond-sales")
        self.assertFalse(os.path.exists(self.hub.folders.product("beyond-sales")))
        self.assertEqual(self.hub.saved_state().products, {})

    def test_a_tampered_package_never_runs(self):
        self.publish("1.0.0")
        good = self.web.files[url("1.0.0")]
        for tampered, message in ((good[:-1] + bytes([good[-1] ^ 1]), "does not match the catalog"),  # same size
                                  (good + b"extra", "larger than the catalog says")):
            self.web.files[url("1.0.0")] = tampered
            with self.subTest(message), self.assertRaisesRegex(PackageError, message):
                self.hub.install("beyond-sales")
        self.assertEqual(self.hooks.calls, [])
        self.assertEqual(os.listdir(self.hub.folders.downloads), [])  # nothing half-downloaded stays

    def test_a_package_that_is_not_what_the_catalog_promised_is_refused(self):
        self.publish("1.0.0", data=package_bytes("beyond-sales", "6.6.6", "macos-arm64"))  # served as 1.0.0
        with self.assertRaisesRegex(PackageError, "is not beyond-sales 1.0.0"):
            self.hub.install("beyond-sales")
        self.assertEqual((self.hooks.calls, self.versions_on_disk()), ([], []))

    def test_no_package_for_this_computer_or_unknown_products(self):
        self.publish("1.0.0")
        with self.assertRaisesRegex(HubError, "not in the product catalog"):
            self.hub.install("other")
        self.hub.d.platform = None
        with self.assertRaisesRegex(HubError, "Apple silicon Macs and 64-bit Windows only"):
            self.hub.install("beyond-sales")

    def test_installing_twice_points_to_update(self):
        self.publish("1.0.0")
        self.hub.install("beyond-sales")
        with self.assertRaisesRegex(HubError, "already installed"):
            self.hub.install("beyond-sales")


class UpdateTests(HubCase):
    def setUp(self):
        super().setUp()
        self.publish("1.0.0")
        self.hub.install("beyond-sales")
        self.hooks.calls.clear()

    def test_update_stops_backs_up_switches_sets_up_and_opens(self):
        self.publish("1.1.0")
        self.assertEqual(self.hub.update("beyond-sales"), "Beyond Sales is updated to 1.1.0.")
        self.assertEqual(self.hooks.calls, [("stop", "1.0.0"), ("backup", "1.0.0"), ("setup", "1.1.0"), ("open", "1.1.0")])
        self.assertEqual((self.current(), self.versions_on_disk()), ("1.1.0", ["1.0.0", "1.1.0"]))
        self.assertEqual(self.hub.offers()[0].update_available, False)

    def test_a_failed_setup_rolls_back_to_the_old_version(self):
        self.publish("1.1.0")
        self.hooks.fail.add(("setup", "1.1.0"))
        with self.assertRaisesRegex(HubError, r"1.1.0 could not be set up, so 1.0.0 is back\. Database backup: .*x\.sql"):
            self.hub.update("beyond-sales")
        self.assertEqual(self.hooks.calls[-3:], [("setup", "1.1.0"), ("setup", "1.0.0"), ("open", "1.0.0")])
        saved = self.hub.saved_state().products["beyond-sales"]
        self.assertEqual((self.current(), saved.version), ("1.0.0", "1.0.0"))
        self.assertIn("update to 1.1.0 failed", saved.last_error)

    def test_a_failed_stop_or_backup_changes_nothing(self):
        self.publish("1.1.0")
        for hook in ("stop", "backup"):
            self.hooks.fail = {(hook, "1.0.0")}
            with self.subTest(hook), self.assertRaisesRegex(HubError, f"could not {hook} before the update; nothing changed"):
                self.hub.update("beyond-sales")
            self.assertEqual(self.current(), "1.0.0")
            self.assertNotIn(("setup", "1.1.0"), self.hooks.calls)

    def test_only_the_two_newest_versions_stay_on_the_disk(self):
        for version in ("1.1.0", "1.2.0"):
            self.publish(version)
            self.hub.update("beyond-sales")
        self.assertEqual(self.versions_on_disk(), ["1.1.0", "1.2.0"])
        self.assertEqual(self.hub.saved_state().products["beyond-sales"].versions, ["1.2.0", "1.1.0"])

    def test_nothing_newer_means_nothing_runs(self):
        self.assertEqual(self.hub.update("beyond-sales"), "Beyond Sales 1.0.0 is up to date.")
        self.assertEqual(self.hooks.calls, [])

    def test_offers_show_the_update(self):
        self.publish("2.0.0")
        offer = self.hub.offers()[0]
        self.assertEqual((offer.installed, offer.update_available), ("1.0.0", True))


class UninstallTests(HubCase):
    def setUp(self):
        super().setUp()
        self.publish("1.0.0")
        self.hub.install("beyond-sales")
        write(os.path.join(self.data_dir, "config.env"), "DB_NAME=perno_maile\n")

    def test_uninstall_keeps_the_data_by_default(self):
        self.assertIn("its data stays in", self.hub.uninstall("beyond-sales"))
        self.assertIn(("uninstall", "1.0.0"), self.hooks.calls)
        self.assertFalse(os.path.exists(self.hub.folders.product("beyond-sales")))
        self.assertTrue(os.path.exists(os.path.join(self.data_dir, "config.env")))

    def test_data_goes_only_when_asked(self):
        self.assertIn("and its data are removed", self.hub.uninstall("beyond-sales", delete_data=True))
        self.assertFalse(os.path.exists(self.data_dir))

    def test_a_failed_uninstall_hook_keeps_the_program(self):
        self.hooks.fail.add(("uninstall", "1.0.0"))
        with self.assertRaisesRegex(HubError, "could not be removed cleanly"):
            self.hub.uninstall("beyond-sales")
        self.assertTrue(os.path.exists(self.hub.folders.product("beyond-sales")))

    def test_the_command_line_asks_before_deleting_data(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.cmd_uninstall(self.hub, cli.build_parser().parse_args(["uninstall", "beyond-sales", "--delete-data"]),
                                     ask=lambda prompt: "no")
        self.assertEqual(code, 1)
        self.assertTrue(os.path.exists(self.data_dir))
        with redirect_stdout(out):
            cli.cmd_uninstall(self.hub, cli.build_parser().parse_args(["uninstall", "beyond-sales", "--delete-data"]),
                              ask=lambda prompt: "beyond-sales")
        self.assertFalse(os.path.exists(self.data_dir))


class LockAndCliTests(HubCase):
    def test_one_operation_at_a_time_and_a_dead_lock_is_cleared(self):
        self.publish("1.0.0")
        write(self.hub.folders.lock, str(os.getpid()))  # this process is alive: a real other operation
        with self.assertRaisesRegex(state.LockedError, "Another Beyond Software operation"):
            self.hub.install("beyond-sales")
        write(self.hub.folders.lock, "999999999")  # a crashed operation
        self.hub.install("beyond-sales")
        self.assertFalse(os.path.exists(self.hub.folders.lock))

    def test_the_command_line_lists_and_reports_errors_in_one_line(self):
        self.publish("1.0.0")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cli.main(["list"], hub=self.hub), 0)
            self.assertEqual(cli.main(["update", "beyond-sales"], hub=self.hub), 1)
        self.assertIn("beyond-sales", out.getvalue())
        self.assertIn("not installed", out.getvalue())
        self.assertEqual(err.getvalue().strip(), "ERROR: beyond-sales is not installed.")


class PackageAndHookTests(unittest.TestCase):
    def test_unsafe_archives_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = os.path.join(tmp, "evil.tar.gz")
            with tarfile.open(archive, "w:gz") as bundle:
                info = tarfile.TarInfo("../evil")
                info.size = 1
                bundle.addfile(info, io.BytesIO(b"x"))
            with self.assertRaisesRegex(PackageError, "could not be unpacked safely"):
                packages.unpack(archive, os.path.join(tmp, "out"))

    def test_manifest_rules(self):
        cases = {"hooks must be exactly": {"hooks": {"setup": ["x"]}}, "plain folder name": {"data_dir_name": "../x"},
                 "path inside the package": {"python": "/usr/bin/python3"}, "is missing from the package": {"python": "python/none"},
                 "unknown format": {"schema": 2}}
        for message, changes in cases.items():
            with self.subTest(message), tempfile.TemporaryDirectory() as tmp:
                archive = os.path.join(tmp, "p.tar.gz")
                with open(archive, "wb") as handle:
                    handle.write(package_bytes("beyond-sales", "1.0.0", "macos-arm64", **changes))
                folder = packages.unpack(archive, os.path.join(tmp, "out"))
                with self.assertRaisesRegex(PackageError, message):
                    packages.read_manifest(folder, "beyond-sales", parse_version("1.0.0"), "macos-arm64")

    def test_hooks_run_without_a_shell_with_placeholders_and_the_product_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = os.path.join(tmp, "p.tar.gz")
            with open(archive, "wb") as handle:
                handle.write(package_bytes("beyond-sales", "1.0.0", "macos-arm64"))
            folder = packages.unpack(archive, os.path.join(tmp, "out"))
            manifest = packages.read_manifest(folder, "beyond-sales", parse_version("1.0.0"), "macos-arm64")
            seen = {}

            def run(argv, **kw):
                seen.update(argv=argv, **kw)
                from types import SimpleNamespace
                return SimpleNamespace(returncode=0, stdout="line\n" * 100, stderr="")

            result = hooks.run_hook(manifest, "setup", folder, "/data dir", "--no-service", run=run)
        self.assertEqual(seen["argv"], [os.path.join(folder, "python", "bin", "python3"), "-m", "perno.cli.app", "setup", "--no-service"])
        self.assertEqual((seen["cwd"], seen["env"]["PERNO_HOME"]), (folder, "/data dir"))
        self.assertNotIn("shell", seen)
        self.assertEqual((result.ok, len(result.output.splitlines())), (True, hooks.OUTPUT_LINES))
        self.assertEqual(hooks.expand(["{python.__class__}", "{data_dir}/x"], {"{data_dir}": "/d"}), ["{python.__class__}", "/d/x"])

    def test_hook_output_keeps_its_column_alignment(self):
        from types import SimpleNamespace
        manifest = SimpleNamespace(python="python/bin/python3", hooks={"doctor": ["{python}"]}, env={})
        result = hooks.run_hook(manifest, "doctor", "/pkg", "/d",
                                run=lambda argv, **kw: SimpleNamespace(returncode=0, stdout="\n  OK  one\n  OK  two\n\n", stderr=""))
        self.assertEqual(result.output, "  OK  one\n  OK  two")


if __name__ == "__main__":
    unittest.main()
