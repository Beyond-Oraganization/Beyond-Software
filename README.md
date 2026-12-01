# Beyond Software

Beyond Software is the one program people install to get Beyond products, starting with **Beyond Sales**. It downloads
a product for their computer, checks that it is genuine, sets it up, opens it, keeps it updated (with a backup before
every update and an automatic way back if an update fails) and removes it on request, without ever deleting the
product's data unless the user asks for that separately.

It runs per user, without administrator rights, on **Apple silicon Macs** (`macos-arm64`) and **64-bit Windows 10/11**
(`windows-x64`).

> **Status:** the core, the window, the command line, self-update and the release tooling are done and tested. The Mac
> app and DMG were built and tried on Apple silicon. The Windows installer and launcher are built and tried only by the
> release workflow on GitHub's Windows machines. Before the first public release: the catalog's public key, the SIL Open
> Font License text, and (to avoid security warnings) a Developer ID for macOS and a code signing certificate for
> Windows.

## Installing

- **macOS (Apple silicon), without any security prompt:** paste this into Terminal:

  ```bash
  curl -fsSL https://github.com/Beyond-Oraganization/Beyond-Software/releases/download/catalog/install.sh | sh
  ```

  It downloads the DMG with curl (files downloaded that way are not marked as coming from the internet, so macOS does
  not stop the app), checks it against the release's `SHA256SUMS`, copies the app to Applications (or `~/Applications`)
  and opens it; no administrator password (`release/macos/install.sh`). The command sits in the fixed `catalog` release
  and names the hub release it installs, so it does not depend on which release GitHub shows as latest.
- **macOS, by hand:** open `Beyond.Software.dmg` and drag Beyond Software to Applications. Until the app is signed with a
  Developer ID and notarized, macOS refuses to open it the first time: open it once from System Settings → Privacy &
  Security → Open Anyway. With the five Apple secrets described in `.github/workflows/release.yml`, releases are signed,
  notarized and stapled automatically, and this prompt disappears.
- **Windows:** run `Beyond Software Setup.exe`. It installs for you only, without administrator rights, into
  `%LOCALAPPDATA%\Programs\Beyond Software`, and adds Beyond Software to the Start menu. Until the installer is signed,
  SmartScreen warns about it: More info → Run anyway. To remove it, use Settings → Apps; it first removes the products
  you installed and asks whether their data goes too.

Both start the same way: a small **launcher** (`release/launcher.c`) runs the hub's own Python with
`-I -B -m beyond_software`. On macOS it picks the newer of the hub inside the app and a self-updated one named in
`~/Library/Application Support/Beyond Software/hub/current.txt`; on Windows the version named in
`hub\current.txt` of the install folder. `-B` keeps Python from writing into the signed app (the build ships
precompiled bytecode).

## Updating Beyond Software itself

The hub's own releases are in the same signed catalog, under the id `beyond-software`. When a newer one exists, the window
offers **Update Beyond Software**: the new version is downloaded, checked (size, SHA-256, `hub.json`), unpacked next to the
running one into `hub/<version>/`, and `hub/current.txt` is replaced; the window then closes, and the next start runs the
new version. The running and the new version stay on the disk. `beyond-software update-self` does the same.

## The window

`beyond-software` without a command opens the window: a page served on `127.0.0.1` and opened in the browser, in the
Beyondia website's look (Classic and Light themes, the website's fonts, remembered under `beyondia-theme`). Each product
has a card with its installed and newest version and **Install**, **Open**, **Update**, **Check** and **Remove…**; an
operation shows its phase and download progress, and a failure shows the product's own output. **Remove…** keeps the
data unless you tick "Also delete all its data" and type the product id, which the server checks again. Products that
are installed stay manageable even when the catalog cannot be trusted. One window per user (`ui.json` in the hub
folder); it ends by itself about 90 seconds after the page is closed.

The local server answers only `127.0.0.1:<port>` and `localhost:<port>`, refuses a foreign Origin, takes POSTs only as
small JSON, serves only the files under `web/assets/`, and sends a Content-Security-Policy without outside or inline
scripts. The page puts everything from the server in as text, never as HTML.

## How it works

- **The catalog** (`catalog.json`) lists the products, their versions and a package per platform with its SHA-256 and
  size. It is published with `catalog.json.sig`, an Ed25519 signature, as assets of the release tagged `catalog` in this
  repository. The hub has the public key built in (`catalog.PUBLIC_KEY`) and refuses a catalog whose signature does
  not match, a package that is not served over https, and a download whose size or SHA-256 differs from the catalog.
  It sends nothing about the user when it checks.
- **Packages** are built by each product's own repository and published here as releases tagged `<product>-v<version>`.
  What a package contains and how the hub runs it is the contract in [`docs/CONTRACT.md`](docs/CONTRACT.md) (the same
  file as `distribution/CONTRACT.md` in beyond-sales; change both together).
- **Folders:** the hub keeps its files in `~/Library/Application Support/Beyond Software` on macOS and
  `%LOCALAPPDATA%\Programs\Beyond Software` on Windows (`BEYOND_SOFTWARE_HOME` overrides it). Each product version is
  unpacked into `products/<id>/<version>/`, and `products/<id>/current` points at the one in use. Products keep their
  data in their own folder (`~/Library/Application Support/<name>`, `%LOCALAPPDATA%\<name>`).
- **Install:** download, check, unpack (paths that leave the folder are refused), read `product.json` (it must be the
  product, version and platform the catalog promised), run `setup`, then `open`. If `setup` fails, nothing stays.
- **Update:** run the old version's `stop` and `backup`, unpack the new version next to it, point `current` at it, run
  `setup` and `open`. If `setup` fails, `current` goes back, the old version is set up and opened again, and the message
  names the backup. The two newest versions stay on the disk.
- **Uninstall:** run the product's `uninstall` (it stops and removes its start entries), then delete the program files.
  The data folder goes only with `--delete-data`, after typing the product id to confirm.
- **Hooks** are argument lists from `product.json`, run without a shell, in the package folder, with the product's
  `env`. The only placeholders are `{python}`, `{data_dir}` and `{package_dir}`, replaced as plain text.
- **One operation at a time:** a lock file in the hub folder; a lock left by a crashed operation is cleared.

## Commands

```bash
beyond-software            # the window
beyond-software list
beyond-software install beyond-sales
beyond-software update beyond-sales
beyond-software open beyond-sales
beyond-software doctor beyond-sales
beyond-software uninstall beyond-sales [--delete-data]
beyond-software update-self                # a newer Beyond Software, used from the next start
beyond-software uninstall-all [--delete-data]   # every product (the Windows uninstaller runs this)
```

Until `catalog.PUBLIC_KEY` holds the real key (made with `python -m distribution.publish keygen` in beyond-sales; the
private half lives only in that repository's `CATALOG_SIGNING_KEY` secret), the hub trusts no catalog and installs
nothing.

## Releasing Beyond Software

```bash
.venv/bin/python -m release.build --platform macos-arm64     # dist/Beyond Software.app, .dmg and the self-update archive
.venv/bin/python -m release.build --platform windows-x64     # on Windows: dist/windows/ for Inno Setup (see the .iss)
```

Raise `[project].version`, commit, tag `hub-v<version>` and push the tag: `.github/workflows/release.yml` builds the Mac
app and DMG and the Windows installer, tries each one (the app's window and signature; a silent install, the installed
hub, a silent removal), then publishes the release `hub-v<version>` and, with the `CATALOG_SIGNING_KEY` secret, the hub's
entry in the signed catalog (`release/publish.py`). The hub payload is python-build-standalone 3.13 pinned by SHA-256
(`release/sources.toml`) with the libraries from `uv.lock` and the committed code.

## Working on it

```bash
uv sync                  # .venv with Python 3.13
scripts/check.sh         # ruff, mypy, tests (run before every commit)
.venv/bin/beyond-software --help
```

Code: `src/beyond_software/` — `catalog.py` (fetch, verify, parse, pick a release), `packages.py` (download, unpack,
read `product.json`), `hooks.py` (run hooks), `state.py` (`state.json`, the `current` link, the operation lock),
`manager.py` (install, update, rollback, uninstall), `platforms.py` (platform and folders), `cli.py`, and `web/`
(`app.py` routes and protections, `jobs.py` background operations, `server.py` the HTTP server, `assets/` the page,
the Beyondia tokens and fonts). The fonts (Archivo Black, IBM Plex) are under the SIL Open Font License 1.1; its full
text still has to be added next to them before the hub is published. Tests use real
small packages and signed catalogs served from memory, and fake hooks: they never download anything or run product code.
