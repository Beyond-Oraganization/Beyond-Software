"""Installing, updating, rolling back and removing products (docs/CONTRACT.md, "Update and rollback").

Each version of a product lives in its own folder, `products/<id>/<version>/`, and `products/<id>/current` points at the
one in use. An update never touches the running version's files: the new version is unpacked next to it, and if its
`setup` fails, `current` goes back and the old version is set up and opened again. A product's data folder is deleted
only by `uninstall(..., delete_data=True)`, which the interface asks for separately.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field

from beyond_software import __version__, catalog, hooks, packages, platforms, selfupdate, state
from beyond_software.catalog import Catalog, CatalogError, Product, Release
from beyond_software.hooks import HookResult
from beyond_software.packages import Manifest, PackageError
from beyond_software.versions import Version, format_version, parse_version

KEEP_VERSIONS = 2


class HubError(Exception):
    """An operation did not go through (a message for the user, with the product's own output where it helps)."""


@dataclass
class HubDeps:
    """What the hub talks to; tests replace each part."""
    folders: platforms.Folders = field(default_factory=platforms.default_folders)
    platform: str | None = field(default_factory=platforms.current_platform)
    hub_version: Version = field(default_factory=lambda: parse_version(__version__))
    fetch_catalog: Callable[[], Catalog] = catalog.fetch
    download: Callable = packages.download
    run_hook: Callable[..., HookResult] = hooks.run_hook
    data_dir: Callable[[str], str] = platforms.product_data_dir
    point_current: Callable[[str, str], None] = state.point_current
    report: Callable[[str, int, int], None] = field(default=lambda phase, done, total: None)  # phase, bytes done, total


@dataclass(frozen=True)
class Offer:
    """A product as the interface shows it: installed version, newest installable release, and whether to update."""
    product: Product
    release: Release | None
    installed: str | None

    @property
    def update_available(self) -> bool:
        return bool(self.installed and self.release and self.release.version > parse_version(self.installed))


class Hub:
    """The hub's operations. Each one takes the operation lock and saves `state.json` when it is done."""

    def __init__(self, deps: HubDeps | None = None):
        self.d = deps or HubDeps()
        self.folders = self.d.folders

    # ---- reading -------------------------------------------------------------------------------------------------

    def saved_state(self) -> state.State:
        """What `state.json` says is installed."""
        return state.load_state(self.folders.state)

    def offers(self) -> list[Offer]:
        """Every product in the catalog, with what is installed (`CatalogError` when the catalog cannot be trusted)."""
        return self.offers_from(self.d.fetch_catalog())

    def offers_from(self, found: Catalog) -> list[Offer]:
        """The offers of an already fetched catalog (the window reads the hub update from the same fetch)."""
        current = self.saved_state()
        return [Offer(product, self._release(product), current.products[pid].version if pid in current.products else None)
                for pid, product in sorted(found.products.items()) if pid != selfupdate.HUB_ID]

    def hub_update(self) -> Release | None:
        """A newer Beyond Software for this computer, or None (`CatalogError` when the catalog cannot be trusted)."""
        return selfupdate.available(self.d.fetch_catalog(), self.d.platform, self.d.hub_version)

    def update_self(self) -> str:
        """Installs the newer Beyond Software next to this one; it starts with the next launch."""
        with state.OperationLock(self.folders.lock):
            release = self.hub_update()
            if release is None or not self.d.platform:
                return f"Beyond Software {format_version(self.d.hub_version)} is up to date."
            self.d.report("download", 0, release.packages[self.d.platform].size)
            version = selfupdate.apply(release, self.folders, self.d.platform, self.d.hub_version, self.d.download,
                                       progress=lambda done, total: self.d.report("download", done, total))
            return f"Beyond Software is updated to {version}. Close this window and open Beyond Software again."

    def uninstall_all(self, *, delete_data: bool = False) -> tuple[list[str], list[str]]:
        """Removes every installed product (the Windows uninstaller runs this first). Returns (done, failed) messages."""
        done, failed = [], []
        for product_id in sorted(self.saved_state().products):
            try:
                done.append(self.uninstall(product_id, delete_data=delete_data))
            except (HubError, PackageError, OSError) as exc:
                failed.append(f"{product_id}: {exc}")
        return done, failed

    def _release(self, product: Product) -> Release | None:
        return catalog.pick_release(product, self.d.platform, self.d.hub_version) if self.d.platform else None

    def _manifest(self, product_id: str, version: str) -> Manifest:
        return packages.read_manifest(self._package_dir(product_id, version), product_id, parse_version(version),
                                      str(self.d.platform))

    def _package_dir(self, product_id: str, version: str) -> str:
        folder = self.folders.version(product_id, version)
        tops = os.listdir(folder) if os.path.isdir(folder) else []
        if len(tops) != 1:
            raise HubError(f"{product_id} {version} is not unpacked correctly; reinstall it.")
        return os.path.join(folder, tops[0])

    def _hook(self, manifest: Manifest, version: str, hook: str, *extra: str) -> HookResult:
        self.d.report(hook, 0, 0)
        return self.d.run_hook(manifest, hook, self._package_dir(manifest.id, version),
                               self.d.data_dir(manifest.data_dir_name), *extra)

    # ---- getting a version onto the disk -------------------------------------------------------------------------

    def _fetch_version(self, product_id: str) -> tuple[Product, Release, str]:
        if not self.d.platform:
            raise HubError("There are no Beyond packages for this computer (Apple silicon Macs and 64-bit Windows only).")
        try:
            if product_id == selfupdate.HUB_ID:
                raise KeyError(product_id)  # the hub updates itself through update_self, never as a product
            product = self.d.fetch_catalog().products[product_id]
        except KeyError:
            raise HubError(f"{product_id} is not in the product catalog.") from None
        release = self._release(product)
        if release is None:
            raise HubError(f"{product.name} has no version for this computer or this Beyond Software; update the hub.")
        version = format_version(release.version)
        self._unpack(product_id, version, release)
        return product, release, version

    def _unpack(self, product_id: str, version: str, release: Release) -> None:
        target = self.folders.version(product_id, version)
        if os.path.isdir(target):
            return  # already on the disk (an earlier attempt); its manifest is checked again below
        package = release.packages[str(self.d.platform)]
        with tempfile.TemporaryDirectory(dir=self._ensure(self.folders.downloads)) as tmp:
            self.d.report("download", 0, package.size)
            archive = self.d.download(package, tmp, progress=lambda done, total: self.d.report("download", done, total))
            self.d.report("unpack", 0, 0)
            staging = target + ".unpacking"
            packages.unpack(archive, staging)
            os.replace(staging, target)

    def _ensure(self, folder: str) -> str:
        os.makedirs(folder, exist_ok=True)
        return folder

    def _record(self, product_id: str, entry: state.Installed | None) -> None:
        current = self.saved_state()
        if entry is None:
            current.products.pop(product_id, None)
        else:
            current.products[product_id] = entry
        state.save_state(self.folders.state, current)

    # ---- operations ----------------------------------------------------------------------------------------------

    def install(self, product_id: str) -> str:
        """Installs the newest version, sets it up and opens it. A failed setup leaves nothing half-installed."""
        with state.OperationLock(self.folders.lock):
            if product_id in self.saved_state().products:
                raise HubError(f"{product_id} is already installed; use Update.")
            product, _, version = self._fetch_version(product_id)
            try:
                manifest = self._manifest(product_id, version)
            except PackageError:
                shutil.rmtree(self.folders.product(product_id), ignore_errors=True)  # nothing of it may stay
                raise
            self.d.point_current(self.folders.current(product_id), self.folders.version(product_id, version))
            result = self._hook(manifest, version, "setup")
            if not result.ok:
                shutil.rmtree(self.folders.product(product_id), ignore_errors=True)
                raise HubError(f"{product.name} could not be set up:\n{result.output}")
            self._record(product_id, state.Installed(version, [version], product.name, self.d.data_dir(manifest.data_dir_name)))
            self._hook(manifest, version, "open")
            return f"{product.name} {version} is installed."

    def update(self, product_id: str) -> str:
        """Updates to the newest version: stop and back up the old one, set up the new one, roll back if that fails."""
        with state.OperationLock(self.folders.lock):
            installed = self._installed(product_id)
            old = self._manifest(product_id, installed.version)
            product, _, version = self._fetch_version(product_id)
            if parse_version(version) <= parse_version(installed.version):
                return f"{product.name} {installed.version} is up to date."
            for hook in ("stop", "backup"):
                result = self._hook(old, installed.version, hook)
                if not result.ok:
                    raise HubError(f"{product.name} could not {hook} before the update; nothing changed:\n{result.output}")
            backup_note = result.output.strip().splitlines()[-1] if result.output.strip() else ""
            return self._switch(product, installed, old, version, backup_note)

    def _switch(self, product: Product, installed: state.Installed, old: Manifest, version: str, backup_note: str) -> str:
        new = self._manifest(product.id, version)
        self.d.point_current(self.folders.current(product.id), self.folders.version(product.id, version))
        result = self._hook(new, version, "setup")
        if not result.ok:
            self.d.point_current(self.folders.current(product.id), self.folders.version(product.id, installed.version))
            self._hook(old, installed.version, "setup")
            self._hook(old, installed.version, "open")
            installed.last_error = f"update to {version} failed: {result.output[-500:]}"
            self._record(product.id, installed)
            raise HubError(f"{product.name} {version} could not be set up, so {installed.version} is back. "
                           f"{backup_note}\n{result.output}")
        versions = [version] + [v for v in installed.versions if v != version]
        for stale in versions[KEEP_VERSIONS:]:
            shutil.rmtree(self.folders.version(product.id, stale), ignore_errors=True)
        self._record(product.id, state.Installed(version, versions[:KEEP_VERSIONS], product.name, installed.data_dir))
        self._hook(new, version, "open")
        return f"{product.name} is updated to {version}."

    def uninstall(self, product_id: str, *, delete_data: bool = False) -> str:
        """Runs the product's `uninstall` hook, then removes its program files; its data only with `delete_data`."""
        with state.OperationLock(self.folders.lock):
            installed = self._installed(product_id)
            manifest = self._manifest(product_id, installed.version)
            result = self._hook(manifest, installed.version, "uninstall")
            if not result.ok:
                raise HubError(f"{installed.name or product_id} could not be removed cleanly; its files stay:\n{result.output}")
            shutil.rmtree(self.folders.product(product_id), ignore_errors=True)
            self._record(product_id, None)
            data_dir = self.d.data_dir(manifest.data_dir_name)
            if delete_data and os.path.isdir(data_dir):
                shutil.rmtree(data_dir)
                return f"{installed.name or product_id} and its data are removed."
            return f"{installed.name or product_id} is removed; its data stays in {data_dir}."

    def run(self, product_id: str, hook: str, *extra: str) -> HookResult:
        """Runs `open`, `doctor`, `stop` or `backup` of the installed version."""
        if hook not in ("open", "doctor", "stop", "backup"):
            raise HubError(f"{hook} is not something the hub runs on request.")
        installed = self._installed(product_id)
        return self._hook(self._manifest(product_id, installed.version), installed.version, hook, *extra)

    def _installed(self, product_id: str) -> state.Installed:
        found = self.saved_state().products.get(product_id)
        if found is None:
            raise HubError(f"{product_id} is not installed.")
        return found


__all__ = ["CatalogError", "Hub", "HubDeps", "HubError", "Offer", "PackageError"]
