"""Which package fits this computer, and where the hub and the products keep their files."""

from __future__ import annotations

import os
import platform as _platform
import sys
from collections.abc import Mapping
from dataclasses import dataclass

HUB_FOLDER = "Beyond Software"


def current_platform(system: str | None = None, machine: str | None = None) -> str | None:
    """`macos-arm64`, `windows-x64` or None (the hub then installs nothing). Intel Macs have no packages."""
    system = system or sys.platform
    machine = (machine or _platform.machine()).lower()
    if system == "darwin" and machine == "arm64":
        return "macos-arm64"
    if system == "win32" and machine in ("amd64", "x86_64"):
        return "windows-x64"
    return None


@dataclass(frozen=True)
class Folders:
    """The hub's folders: products and their versions, its own state, downloads and logs."""
    root: str

    @property
    def products(self) -> str:
        return os.path.join(self.root, "products")

    @property
    def downloads(self) -> str:
        return os.path.join(self.root, "downloads")

    @property
    def logs(self) -> str:
        return os.path.join(self.root, "logs")

    @property
    def hub(self) -> str:
        """The hub's own versions and `current.txt` (what the launcher starts)."""
        return os.path.join(self.root, "hub")

    @property
    def state(self) -> str:
        return os.path.join(self.root, "state.json")

    @property
    def lock(self) -> str:
        return os.path.join(self.root, "hub.lock")

    def product(self, product_id: str) -> str:
        return os.path.join(self.products, product_id)

    def version(self, product_id: str, version: str) -> str:
        return os.path.join(self.products, product_id, version)

    def current(self, product_id: str) -> str:
        return os.path.join(self.products, product_id, "current")


def user_data_root(system: str | None = None, environ: Mapping[str, str] | None = None,
                   home: str | None = None) -> str:
    """The system's per-user data folder: Application Support on macOS, LOCALAPPDATA on Windows."""
    system, environ, home = system or sys.platform, os.environ if environ is None else environ, home or os.path.expanduser("~")
    if system == "darwin":
        return os.path.join(home, "Library", "Application Support")
    if system == "win32":
        return environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    return environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")


def default_folders(system: str | None = None, environ: Mapping[str, str] | None = None,
                    home: str | None = None) -> Folders:
    """The hub's folders: `BEYOND_SOFTWARE_HOME` when set (tests, trials), else `<user data>/Beyond Software`
    (on Windows under `Programs`, next to where the installer puts the hub)."""
    environ = os.environ if environ is None else environ
    if environ.get("BEYOND_SOFTWARE_HOME"):
        return Folders(os.path.abspath(environ["BEYOND_SOFTWARE_HOME"]))
    root = user_data_root(system, environ, home)
    if (system or sys.platform) == "win32":
        return Folders(os.path.join(root, "Programs", HUB_FOLDER))
    return Folders(os.path.join(root, HUB_FOLDER))


def product_data_dir(data_dir_name: str, system: str | None = None, environ: Mapping[str, str] | None = None,
                     home: str | None = None) -> str:
    """A product's own data folder (`data_dir_name` from its product.json), the same one the product finds by itself."""
    return os.path.join(user_data_root(system, environ, home), data_dir_name)
