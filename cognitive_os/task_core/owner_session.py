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
        self._batch = None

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
            status = dict(session=self._identity, stopped=self._stopped.is_set(), busy=busy, reason=reason)
            if self._batch is not None:
                status.update(batch=self._batch[0], batch_project=self._batch[1])
            return status

    def selection(self, batch, project):
        """Only the last in-memory selection. Never infer execution from a wakeup."""
        with self._lock:
            if self._batch is None or self._batch[:2] != (batch, project):
                raise PermissionError("batch or scope changed")
            return self._batch[2]

    def selected_revisions(self, batch, project):
        return {task: value[:2] for task, value in self.selected_grants(batch, project).items()}

    def selected_grants(self, batch, project):
        """Local preview metadata only, never an execution grant."""
        with self._lock:
            if self._batch is None or self._batch[:2] != (batch, project) or not self._batch[3]:
                raise PermissionError("panel selection unavailable")
            return dict(self._revisions)

    def locate_wake(self, preview, tasks, project):
        """Match a panel selection, without implying any admission or completion."""
        with self._lock:
            if (self._batch is None or type(preview) is not str or type(tasks) is not list
                    or self._batch[1:] != (project, tuple(tasks), preview)):
                raise PermissionError("no matching panel selection")
            return self._batch[0]

    def wake(self, package, tasks, *, confirmed, project=None, preview=None, previous=None, preview_grants=None):
        if confirmed is not True or type(tasks) is not list or not 1 <= len(tasks) <= 64:
            raise PermissionError("explicit local selection required")
        selected = list(tasks)
        if any(type(task) is not str for task in selected):
            raise ValueError("invalid task reference")
        with self._lock:
            if self._stopped.is_set() or self._current is not None and not self._current.done():
                raise PermissionError("session stopped or busy")
            if preview is not None and previous != (self._batch[0] if self._batch else None):
                raise PermissionError("batch changed after preview")
            frozen = json.loads(handoff._canonical(package))
            revisions = {}
            if preview is not None:
                wanted = set(selected)
                if type(preview_grants) is not dict or not wanted <= preview_grants.keys():
                    raise PermissionError("missing selected grants")
                revisions = {r["task"]: (r["revision"], r["fingerprint"], *preview_grants[r["task"]])
                             for r in frozen["pending_pool"] if r["task"] in wanted}
                if set(revisions) != wanted:
                    raise PermissionError("missing selection")
            self._current = self._pool.submit(
                cpu_batch.resume, self._path, frozen, selected, project=project,
                principal=self._principal, expected_revision=self._revision, confirmed=True,
                stop=self._stopped.is_set, stop_event=self._stopped)
            self._revisions = revisions
            self._batch = (uuid4().hex, project, tuple(selected), preview)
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
