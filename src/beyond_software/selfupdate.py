"""Updating Beyond Software itself.

The hub's own releases are in the same signed catalog, under the id `beyond-software`, with one package per platform.
A hub package unpacks into `<hub folder>/hub/<version>/` (python/, app/, hub.json, VERSION); `hub/current.txt` names the
version the launcher starts. The running version is never touched: the new one is unpacked next to it, checked, and
`current.txt` is replaced atomically, so the next start uses it. The current and the previous version stay on the disk.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Callable

from beyond_software import packages
from beyond_software.catalog import Catalog, Release
from beyond_software.packages import PackageError
from beyond_software.platforms import Folders
from beyond_software.versions import Version, format_version, parse_version

HUB_ID = "beyond-software"


def available(found: Catalog, platform: str | None, running: Version) -> Release | None:
    """The newest hub release for this platform that is newer than the running hub, or None."""
    product = found.products.get(HUB_ID)
    if product is None or platform is None:
        return None
    return next((release for release in product.releases if platform in release.packages and release.version > running), None)


def python_of(folder: str, platform: str) -> str:
    """The interpreter of an unpacked hub version (relative to its folder)."""
    return os.path.join(folder, "python", "python.exe") if platform == "windows-x64" else os.path.join(folder, "python", "bin", "python3")


def check_hub_folder(folder: str, version: Version, platform: str) -> None:
    """`PackageError` unless the folder is the promised hub version for this platform, with its interpreter."""
    try:
        with open(os.path.join(folder, "hub.json"), encoding="utf-8") as handle:
            raw = json.load(handle)
        found = parse_version(str(raw.get("version")))
    except (OSError, ValueError, AttributeError) as exc:
        raise PackageError(f"The Beyond Software package has no readable hub.json: {exc}") from exc
    if (raw.get("schema"), raw.get("id"), found, raw.get("platform")) != (1, HUB_ID, version, platform):
        raise PackageError(f"The package is not Beyond Software {format_version(version)} for {platform}.")
    if not os.path.isfile(python_of(folder, platform)):
        raise PackageError("The Beyond Software package has no interpreter.")


def write_current(folders: Folders, version: str) -> None:
    """Points the launcher at a version (`hub/current.txt`, replaced atomically)."""
    os.makedirs(folders.hub, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folders.hub, prefix=".current-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(version + "\n")
    os.replace(tmp, os.path.join(folders.hub, "current.txt"))


def read_current(folders: Folders) -> str | None:
    """The version `current.txt` names, or None."""
    try:
        with open(os.path.join(folders.hub, "current.txt"), encoding="ascii") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def prune(folders: Folders, keep: set[str]) -> None:
    """Removes hub versions other than `keep` (the new one and the running one)."""
    if not os.path.isdir(folders.hub):
        return
    for name in os.listdir(folders.hub):
        path = os.path.join(folders.hub, name)
        if os.path.isdir(path) and name not in keep:
            shutil.rmtree(path, ignore_errors=True)


def apply(release: Release, folders: Folders, platform: str, running: Version, download: Callable,
          progress: Callable[[int, int], None] | None = None) -> str:
    """Downloads, checks and unpacks the new hub next to the running one, then points `current.txt` at it."""
    version = format_version(release.version)
    target = os.path.join(folders.hub, version)
    os.makedirs(folders.downloads, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folders.downloads) as tmp:
        archive = download(release.packages[platform], tmp, progress=progress)
        staging = target + ".unpacking"
        top = packages.unpack(archive, staging)
        check_hub_folder(top, release.version, platform)
        if os.path.isdir(target):
            shutil.rmtree(target)
        os.replace(top, target)
        shutil.rmtree(staging, ignore_errors=True)
    write_current(folders, version)
    prune(folders, {version, format_version(running)})
    return version
