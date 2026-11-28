"""A product package: download it with its size and SHA-256 checked, unpack it safely, and read its `product.json`.

Everything about a package is checked against the signed catalog and docs/CONTRACT.md before any of its code runs: the
bytes (SHA-256 and size), the archive's paths (nothing outside the target folder), and the manifest (same product,
version and platform as the catalog said, an interpreter inside the package, all six hooks as argument lists).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tarfile
import urllib.request
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from beyond_software.catalog import Package
from beyond_software.versions import Version, format_version, parse_version

HOOKS = ("setup", "open", "stop", "backup", "doctor", "uninstall")
CHUNK = 1 << 20
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}")


class PackageError(Exception):
    """A package could not be downloaded, unpacked or trusted (a message for the user)."""


@dataclass(frozen=True)
class Manifest:
    """`product.json` of an unpacked package (docs/CONTRACT.md)."""
    id: str
    name: str
    version: Version
    platform: str
    min_hub_version: Version
    data_dir_name: str
    python: str  # relative to the package folder, with forward slashes
    env: Mapping[str, str]
    hooks: Mapping[str, tuple[str, ...]]


def download(package: Package, folder: str, opener: Callable = urllib.request.urlopen,
             progress: Callable[[int, int], None] | None = None) -> str:
    """Downloads into `folder`, stopping at the first byte beyond the catalog's size; checks size and SHA-256."""
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, os.path.basename(package.url.split("?")[0]))
    partial, hasher, received = target + ".part", hashlib.sha256(), 0
    try:
        with opener(package.url, timeout=60) as response, open(partial, "wb") as out:
            while chunk := response.read(CHUNK):
                received += len(chunk)
                if received > package.size:
                    raise PackageError("The download is larger than the catalog says; it was stopped.")
                hasher.update(chunk)
                out.write(chunk)
                if progress:
                    progress(received, package.size)
        if received != package.size or hasher.hexdigest() != package.sha256:
            raise PackageError("The download does not match the catalog (size or SHA-256); it was deleted.")
        os.replace(partial, target)
        return target
    except OSError as exc:
        raise PackageError(f"Could not download the package: {exc}") from exc
    finally:
        if os.path.exists(partial):
            os.unlink(partial)


def _safe_member(name: str) -> bool:
    parts = name.replace("\\", "/").split("/")
    return bool(name) and not name.startswith(("/", "\\")) and ".." not in parts and ":" not in parts[0]


def unpack(archive: str, dest: str) -> str:
    """Unpacks into `dest` (a new folder) and returns the package's single top folder."""
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest)
    try:
        if archive.endswith(".zip"):
            with zipfile.ZipFile(archive) as bundle:
                if not all(_safe_member(name) for name in bundle.namelist()):
                    raise PackageError("The package contains a path outside its folder; it was not unpacked.")
                bundle.extractall(dest)  # noqa: S202 — every path was checked above
        else:
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(dest, filter="data")  # refuses paths outside dest, devices and odd permissions
    except (tarfile.TarError, zipfile.BadZipFile) as exc:
        raise PackageError(f"The package could not be unpacked safely: {exc}") from exc
    tops = os.listdir(dest)
    if len(tops) != 1 or not os.path.isdir(os.path.join(dest, tops[0])):
        raise PackageError("The package does not have exactly one top folder.")
    return os.path.join(dest, tops[0])


def _string_map(raw: object, field: str) -> dict[str, str]:
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        raise PackageError(f"product.json: {field} must map text to text.")
    return dict(raw)


def _hooks(raw: object) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw, dict) or set(raw) != set(HOOKS):
        raise PackageError(f"product.json: hooks must be exactly {', '.join(HOOKS)}.")
    hooks = {}
    for name, argv in raw.items():
        if not isinstance(argv, list) or not argv or not all(isinstance(part, str) for part in argv):
            raise PackageError(f"product.json: hook {name} must be a non-empty list of arguments.")
        hooks[name] = tuple(argv)
    return hooks


def _python(package_dir: str, relative: object) -> str:
    if not isinstance(relative, str) or not _safe_member(relative):
        raise PackageError("product.json: python must be a path inside the package.")
    if not os.path.isfile(os.path.join(package_dir, *relative.split("/"))):
        raise PackageError(f"product.json: the interpreter {relative} is missing from the package.")
    return relative


def read_manifest(package_dir: str, product_id: str, version: Version, platform: str) -> Manifest:
    """`product.json`, refused unless it is the product, version and platform the catalog promised."""
    try:
        with open(os.path.join(package_dir, "product.json"), encoding="utf-8") as handle:
            raw = json.load(handle)
        found_version, minimum = parse_version(str(raw.get("version"))), parse_version(str(raw.get("min_hub_version", "0.0.0")))
    except (OSError, ValueError, AttributeError) as exc:
        raise PackageError(f"The package has no readable product.json: {exc}") from exc
    if raw.get("schema") != 1:
        raise PackageError("product.json has an unknown format; update Beyond Software.")
    if (raw.get("id"), found_version, raw.get("platform")) != (product_id, version, platform):
        raise PackageError(f"The package is not {product_id} {format_version(version)} for {platform}.")
    data_dir_name = raw.get("data_dir_name")
    if not isinstance(data_dir_name, str) or not _NAME_RE.fullmatch(data_dir_name):
        raise PackageError("product.json: data_dir_name must be a plain folder name.")
    return Manifest(product_id, str(raw.get("name", product_id)), found_version, platform, minimum, data_dir_name,
                    _python(package_dir, raw.get("python")), _string_map(raw.get("env", {}), "env"), _hooks(raw.get("hooks")))
