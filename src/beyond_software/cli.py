"""Beyond Software: without a command it opens its window in the browser; the commands do the same from a terminal.

  beyond-software                            # the window (a local page; it closes itself after the page is closed)
  beyond-software list                       # products, installed versions, available updates
  beyond-software install beyond-sales       # download, check, set up and open the newest version
  beyond-software update beyond-sales        # stop and back up, set up the new version (rolls back if it fails)
  beyond-software open beyond-sales
  beyond-software doctor beyond-sales
  beyond-software uninstall beyond-sales [--delete-data]   # the data stays unless you ask, and confirm, otherwise
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from beyond_software import __version__
from beyond_software.catalog import CatalogError
from beyond_software.manager import Hub, HubError
from beyond_software.packages import PackageError
from beyond_software.state import LockedError
from beyond_software.versions import format_version

ERRORS = (HubError, CatalogError, PackageError, LockedError, OSError)


def cmd_list(hub: Hub, args: argparse.Namespace) -> int:
    for offer in hub.offers():
        newest = format_version(offer.release.version) if offer.release else "no version for this computer"
        installed = f"installed {offer.installed}" + (", update available" if offer.update_available else "") if offer.installed else "not installed"
        print(f"{offer.product.id:<16} {offer.product.name:<20} newest {newest:<10} {installed}")
    return 0


def cmd_uninstall(hub: Hub, args: argparse.Namespace, ask: Callable[[str], str] = input) -> int:
    if args.delete_data and not args.yes:
        answer = ask(f"Delete ALL data of {args.product} (database, settings, backups)? Type the product id to confirm: ")
        if answer.strip() != args.product:
            print("Not confirmed; nothing was removed.")
            return 1
    print(hub.uninstall(args.product, delete_data=args.delete_data))
    return 0


def cmd_hook(hub: Hub, args: argparse.Namespace) -> int:
    result = hub.run(args.product, args.command)
    print(result.output)
    return 0 if result.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="beyond-software", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"Beyond Software {__version__}")
    sub = parser.add_subparsers(dest="command")
    window = sub.add_parser("window", help="Open the window (the default without a command).")
    window.add_argument("--port", type=int, default=0, help="Port on 127.0.0.1 (default: a free one).")
    window.add_argument("--no-browser", action="store_true", help="Only print the address.")
    sub.add_parser("list", help="Products and versions.")
    for name, text in (("install", "Install the newest version."), ("update", "Update to the newest version."),
                       ("open", "Open the product."), ("doctor", "The product's own checks.")):
        sub.add_parser(name, help=text).add_argument("product")
    sub.add_parser("update-self", help="Install a newer Beyond Software (used from the next start).")
    everything = sub.add_parser("uninstall-all", help="Remove every installed product (the Windows uninstaller runs this).")
    everything.add_argument("--delete-data", action="store_true", help="Also delete their data folders.")
    remove = sub.add_parser("uninstall", help="Remove the product (its data stays unless --delete-data).")
    remove.add_argument("product")
    remove.add_argument("--delete-data", action="store_true", help="Also delete the product's data folder (asks first).")
    remove.add_argument("--yes", action="store_true", help="Do not ask (for scripts).")
    return parser


def main(argv: list | None = None, hub: Hub | None = None) -> int:
    """Entry point of `beyond-software`."""
    args = build_parser().parse_args(argv)
    hub = hub or Hub()
    try:
        if args.command in (None, "window"):
            from beyond_software.web.server import run_window
            run_window(hub, port=getattr(args, "port", 0), open_browser=not getattr(args, "no_browser", False))
            return 0
        if args.command == "list":
            return cmd_list(hub, args)
        if args.command == "install":
            print(hub.install(args.product))
            return 0
        if args.command == "update":
            print(hub.update(args.product))
            return 0
        if args.command == "uninstall":
            return cmd_uninstall(hub, args)
        if args.command == "update-self":
            print(hub.update_self())
            return 0
        if args.command == "uninstall-all":
            done, failed = hub.uninstall_all(delete_data=args.delete_data)
            for line in done + [f"FAILED {line}" for line in failed]:
                print(line)
            return 1 if failed else 0
        return cmd_hook(hub, args)
    except ERRORS as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
