"""Test helpers: real small packages and signed catalogs, served by a fake opener (no network, no product code runs)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import tarfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HOOKS = ("setup", "open", "stop", "backup", "doctor", "uninstall")


def keypair() -> tuple[Ed25519PrivateKey, str]:
    """A signing key and its public half in Base64 (as the hub stores it)."""
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key, base64.b64encode(public).decode()


def manifest(product_id: str, version: str, platform: str, **changes: object) -> dict:
    """A product.json as Beyond Sales writes it."""
    data = {"schema": 1, "id": product_id, "name": "Beyond Sales", "version": version, "platform": platform,
            "min_hub_version": "0.1.0", "data_dir_name": "Beyond Sales", "python": "python/bin/python3",
            "env": {"PERNO_HOME": "{data_dir}"},
            "hooks": {hook: ["{python}", "-m", "perno.cli.app", hook] for hook in HOOKS}}
    data.update(changes)
    return data


def package_bytes(product_id: str, version: str, platform: str, **changes: object) -> bytes:
    """A .tar.gz package with one top folder, product.json and an interpreter file."""
    top = f"{product_id}-{version}-{platform}"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        for name, content in ((f"{top}/product.json", json.dumps(manifest(product_id, version, platform, **changes)).encode()),
                              (f"{top}/python/bin/python3", b"#!/bin/sh\n")):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(content), 0o755
            bundle.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def release(version: str, packages: dict, min_hub: str = "0.1.0") -> dict:
    return {"version": version, "published": "2026-11-28", "min_hub_version": min_hub, "notes_url": "", "packages": packages}


def package_entry(url: str, data: bytes) -> dict:
    return {"url": url, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def catalog_bytes(releases: list, product_id: str = "beyond-sales") -> bytes:
    return json.dumps({"schema": 1, "generated": "2026-11-28T10:00:00Z", "products": {
        product_id: {"name": "Beyond Sales", "description": "B2B outreach", "releases": releases}}}).encode()


def sign(key: Ed25519PrivateKey, data: bytes) -> bytes:
    return base64.b64encode(key.sign(data))


class FakeWeb:
    """`urlopen` replacement serving bytes by URL (and counting requests)."""

    def __init__(self, files: dict[str, bytes]):
        self.files, self.requests = dict(files), []

    def __call__(self, url: str, timeout: float = 0) -> io.BytesIO:
        self.requests.append(url)
        if url not in self.files:
            raise OSError(f"404 {url}")
        return io.BytesIO(self.files[url])


class FakeHooks:
    """Records hook calls instead of running product code; `fail` makes chosen hooks fail for chosen versions."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.fail: set[tuple[str, str]] = set()  # (hook, version)

    def __call__(self, manifest, hook, package_dir, data_dir, *extra):
        from beyond_software.hooks import HookResult
        from beyond_software.versions import format_version
        version = format_version(manifest.version)
        self.calls.append((hook, version))
        if (hook, version) in self.fail:
            return HookResult(hook, 1, f"{hook} of {version} failed: ERROR: something broke")
        output = f"Database backup: {data_dir}/backup/x.sql" if hook == "backup" else f"{hook} ok"
        return HookResult(hook, 0, output)


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def hub_package_bytes(version: str, platform: str = "macos-arm64", **changes: object) -> bytes:
    """A Beyond Software package: hub.json, VERSION and an interpreter in one top folder."""
    top = f"beyond-software-{version}-{platform}"
    manifest = {"schema": 1, "id": "beyond-software", "version": version, "platform": platform, **changes}
    python = "python/python.exe" if platform == "windows-x64" else "python/bin/python3"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        for name, content in ((f"{top}/hub.json", json.dumps(manifest).encode()), (f"{top}/VERSION", f"{version}\n".encode()),
                              (f"{top}/{python}", b"#!/bin/sh\n")):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(content), 0o755
            bundle.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def catalog_with_hub(product_releases: list, hub_releases: list) -> bytes:
    """A catalog listing Beyond Sales and Beyond Software's own releases."""
    return json.dumps({"schema": 1, "generated": "2026-11-28T10:00:00Z", "products": {
        "beyond-sales": {"name": "Beyond Sales", "description": "B2B outreach", "releases": product_releases},
        "beyond-software": {"name": "Beyond Software", "description": "The hub", "releases": hub_releases}}}).encode()
