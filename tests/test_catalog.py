"""The catalog: signature first, then a strict reading, then picking the release for this computer and hub."""

from __future__ import annotations

import json
import os
import unittest

from beyond_software import catalog, platforms
from beyond_software.catalog import CatalogError
from beyond_software.versions import format_version, parse_version
from tests.helpers import FakeWeb, catalog_bytes, keypair, package_entry, release, sign

URL = "https://github.com/x/releases/download/catalog/catalog.json"
PKG = "https://github.com/x/releases/download/beyond-sales-v1.0.0/beyond-sales-1.0.0-macos-arm64.tar.gz"


class SignatureTests(unittest.TestCase):
    def setUp(self):
        self.key, self.public = keypair()
        self.data = catalog_bytes([release("1.0.0", {"macos-arm64": package_entry(PKG, b"pkg")})])

    def fetch(self, data=None, signature=None, public=None):
        data = self.data if data is None else data
        web = FakeWeb({URL: data, URL + ".sig": sign(self.key, self.data) if signature is None else signature})
        return catalog.fetch(URL, public_key=self.public if public is None else public, opener=web)

    def test_a_signed_catalog_is_read(self):
        found = self.fetch()
        self.assertEqual(list(found.products), ["beyond-sales"])
        self.assertEqual(found.products["beyond-sales"].releases[0].packages["macos-arm64"].size, 3)

    def test_a_changed_byte_a_wrong_key_or_no_key_refuse_everything(self):
        with self.assertRaisesRegex(CatalogError, "signature is not valid"):
            self.fetch(data=self.data.replace(b"1.0.0", b"9.0.0"))
        with self.assertRaisesRegex(CatalogError, "signature is not valid"):
            self.fetch(public=keypair()[1])
        with self.assertRaisesRegex(CatalogError, "signature is not valid"):
            self.fetch(signature=b"not base64 at all!")
        with self.assertRaisesRegex(CatalogError, "no catalog key"):
            self.fetch(public="")

    def test_the_built_in_key_is_a_real_key_that_refuses_other_signers(self):
        import base64
        self.assertEqual(len(base64.b64decode(catalog.PUBLIC_KEY, validate=True)), 32)  # Ed25519 public key
        web = FakeWeb({URL: self.data, URL + ".sig": sign(self.key, self.data)})  # signed by a test key, not ours
        with self.assertRaisesRegex(CatalogError, "signature is not valid"):
            catalog.fetch(URL, opener=web)

    def test_without_a_key_nothing_is_trusted_or_even_fetched(self):
        web = FakeWeb({URL: self.data, URL + ".sig": sign(self.key, self.data)})
        with self.assertRaisesRegex(CatalogError, "no catalog key"):
            catalog.fetch(URL, public_key="", opener=web)
        self.assertEqual(web.requests, [])

    def test_an_unreachable_or_oversized_catalog_is_a_clear_error(self):
        with self.assertRaisesRegex(CatalogError, "Could not reach"):
            catalog.fetch(URL, public_key=self.public, opener=FakeWeb({}))
        huge = b" " * (catalog.MAX_CATALOG_BYTES + 1)
        with self.assertRaisesRegex(CatalogError, "larger than expected"):
            catalog.fetch(URL, public_key=self.public, opener=FakeWeb({URL: huge, URL + ".sig": b""}))


class ParseTests(unittest.TestCase):
    def test_anything_outside_the_contract_is_refused(self):
        good = release("1.0.0", {"macos-arm64": package_entry(PKG, b"pkg")})
        cases = {
            "unknown format": json.dumps({"schema": 2, "products": {}}).encode(),
            "not valid JSON": b"{",
            "not served over https": catalog_bytes([release("1.0.0", {"macos-arm64": {**good["packages"]["macos-arm64"], "url": "http://x"}})]),
            "no valid SHA-256": catalog_bytes([release("1.0.0", {"macos-arm64": {**good["packages"]["macos-arm64"], "sha256": "abc"}})]),
            "bad version": catalog_bytes([{**good, "version": "1.0"}]),
            "not a valid product": catalog_bytes([good], product_id="Bad Id"),
        }
        for message, data in cases.items():
            with self.subTest(message), self.assertRaisesRegex(CatalogError, message):
                catalog.parse(data)

    def test_releases_are_newest_first_by_number_not_by_text(self):
        data = catalog_bytes([release(v, {"macos-arm64": package_entry(PKG, b"p")}) for v in ("1.9.0", "1.10.0", "1.2.0")])
        versions = [format_version(r.version) for r in catalog.parse(data).products["beyond-sales"].releases]
        self.assertEqual(versions, ["1.10.0", "1.9.0", "1.2.0"])


class PickTests(unittest.TestCase):
    def test_the_newest_release_this_computer_and_hub_can_install(self):
        mac = {"macos-arm64": package_entry(PKG, b"p")}
        both = {**mac, "windows-x64": package_entry(PKG.replace("macos-arm64.tar.gz", "windows-x64.zip"), b"w")}
        product = catalog.parse(catalog_bytes([release("3.0.0", both, min_hub="2.0.0"), release("2.0.0", mac),
                                               release("1.0.0", both)])).products["beyond-sales"]
        hub = parse_version("1.0.0")
        self.assertEqual(format_version(catalog.pick_release(product, "macos-arm64", hub).version), "2.0.0")
        self.assertEqual(format_version(catalog.pick_release(product, "windows-x64", hub).version), "1.0.0")
        self.assertEqual(format_version(catalog.pick_release(product, "macos-arm64", parse_version("2.0.0")).version), "3.0.0")
        self.assertIsNone(catalog.pick_release(product, "linux-x64", hub))


class PlatformTests(unittest.TestCase):
    def test_only_apple_silicon_and_64_bit_windows_have_packages(self):
        self.assertEqual(platforms.current_platform("darwin", "arm64"), "macos-arm64")
        self.assertEqual(platforms.current_platform("win32", "AMD64"), "windows-x64")
        self.assertIsNone(platforms.current_platform("darwin", "x86_64"))  # Intel Mac
        self.assertIsNone(platforms.current_platform("linux", "x86_64"))

    def test_folders_follow_the_system_and_the_override(self):
        self.assertEqual(platforms.default_folders("darwin", {}, "/Users/ala").root,
                         os.path.join("/Users/ala", "Library", "Application Support", "Beyond Software"))
        win = platforms.default_folders("win32", {"LOCALAPPDATA": "L"}, "h").root
        self.assertTrue(win.endswith("Beyond Software") and "Programs" in win)
        self.assertEqual(platforms.default_folders("darwin", {"BEYOND_SOFTWARE_HOME": "/tmp/hub"}, "h").root,
                         os.path.abspath("/tmp/hub"))
        self.assertEqual(platforms.product_data_dir("Beyond Sales", "darwin", {}, "/Users/ala"),
                         os.path.join("/Users/ala", "Library", "Application Support", "Beyond Sales"))

    def test_versions(self):
        self.assertLess(parse_version("1.9.0"), parse_version("1.10.0"))
        for bad in ("1.0", "v1.0.0", "1.0.0-beta", ""):
            with self.subTest(bad), self.assertRaises(ValueError):
                parse_version(bad)


if __name__ == "__main__":
    unittest.main()
