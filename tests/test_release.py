"""The release tooling's rules, checked without building anything (the real build runs in release.yml)."""

from __future__ import annotations

import json
import os
import struct
import tempfile
import unittest
from datetime import UTC, datetime

from beyond_software import catalog, selfupdate
from beyond_software.versions import parse_version
from release import build, publish
from release.icon import make_icons as icons
from tests.helpers import keypair

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


class PayloadTests(unittest.TestCase):
    def test_the_pth_line_reaches_the_hub_code(self):
        for windows in (False, True):
            site = build.site_packages("/pkg", windows)
            self.assertEqual(os.path.normpath(os.path.join(site, build.pth_line(windows))),
                             os.path.normpath(os.path.join("/pkg", "app", "src")))

    def test_a_built_payload_passes_the_running_hubs_own_check(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "hub.json"), "w", encoding="utf-8") as handle:
                json.dump(build.hub_manifest("0.2.0", "macos-arm64"), handle)
            os.makedirs(os.path.join(folder, "python", "bin"))
            open(os.path.join(folder, "python", "bin", "python3"), "w").close()
            selfupdate.check_hub_folder(folder, parse_version("0.2.0"), "macos-arm64")  # raises if they disagree

    def test_the_pinned_python_matches_the_platforms(self):
        for platform in build.PLATFORMS:
            source = build.python_source(platform)
            self.assertRegex(source["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(source["url"].startswith("https://github.com/astral-sh/python-build-standalone/"))


class LauncherAndInstallerTests(unittest.TestCase):
    def test_the_launcher_never_lets_python_write_into_the_app(self):
        source = read("release", "launcher.c")
        self.assertIn('L"\\"%ls\\" -I -B -m beyond_software %ls"', source)  # Windows
        self.assertIn('child[2] = "-B";', source)  # macOS
        self.assertIn("current.txt", source)

    def test_the_installer_names_the_version_the_launcher_reads_and_removes_products_first(self):
        script = read("release", "windows", "beyond-software.iss")
        self.assertIn("{app}\\hub\\current.txt", script)
        self.assertIn("-I -B -m beyond_software uninstall-all", script)
        self.assertIn("PrivilegesRequired=lowest", script)
        self.assertIn("{localappdata}\\Programs\\Beyond Software", script)  # where platforms.default_folders looks

    def test_the_app_bundle_runs_the_launcher_without_a_dock_icon(self):
        plist = read("release", "macos", "Info.plist")
        self.assertIn("<key>CFBundleExecutable</key><string>beyond-software</string>", plist)
        self.assertIn("@VERSION@", plist)
        self.assertIn("<key>LSUIElement</key><true/>", plist)


class PublishTests(unittest.TestCase):
    def test_only_the_update_archives_go_into_the_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for name in ("beyond-software-0.2.0-macos-arm64.tar.gz", "beyond-software-0.2.0-windows-x64.zip",
                         "Beyond Software.dmg", "Beyond Software Setup.exe"):
                paths.append(os.path.join(folder, name))
                with open(paths[-1], "wb") as handle:
                    handle.write(name.encode())
            packages = publish.update_packages(paths, "0.2.0")
        self.assertEqual(sorted(packages), ["macos-arm64", "windows-x64"])
        self.assertTrue(packages["windows-x64"]["url"].endswith("/hub-v0.2.0/beyond-software-0.2.0-windows-x64.zip"))

    def test_the_signed_catalog_is_one_the_hub_accepts(self):
        private_key, public = keypair()
        from cryptography.hazmat.primitives import serialization
        raw = private_key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        import base64
        merged = publish.merge(None, "0.2.0", {"macos-arm64": {"url": "https://github.com/x/a.tar.gz", "sha256": "a" * 64, "size": 1}},
                               datetime(2026, 11, 28, tzinfo=UTC))
        data = (json.dumps(merged, indent=2) + "\n").encode()
        signature = publish.sign(data, base64.b64encode(raw).decode())
        catalog.verify_signature(data, signature.encode(), public)
        found = catalog.parse(data)
        self.assertEqual(selfupdate.available(found, "macos-arm64", parse_version("0.1.0")).version, (0, 2, 0))
        again = publish.merge(merged, "0.2.0", {}, datetime(2026, 11, 29, tzinfo=UTC))
        self.assertEqual(len(again["products"]["beyond-software"]["releases"]), 1)

    def test_the_hub_release_is_the_one_github_shows_as_latest(self):
        import base64
        import subprocess

        from cryptography.hazmat.primitives import serialization
        private_key, _ = keypair()
        raw = private_key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        calls = []

        def fake_run(argv, **_):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 1 if argv[1:3] == ["release", "download"] else 0, "", "")

        publish.publish([], "0.2.0", base64.b64encode(raw).decode(), run=fake_run)
        create = next(argv for argv in calls if argv[1:4] == ["release", "create", "hub-v0.2.0"])
        self.assertIn("--latest", create)
        self.assertNotIn("--latest=false", create)


if __name__ == "__main__":
    unittest.main()


class AddProductTests(unittest.TestCase):
    def test_package_entries_come_from_the_uploaded_assets(self):
        from release import add_product
        assets = [{"name": "beyond-sales-0.1.0-macos-arm64.tar.gz", "size": 5, "digest": "sha256:" + "a" * 64},
                  {"name": "beyond-sales-0.1.0-windows-x64.zip", "size": 6, "digest": "sha256:" + "b" * 64},
                  {"name": "beyond-sales-0.0.9-windows-x64.zip", "size": 7, "digest": "sha256:" + "c" * 64},
                  {"name": "notes.txt", "size": 1, "digest": "sha256:" + "d" * 64}]
        packages = add_product.packages_from_assets("beyond-sales", "0.1.0", assets)
        self.assertEqual(sorted(packages), ["macos-arm64", "windows-x64"])
        self.assertEqual(packages["windows-x64"]["sha256"], "b" * 64)
        merged = add_product.merge({"schema": 1, "products": {"beyond-software": {"releases": []}}}, "beyond-sales", "0.1.0",
                                   packages, datetime(2026, 11, 28, tzinfo=UTC))
        found = catalog.parse(json.dumps(merged).encode())
        self.assertEqual(sorted(found.products), ["beyond-sales", "beyond-software"])  # the hub's entry stays
        self.assertEqual(catalog.pick_release(found.products["beyond-sales"], "windows-x64", parse_version("0.1.0")).version,
                         (0, 1, 0))

    def test_beyond_work_is_listed_and_offered_in_the_catalog_workflow(self):
        from release import add_product

        merged = add_product.merge(None, "beyond-work", "0.1.0", {}, datetime(2026, 12, 4, tzinfo=UTC))
        self.assertEqual(merged["products"]["beyond-work"]["name"], "Beyond Work")
        choices = ", ".join(sorted(add_product.PRODUCTS))
        self.assertIn(f"options: [{choices}]", read(".github", "workflows", "catalog.yml"))


class IconTests(unittest.TestCase):
    def test_every_build_uses_the_icon_made_from_the_svg(self):
        self.assertIn("<key>CFBundleIconFile</key><string>BeyondSoftware</string>", read("release", "macos", "Info.plist"))
        self.assertIn("BeyondSoftware.icns", read("release", "build.py"))
        self.assertIn("SetupIconFile=..\\icon\\beyond-software.ico", read("release", "windows", "beyond-software.iss"))
        self.assertIn('1 ICON "release/icon/beyond-software.ico"', read("release", "windows", "launcher.rc"))
        self.assertIn("dist/windows/launcher.res", read(".github", "workflows", "release.yml"))
        self.assertIn('href="/assets/icon.svg"', read("src", "beyond_software", "web", "assets", "index.html"))
        for name in ("BeyondSoftware.icns", "beyond-software.ico"):
            self.assertTrue(os.path.getsize(os.path.join(ROOT, "release", "icon", name)) > 1000)

    def test_the_favicon_is_the_same_drawing(self):
        # icons.py copies it; a changed SVG without a new run would leave the app and the window different
        self.assertEqual(read("release", "icon", "beyond-software.svg"),
                         read("src", "beyond_software", "web", "assets", "icon.svg"))

    def test_the_ico_lists_each_png_at_its_offset(self):
        data = icons.ico_bytes({16: b"\x89PNG-a", 256: b"\x89PNG-bb"})
        self.assertEqual(struct.unpack("<HHH", data[:6]), (0, 1, 2))
        first = struct.unpack("<BBBBHHII", data[6:22])
        second = struct.unpack("<BBBBHHII", data[22:38])
        self.assertEqual((first[0], first[6], data[first[7]:first[7] + first[6]]), (16, 6, b"\x89PNG-a"))
        self.assertEqual((second[0], data[second[7]:second[7] + second[6]]), (0, b"\x89PNG-bb"))  # 0 = 256 px

    def test_the_tile_cut_leaves_corners_clear_and_the_middle_whole(self):
        self.assertEqual(icons.coverage(10, 10, 1.0), 0.0)
        self.assertEqual(icons.coverage(512, 512, 1.0), 1.0)
        self.assertEqual(icons.coverage(130, 130, 1.0), 0.0)  # outside the rounded corner
        self.assertEqual(icons.coverage(512, 100.5, 1.0), 0.5)  # the straight edge is soft


class MacInstallTests(unittest.TestCase):
    def test_the_install_command_checks_the_download_and_needs_no_administrator(self):
        script = read("release", "macos", "install.sh")
        self.assertIn('[ "$expected" != "$actual" ]', script)  # refuses a download that does not match SHA256SUMS
        self.assertIn('DMG="Beyond.Software.dmg"', script)  # GitHub's name for "Beyond Software.dmg"
        self.assertNotIn("sudo", script)
        self.assertNotIn("releases/latest", script)  # GitHub caches "latest", and a product release could take it
        self.assertIn('HUB_TAG="hub-v', script)

    def test_the_release_publishes_the_install_command_and_its_checksums(self):
        workflow = read(".github", "workflows", "release.yml")
        self.assertIn('s/^HUB_TAG=.*/HUB_TAG=\\"hub-v$version\\"/', workflow)  # the command names this release
        self.assertIn("gh release upload catalog dist/install.sh", workflow)  # and is read from the fixed release
        self.assertIn("sha256sum -- * > SHA256SUMS", workflow)
        self.assertIn("xcrun notarytool submit", workflow)  # with the Developer ID secrets the app is notarized
