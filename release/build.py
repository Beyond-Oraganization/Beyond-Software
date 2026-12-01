"""Builds Beyond Software for one platform: the hub payload, its update archive and (on a Mac) the app and the DMG.

    .venv/bin/python -m release.build --platform macos-arm64 [--cache DIR] [--out dist] [--sign "Developer ID …"]
    .venv/bin/python -m release.build --platform windows-x64     # then: iscc release/windows/beyond-software.iss

The payload `beyond-software-<version>-<platform>/` holds the hub's own Python (python-build-standalone from
release/sources.toml, checked by SHA-256) with its libraries from uv.lock (built wheels for the target, so it can be
built from another system), the hub's code from git (`app/src`, found through `beyond_software.pth`), `hub.json` and
`VERSION`. The same folder, archived, is what a running hub downloads to update itself.

- macOS: `Beyond Software.app` (the launcher compiled from release/launcher.c, the payload in Contents/Resources/hub,
  the icon from release/icon),
  signed ad hoc or with `--sign`, inside `Beyond Software.dmg` next to a link to /Applications.
- Windows: the payload and the launcher are left in `dist/windows/` for Inno Setup (built on Windows, see the .iss).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
import zipfile
from collections.abc import Callable

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASE = os.path.join(REPO, "release")
PLATFORMS = {"macos-arm64": ("aarch64-apple-darwin", False), "windows-x64": ("x86_64-pc-windows-msvc", True)}
APP_PATHS = ("src", "README.md", "docs/CONTRACT.md")
APP_NAME = "Beyond Software"


class BuildError(Exception):
    """The hub could not be built (a message for a person)."""


def version() -> str:
    """The hub version from pyproject.toml."""
    with open(os.path.join(REPO, "pyproject.toml"), "rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def python_source(platform: str) -> dict:
    with open(os.path.join(RELEASE, "sources.toml"), "rb") as handle:
        return dict(tomllib.load(handle)["python"][platform])


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(source: dict, cache: str, opener: Callable = urllib.request.urlopen) -> str:
    """The pinned archive from the cache or downloaded, always checked against its SHA-256."""
    os.makedirs(cache, exist_ok=True)
    target = os.path.join(cache, os.path.basename(source["url"]))
    if not os.path.exists(target):
        print(f"  downloading {source['url']}")
        partial = target + ".part"
        with opener(source["url"], timeout=120) as response, open(partial, "wb") as out:
            shutil.copyfileobj(response, out, 1 << 20)
        os.replace(partial, target)
    if sha256(target) != source["sha256"]:
        os.unlink(target)
        raise BuildError(f"Checksum mismatch for {os.path.basename(target)}; the file was deleted.")
    return target


def unpack_tar(archive: str, dest: str) -> None:
    try:
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(dest, filter="data")
    except tarfile.TarError as exc:
        raise BuildError(f"Unsafe or broken archive {os.path.basename(archive)}: {exc}") from exc


def site_packages(payload: str, windows: bool) -> str:
    if windows:
        return os.path.join(payload, "python", "Lib", "site-packages")
    return os.path.join(payload, "python", "lib", "python3.13", "site-packages")


def pth_line(windows: bool) -> str:
    """`app/src` relative to site-packages."""
    return "../../../app/src" if windows else "../../../../app/src"


def install_libraries(site: str, uv_target: str, run: Callable = subprocess.run) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        requirements = os.path.join(tmp, "requirements.txt")
        run(["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes", "--format", "requirements-txt",
             "-o", requirements], cwd=REPO, check=True)
        run(["uv", "pip", "install", "--target", site, "--python-platform", uv_target, "--python-version", "3.13",
             "--only-binary", ":all:", "--no-deps", "-r", requirements], cwd=REPO, check=True)


def stage_app(app: str, run: Callable = subprocess.run) -> None:
    """The hub's committed code (never uncommitted files)."""
    done = run(["git", "archive", "--format=tar", "HEAD", *APP_PATHS], cwd=REPO, check=True, capture_output=True)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as bundle:
        bundle.extractall(app, filter="data")


def hub_manifest(release_version: str, platform: str) -> dict:
    """`hub.json`, which a running hub checks before it switches to this version (selfupdate.check_hub_folder)."""
    return {"schema": 1, "id": "beyond-software", "version": release_version, "platform": platform}


def build_payload(platform: str, release_version: str, stage: str, cache: str) -> str:
    """The hub payload folder inside `stage`; returns its path."""
    uv_target, windows = PLATFORMS[platform]
    payload = os.path.join(stage, f"beyond-software-{release_version}-{platform}")
    unpack_tar(fetch(python_source(platform), cache), payload)
    site = site_packages(payload, windows)
    install_libraries(site, uv_target)
    with open(os.path.join(site, "beyond_software.pth"), "w", encoding="utf-8") as handle:
        handle.write(pth_line(windows) + "\n")
    stage_app(os.path.join(payload, "app"))
    with open(os.path.join(payload, "hub.json"), "w", encoding="utf-8") as handle:
        json.dump(hub_manifest(release_version, platform), handle, indent=2)
    with open(os.path.join(payload, "VERSION"), "w", encoding="ascii") as handle:
        handle.write(release_version + "\n")
    precompile(payload, windows)
    return payload


def precompile(payload: str, windows: bool, run: Callable = subprocess.run) -> None:
    """Bytecode for the hub and its libraries, made by the payload's own Python when it can run here: the launcher
    starts Python with -B (nothing written into the signed app later), so the bytecode has to ship in the package."""
    python = os.path.join(payload, "python", "python.exe" if windows else "bin/python3")
    if windows != (sys.platform == "win32"):
        print("  NOTE: bytecode is compiled only when building on the target system")
        return
    run([python, "-I", "-m", "compileall", "-q", "-j", "0", os.path.join(payload, "app", "src"),
         site_packages(payload, windows)], check=True)


def update_archive(payload: str, out: str, windows: bool) -> str:
    """The archive a running hub downloads to update itself (.zip on Windows, .tar.gz on macOS)."""
    os.makedirs(out, exist_ok=True)
    name = os.path.basename(payload)
    if windows:
        return shutil.make_archive(os.path.join(out, name), "zip", os.path.dirname(payload), name)
    target = os.path.join(out, name + ".tar.gz")
    with tarfile.open(target, "w:gz") as bundle:
        bundle.add(payload, arcname=name)
    return target


def compile_launcher(target: str, run: Callable = subprocess.run) -> None:
    run(["clang", "-O2", "-Wall", "-Wextra", "-mmacosx-version-min=14.0", "-o", target,
         os.path.join(RELEASE, "launcher.c")], check=True)


def make_app(payload: str, release_version: str, out: str, run: Callable = subprocess.run) -> str:
    """`Beyond Software.app` with the launcher and the payload."""
    app = os.path.join(out, f"{APP_NAME}.app")
    if os.path.exists(app):
        shutil.rmtree(app)
    contents = os.path.join(app, "Contents")
    os.makedirs(os.path.join(contents, "MacOS"))
    compile_launcher(os.path.join(contents, "MacOS", "beyond-software"), run)
    shutil.copytree(payload, os.path.join(contents, "Resources", "hub"), symlinks=True)
    shutil.copyfile(os.path.join(RELEASE, "icon", "BeyondSoftware.icns"), os.path.join(contents, "Resources", "BeyondSoftware.icns"))
    with open(os.path.join(RELEASE, "macos", "Info.plist"), encoding="utf-8") as handle:
        plist = handle.read().replace("@VERSION@", release_version)
    with open(os.path.join(contents, "Info.plist"), "w", encoding="utf-8") as handle:
        handle.write(plist)
    return app


def sign_app(app: str, identity: str, run: Callable = subprocess.run) -> None:
    """Ad hoc (`-`) or Developer ID signature for every program inside, then the app (deep signing is not enough
    for notarization, so the inner files go first)."""
    entitlements = os.path.join(RELEASE, "macos", "entitlements.plist")
    options = ["--options", "runtime", "--timestamp", "--entitlements", entitlements] if identity != "-" else []
    for folder, _, files in os.walk(app):
        for name in files:
            path = os.path.join(folder, name)
            if not os.path.islink(path) and _is_macho(path):
                run(["codesign", "--force", "--sign", identity, *options, path], check=True)
    run(["codesign", "--force", "--sign", identity, *options, app], check=True)


def _is_macho(path: str) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(4) in {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}
    except OSError:
        return False


def make_dmg(app: str, out: str, run: Callable = subprocess.run) -> str:
    """`Beyond Software.dmg`: the app next to a link to /Applications (drag to install)."""
    target = os.path.join(out, f"{APP_NAME}.dmg")
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(app, os.path.join(tmp, os.path.basename(app)), symlinks=True)
        os.symlink("/Applications", os.path.join(tmp, "Applications"))
        if os.path.exists(target):
            os.unlink(target)
        run(["hdiutil", "create", "-volname", APP_NAME, "-srcfolder", tmp, "-ov", "-format", "UDZO", target], check=True)
    return target


def build(platform: str, out: str, cache: str, sign: str = "") -> list[str]:
    """Everything for one platform; returns the files made."""
    release_version = version()
    _, windows = PLATFORMS[platform]
    with tempfile.TemporaryDirectory() as stage:
        payload = build_payload(platform, release_version, stage, cache)
        made = [update_archive(payload, out, windows)]
        if windows:
            target = os.path.join(out, "windows")
            if os.path.exists(target):
                shutil.rmtree(target)
            shutil.copytree(payload, os.path.join(target, "hub", release_version))
            return [*made, target]
        app = make_app(payload, release_version, out)
        sign_app(app, sign or "-")
        return [*made, app, make_dmg(app, out)]


def main(argv: list | None = None) -> int:
    """Command line."""
    parser = argparse.ArgumentParser(prog="python -m release.build", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    parser.add_argument("--out", default=os.path.join(REPO, "dist"))
    parser.add_argument("--cache", default=os.path.join(REPO, "dist", "downloads"))
    parser.add_argument("--sign", default="", help="macOS: a 'Developer ID Application: …' identity (default: ad hoc).")
    args = parser.parse_args(argv)
    if args.platform == "macos-arm64" and sys.platform != "darwin":
        print("ERROR: the Mac app and DMG are built on a Mac.", file=sys.stderr)
        return 1
    try:
        for path in build(args.platform, args.out, args.cache, args.sign):
            print(f"Made: {path}")
    except (BuildError, subprocess.CalledProcessError, OSError, zipfile.BadZipFile) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
