# Beyond Software

Beyond Software is the one program people install to get Beyond products, starting with **Beyond Sales**. It downloads
a product for their computer, checks that it is genuine, sets it up, opens it, keeps it updated (with a backup before
every update and an automatic way back if an update fails) and removes it on request, without ever deleting the
product's data unless the user asks for that separately.

It runs per user, without administrator rights, on **Apple silicon Macs** (`macos-arm64`) and **64-bit Windows 10/11**
(`windows-x64`).

> **Status:** the core (catalog, packages, install, update with rollback, uninstall), the window and a command line are
> done and tested, including a real install, update and removal of Beyond Sales. Next: the hub's own installers
> (`Beyond Software.dmg`, `Beyond Software Setup.exe`) and its self-update.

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
```

Until `catalog.PUBLIC_KEY` holds the real key (made with `python -m distribution.publish keygen` in beyond-sales; the
private half lives only in that repository's `CATALOG_SIGNING_KEY` secret), the hub trusts no catalog and installs
nothing.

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
