"""The product catalog: what can be installed, where the packages are, and the proof that the list is genuine.

`catalog.json` and `catalog.json.sig` are assets of the release tagged `catalog` in this repository (docs/CONTRACT.md).
The signature is Ed25519 over the exact bytes of `catalog.json`; the public key is built into the hub. A catalog with a
missing or wrong signature, an unknown schema, or a package that is not served over https is refused as a whole.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from beyond_software.versions import Version, parse_version

CATALOG_URL = "https://github.com/Beyond-Oraganization/Beyond-Software/releases/download/catalog/catalog.json"
# The public half of the catalog key (made 2026-11-28 with `python -m distribution.publish keygen` in beyond-sales; the
# private half exists only as the CATALOG_SIGNING_KEY secret of the release workflows). An empty key refuses every catalog.
PUBLIC_KEY = "MzmJgJ11n0p+1Bgvm9nwJv8Tmo16uY/fNkIwQkc3Ed0="
MAX_CATALOG_BYTES = 2 * 1024 * 1024
_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_SHA_RE = re.compile(r"[0-9a-f]{64}")


class CatalogError(Exception):
    """The catalog could not be fetched, verified or understood (a message for the user)."""


@dataclass(frozen=True)
class Package:
    """One product package for one platform."""
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Release:
    """One version of a product, with a package per platform."""
    version: Version
    published: str
    min_hub_version: Version
    notes_url: str
    packages: Mapping[str, Package]


@dataclass(frozen=True)
class Product:
    """A product the hub can install, newest release first."""
    id: str
    name: str
    description: str
    releases: tuple[Release, ...]


@dataclass(frozen=True)
class Catalog:
    """All products in a verified catalog."""
    generated: str
    products: Mapping[str, Product]


def verify_signature(data: bytes, signature: bytes, public_key: str) -> None:
    """Raises `CatalogError` unless `signature` (Base64 text) is a valid Ed25519 signature of `data` under `public_key`."""
    if not public_key:
        raise CatalogError("This hub has no catalog key built in, so it cannot trust any catalog.")
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True))
        key.verify(base64.b64decode(signature.strip(), validate=True), data)
    except (InvalidSignature, ValueError, binascii.Error) as exc:
        raise CatalogError("The product catalog's signature is not valid; nothing was installed.") from exc


def _text(entry: Mapping[str, Any], key: str, default: str | None = None) -> str:
    value = entry.get(key, default)
    if not isinstance(value, str):
        raise CatalogError(f"The catalog field {key!r} is missing or not text.")
    return value


def _package(entry: Any) -> Package:
    if not isinstance(entry, dict):
        raise CatalogError("A package entry in the catalog is not an object.")
    url, sha256, size = _text(entry, "url"), _text(entry, "sha256"), entry.get("size")
    if not url.startswith("https://"):
        raise CatalogError(f"A package is not served over https: {url[:80]}")
    if not _SHA_RE.fullmatch(sha256) or not isinstance(size, int) or size <= 0:
        raise CatalogError("A package in the catalog has no valid SHA-256 or size.")
    return Package(url, sha256, size)


def _release(entry: Any) -> Release:
    if not isinstance(entry, dict) or not isinstance(entry.get("packages"), dict):
        raise CatalogError("A release in the catalog has no packages.")
    try:
        version, minimum = parse_version(_text(entry, "version")), parse_version(_text(entry, "min_hub_version", "0.0.0"))
    except ValueError as exc:
        raise CatalogError(f"A release in the catalog has a bad version: {exc}") from exc
    packages = {str(platform): _package(item) for platform, item in entry["packages"].items()}
    return Release(version, _text(entry, "published", ""), minimum, _text(entry, "notes_url", ""), packages)


def parse(data: bytes) -> Catalog:
    """A verified catalog's bytes as objects (`CatalogError` for anything outside docs/CONTRACT.md)."""
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CatalogError("The product catalog is not valid JSON.") from exc
    if not isinstance(raw, dict) or raw.get("schema") != 1 or not isinstance(raw.get("products"), dict):
        raise CatalogError("The product catalog has an unknown format; update Beyond Software.")
    products = {}
    for product_id, entry in raw["products"].items():
        if not _ID_RE.fullmatch(product_id) or not isinstance(entry, dict) or not isinstance(entry.get("releases"), list):
            raise CatalogError(f"The catalog entry {str(product_id)[:40]!r} is not a valid product.")
        releases = tuple(sorted((_release(item) for item in entry["releases"]), key=lambda r: r.version, reverse=True))
        products[product_id] = Product(product_id, _text(entry, "name", product_id), _text(entry, "description", ""), releases)
    return Catalog(str(raw.get("generated", "")), products)


def _download(url: str, opener: Callable, limit: int) -> bytes:
    try:
        with opener(url, timeout=30) as response:
            data = response.read(limit + 1)
    except OSError as exc:
        raise CatalogError(f"Could not reach the product catalog: {exc}") from exc
    if len(data) > limit:
        raise CatalogError("The product catalog is larger than expected; it was not read.")
    return bytes(data)


def fetch(url: str = CATALOG_URL, public_key: str | None = None,
          opener: Callable = urllib.request.urlopen) -> Catalog:
    """Downloads `catalog.json` and its `.sig`, checks the signature, then parses. Sends nothing about the user, and
    without a built-in key it does not even ask (nothing it fetched could be trusted)."""
    key = PUBLIC_KEY if public_key is None else public_key
    if not key:
        raise CatalogError("This hub has no catalog key built in, so it cannot trust any catalog.")
    data = _download(url, opener, MAX_CATALOG_BYTES)
    signature = _download(url + ".sig", opener, 4096)
    verify_signature(data, signature, key)
    return parse(data)


def pick_release(product: Product, platform: str, hub_version: Version) -> Release | None:
    """The newest release with a package for this platform that this hub version can install, or None."""
    return next((release for release in product.releases
                 if platform in release.packages and release.min_hub_version <= hub_version), None)
