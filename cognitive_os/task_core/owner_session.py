"""Explicit local owner session for the isolated CPU workflow. No startup registration."""
from concurrent.futures import ThreadPoolExecutor
import json
import re
from threading import Event, Lock

from . import cpu_batch, handoff
from .nodes import Principal


class OwnerSession:
    """Sleep between explicit host wakeups. Every batch needs its own verified selection."""

    def __init__(self, path, *, revision, principal):
        if (type(revision) is not str or not re.fullmatch("[a-f0-9]{40}", revision)
                or type(principal) is not Principal or principal.provider != "local"
                or principal.billing_scope != "local_free"):
            raise PermissionError("pinned revision and local principal required")
        self._path = path
        self._revision = revision
        self._principal = principal
        self._stopped = Event()
        self._lock = Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-local")
        self._current = None

    def wake(self, package, tasks, *, confirmed, project=None):
        if confirmed is not True or type(tasks) is not list or not 1 <= len(tasks) <= 64:
            raise PermissionError("explicit local selection required")
        with self._lock:
            if self._stopped.is_set() or self._current is not None and not self._current.done():
                raise PermissionError("session stopped or busy")
            frozen = json.loads(handoff._canonical(package))
            self._current = self._pool.submit(
                cpu_batch.resume, self._path, frozen, list(tasks), project=project,
                principal=self._principal, expected_revision=self._revision, confirmed=True,
                stop=self._stopped.is_set, stop_event=self._stopped)
            return self._current

    def stop(self):
        """Prevent subsequent admissions. Already dispatched work retains its receipt."""
        with self._lock:
            self._stopped.set()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()
        self._pool.shutdown(wait=True)
