"""The operation the window started (install, update, open, uninstall, doctor), run in the background, one at a time.

The page polls the job's state; the hub core reports its phase and download progress through `report`.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

from beyond_software import selfupdate
from beyond_software.catalog import CatalogError
from beyond_software.manager import Hub, HubError
from beyond_software.packages import PackageError
from beyond_software.state import LockedError
from beyond_software.versions import format_version

ACTIONS = ("install", "update", "open", "uninstall", "doctor", "update-hub")
JOB_ERRORS = (HubError, CatalogError, PackageError, LockedError, OSError)
_ids = itertools.count(1)


@dataclass
class Job:
    """One operation as the page sees it."""
    id: int
    action: str
    product: str
    state: str = "running"  # running, done, failed
    phase: str = ""
    done: int = 0
    total: int = 0
    message: str = ""
    started: float = 0.0

    def to_json(self) -> dict:
        return asdict(self)


class JobBusy(Exception):
    """An operation is already running."""


class Jobs:
    """Starts operations in a thread and keeps the latest one for the page."""

    def __init__(self, hub: Hub, start: Callable[[Callable[[], None]], None] | None = None):
        self.hub = hub
        self.current: Job | None = None
        self.restart_after: float | None = None  # when a hub update finished: the window then closes itself
        self._lock = threading.Lock()
        self._start = start or (lambda work: threading.Thread(target=work, name="hub-job", daemon=True).start())
        hub.d.report = self._report

    def running(self) -> bool:
        with self._lock:
            return self.current is not None and self.current.state == "running"

    def start(self, action: str, product: str, *, delete_data: bool = False) -> Job:
        """Starts one operation (`JobBusy` while another runs)."""
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        with self._lock:
            if self.current is not None and self.current.state == "running":
                raise JobBusy("Another operation is running; wait for it to finish.")
            job = Job(next(_ids), action, product, started=time.time())
            self.current = job
        self._start(lambda: self._run(job, delete_data))
        return job

    def _run(self, job: Job, delete_data: bool) -> None:
        try:
            message = self._call(job, delete_data)
            self._finish(job, "done", message)
            if job.action == "update-hub" and self._hub_switched():
                self.restart_after = time.monotonic()
        except JOB_ERRORS as exc:
            self._finish(job, "failed", str(exc))
        except Exception as exc:  # noqa: BLE001 — a thread boundary: the page must see the failure, not a hung job
            self._finish(job, "failed", f"Unexpected error: {type(exc).__name__}: {exc}")

    def _hub_switched(self) -> bool:
        """Whether the launcher will now start another hub version than this one."""
        named = selfupdate.read_current(self.hub.folders)
        return named is not None and named != format_version(self.hub.d.hub_version)

    def _call(self, job: Job, delete_data: bool) -> str:
        if job.action == "update-hub":
            return self.hub.update_self()
        if job.action == "install":
            return self.hub.install(job.product)
        if job.action == "update":
            return self.hub.update(job.product)
        if job.action == "uninstall":
            return self.hub.uninstall(job.product, delete_data=delete_data)
        result = self.hub.run(job.product, job.action)
        if not result.ok:
            raise HubError(result.output or f"{job.action} failed.")
        return result.output

    def _finish(self, job: Job, final: str, message: str) -> None:
        with self._lock:
            job.state, job.message, job.phase = final, message, ""

    def _report(self, phase: str, done: int, total: int) -> None:
        with self._lock:
            if self.current is not None and self.current.state == "running":
                self.current.phase, self.current.done, self.current.total = phase, done, total

    def snapshot(self) -> dict | None:
        """The latest job for the page (None before the first)."""
        with self._lock:
            return self.current.to_json() if self.current else None
