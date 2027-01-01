"""Explicit local owner session for the isolated CPU workflow. No startup registration."""
from concurrent.futures import ThreadPoolExecutor
import json
import re
from threading import Lock
from uuid import uuid4

from . import cpu_batch, handoff
from .nodes import AdmissionStop, Principal


class OwnerSession:
    """Sleep between explicit host wakeups. Every batch needs its own verified selection."""

    def __init__(self, path, *, revision, principal):
        if (type(revision) is not str or not re.fullmatch("[a-f0-9]{40}", revision)
                or type(principal) is not Principal or principal.provider != "local"
                or principal.billing_scope != "local_free"):
            raise PermissionError("pinned revision and local principal required")
        self._identity = uuid4().hex
        self._path = path
        self._revision = revision
        self._principal = principal
        self._stopped = AdmissionStop()
        self._lock = Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-local")
        self._current = None

    @property
    def identity(self):
        return self._identity

    @property
    def path(self):
        return self._path

    @property
    def revision(self):
        return self._revision

    @property
    def principal(self):
        return self._principal

    def status(self):
        with self._lock:
            future = self._current
            busy = future is not None and not future.done()
            reason = None
            if future is not None and not busy:
                if future.cancelled() or future.exception() is not None:
                    reason = "recheck"
                else:
                    reason = future.result()["reason"]
            return dict(session=self._identity, stopped=self._stopped.is_set(), busy=busy, reason=reason)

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
