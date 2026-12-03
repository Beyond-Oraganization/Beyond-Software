"""Adds a product release that is already uploaded to this repository to the signed catalog.

    .venv/bin/python -m release.add_product beyond-sales 0.1.0 [--dry-run]

The packages are the assets of the release `<product>-v<version>` here (named `<product>-<version>-<platform>.…`); their
size and SHA-256 come from GitHub's own digests of the uploaded files. The catalog is signed with `CATALOG_SIGNING_KEY`
and replaced in the `catalog` release. `.github/workflows/catalog.yml` runs this, so a product repository only uploads
its packages and needs no token for this repository.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime

from release.publish import REPO, sign

PRODUCTS = {
    "beyond-sales": ("Beyond Sales", "B2B outreach: companies, emails, replies and leads."),
    "beyond-work": ("Beyond Work", "Fills job application forms with your details; you check and send them."),
}
SUFFIXES = {"-macos-arm64.tar.gz": "macos-arm64", "-windows-x64.zip": "windows-x64"}
MIN_HUB_VERSION = "0.1.0"


def packages_from_assets(product: str, version: str, assets: list[dict]) -> dict:
    """Catalog package entries from the release's assets (only `<product>-<version>-<platform>` files with a digest)."""
    found = {}
    for asset in assets:
        name, digest = asset.get("name", ""), str(asset.get("digest") or "")
        platform = next((value for suffix, value in SUFFIXES.items() if name == f"{product}-{version}{suffix}"), None)
        if platform and digest.startswith("sha256:"):
            found[platform] = {"url": f"https://github.com/{REPO}/releases/download/{product}-v{version}/{name}",
                               "sha256": digest.removeprefix("sha256:"), "size": int(asset["size"])}
    return found


def merge(catalog: dict | None, product: str, version: str, packages: dict, now: datetime) -> dict:
    """The catalog with this product version first (the same version replaces itself)."""
    name, description = PRODUCTS[product]
    result = json.loads(json.dumps(catalog or {"schema": 1, "products": {}}))
    entry = result.setdefault("products", {}).setdefault(product, {"name": name, "description": description, "releases": []})
    release = {"version": version, "published": now.date().isoformat(), "min_hub_version": MIN_HUB_VERSION,
               "notes_url": f"https://github.com/{REPO}/releases/tag/{product}-v{version}", "packages": packages}
    entry["releases"] = [release] + [old for old in entry.get("releases", []) if old.get("version") != version]
    result["schema"], result["generated"] = 1, now.strftime("%Y-%m-%dT%H:%M:%SZ")
    return result


def _gh(run: Callable, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run(["gh", *args], capture_output=True, text=True, check=check)


def add(product: str, version: str, key: str, run: Callable = subprocess.run, dry_run: bool = False) -> dict:
    """Merges, signs and (unless `dry_run`) uploads the catalog. Returns it."""
    if product not in PRODUCTS:
        raise ValueError(f"unknown product {product!r}")
    assets = json.loads(_gh(run, "release", "view", f"{product}-v{version}", "--repo", REPO, "--json", "assets").stdout)["assets"]
    packages = packages_from_assets(product, version, assets)
    if not packages:
        raise ValueError(f"the release {product}-v{version} has no packages with digests")
    with tempfile.TemporaryDirectory() as tmp:
        done = _gh(run, "release", "download", "catalog", "--repo", REPO, "--pattern", "catalog.json", "--dir", tmp, check=False)
        current = None
        if done.returncode == 0 and os.path.exists(os.path.join(tmp, "catalog.json")):
            with open(os.path.join(tmp, "catalog.json"), encoding="utf-8") as handle:
                current = json.load(handle)
        catalog = merge(current, product, version, packages, datetime.now(UTC))
        data = (json.dumps(catalog, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        signature = sign(data, key)
        if dry_run:
            return catalog
        with open(os.path.join(tmp, "catalog.json"), "wb") as handle:
            handle.write(data)
        with open(os.path.join(tmp, "catalog.json.sig"), "w", encoding="ascii") as handle:
            handle.write(signature + "\n")
        _gh(run, "release", "upload", "catalog", os.path.join(tmp, "catalog.json"), os.path.join(tmp, "catalog.json.sig"),
            "--repo", REPO, "--clobber")
    return catalog


def main(argv: list | None = None) -> int:
    """Command line."""
    parser = argparse.ArgumentParser(prog="python -m release.add_product", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("product", choices=sorted(PRODUCTS))
    parser.add_argument("version")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    key = os.environ.get("CATALOG_SIGNING_KEY", "")
    if not key:
        print("ERROR: CATALOG_SIGNING_KEY is not set.", file=sys.stderr)
        return 1
    try:
        catalog = add(args.product, args.version, key, dry_run=args.dry_run)
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(catalog["products"][args.product]["releases"][0], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
