"""Publishing a Beyond Software release: the installers, the self-update archives and the hub's entry in the catalog.

    .venv/bin/python -m release.publish dist/* --version 0.1.0 [--dry-run]

Creates the release `hub-v<version>` in this repository, marked latest (so the Releases page shows the hub to
visitors; product releases are never marked latest),
uploads the files, puts the self-update archives into `catalog.json` under the id
`beyond-software`, signs the catalog with `CATALOG_SIGNING_KEY` (the same key as the products) and replaces
`catalog.json` and `catalog.json.sig` in the `catalog` release. Talks to GitHub through `gh` (GH_TOKEN in CI).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO = "Beyond-Oraganization/Beyond-Software"
HUB_ID = "beyond-software"
UPDATE_SUFFIXES = {"-macos-arm64.tar.gz": "macos-arm64", "-windows-x64.zip": "windows-x64"}


def tag(version: str) -> str:
    return f"hub-v{version}"


def update_packages(paths: list[str], version: str) -> dict:
    """The self-update archives among the files, as catalog package entries by platform."""
    packages = {}
    for path in paths:
        name = os.path.basename(path)
        platform = next((value for suffix, value in UPDATE_SUFFIXES.items() if name == f"{HUB_ID}-{version}{suffix}"), None)
        if platform:
            with open(path, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            packages[platform] = {"url": f"https://github.com/{REPO}/releases/download/{tag(version)}/{name}",
                                  "sha256": digest, "size": os.path.getsize(path)}
    return packages


def merge(catalog: dict | None, version: str, packages: dict, now: datetime) -> dict:
    """The catalog with this hub version first (the same version replaces itself)."""
    result = json.loads(json.dumps(catalog or {"schema": 1, "products": {}}))
    entry = result.setdefault("products", {}).setdefault(HUB_ID, {"name": "Beyond Software", "description": "The hub",
                                                                  "releases": []})
    release = {"version": version, "published": now.date().isoformat(), "min_hub_version": "0.0.0",
               "notes_url": f"https://github.com/{REPO}/releases/tag/{tag(version)}", "packages": packages}
    entry["releases"] = [release] + [old for old in entry.get("releases", []) if old.get("version") != version]
    result["schema"], result["generated"] = 1, now.strftime("%Y-%m-%dT%H:%M:%SZ")
    return result


def sign(data: bytes, private_b64: str) -> str:
    """Ed25519 signature of the exact bytes, Base64."""
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_b64, validate=True))
    return base64.b64encode(key.sign(data)).decode()


def _gh(run: Callable, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run(["gh", *args], capture_output=True, text=True, check=check)


def publish(paths: list[str], version: str, key: str, run: Callable = subprocess.run, dry_run: bool = False) -> dict:
    """The release with its files, then the signed catalog. Returns the catalog."""
    with tempfile.TemporaryDirectory() as tmp:
        done = _gh(run, "release", "download", "catalog", "--repo", REPO, "--pattern", "catalog.json", "--dir", tmp, check=False)
        current = None
        if done.returncode == 0 and os.path.exists(os.path.join(tmp, "catalog.json")):
            with open(os.path.join(tmp, "catalog.json"), encoding="utf-8") as handle:
                current = json.load(handle)
        catalog = merge(current, version, update_packages(paths, version), datetime.now(UTC))
        data = (json.dumps(catalog, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        signature = sign(data, key)
        if dry_run:
            return catalog
        catalog_path, signature_path = os.path.join(tmp, "catalog.json"), os.path.join(tmp, "catalog.json.sig")
        with open(catalog_path, "wb") as handle:
            handle.write(data)
        with open(signature_path, "w", encoding="ascii") as handle:
            handle.write(signature + "\n")
        _gh(run, "release", "create", tag(version), *paths, "--repo", REPO, "--latest",
            "--title", f"Beyond Software {version}", "--notes", f"Beyond Software {version}: installers and self-update.")
        if _gh(run, "release", "view", "catalog", "--repo", REPO, check=False).returncode != 0:
            _gh(run, "release", "create", "catalog", "--repo", REPO, "--latest=false", "--title", "Catalog",
                "--notes", "The signed product catalog read by the Beyond Software hub.")
        _gh(run, "release", "upload", "catalog", catalog_path, signature_path, "--repo", REPO, "--clobber")
    return catalog


def main(argv: list | None = None) -> int:
    """Command line."""
    parser = argparse.ArgumentParser(prog="python -m release.publish", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--version", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    key = os.environ.get("CATALOG_SIGNING_KEY", "")
    if not key:
        print("ERROR: CATALOG_SIGNING_KEY is not set.", file=sys.stderr)
        return 1
    try:
        catalog = publish(args.files, args.version, key, dry_run=args.dry_run)
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(catalog["products"][HUB_ID]["releases"][0], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
