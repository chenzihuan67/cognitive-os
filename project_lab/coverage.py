"""Count active public observations using a temporary local Cognitive OS Studio.

Only comma-separated fixed metric names and integers enter the CPU report
adapter. This is an owner-side experiment. No persistence in the real Studio.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from media_lab.align import _verify_audio
from media_lab.changes import changes
from media_lab.portable import ID, digest, encoded, label, require, unique


def _measure(view, cancel, selection=None):
    """Compute one bounded row per active asset group without retaining its text."""
    with view.transaction() as (_, doc):
        if selection is None:
            keys = sorted(doc["items"])
        else:
            scope, keys = selection
            # Resolve the complete list before reading even the first payload.
            require(
                all(
                    k in doc["items"] and doc["items"][k]["scope"] == scope
                    for k in keys
                ),
                "unavailable selection",
            )
    require(keys, "no active inputs")
    rows = []
    for key in keys:
        require(not cancel(), "measurement cancelled")
        with view.transaction() as (db, doc):
            item = doc["items"][key]
            asset = item["assets"][0]
            data = view.asset(db, asset)
            for other in item["assets"][1:]:
                view.asset(db, other)
        video = asset["kind"] in ("mp4", "mov")
        scan = changes(data, include_clock=True) if video else {}
        records = item["units"]
        if video:
            samples = {tuple(u["span"]) for u in records if u["channel"] == "frame"}
            spans = {tuple(t) for t in scan["clock"]}
            require(samples and samples <= spans, "unresolved frame position")
            _verify_audio(item, data)
        rows.append(
            dict(
                movies=int(video),
                decoded_frames=scan.get("decoded", 0),
                change_candidates=len(scan.get("candidates", ())),
                indexed_positions=sum(u["channel"] == "frame" for u in records),
                subtitles=sum(u["channel"] == "subtitle" for u in records),
                transcripts=sum(u["channel"] == "speech" for u in records),
                reviewed=sum(bool(u["history"]) for u in records),
                unreviewed_candidates=sum(
                    not u["history"] and u["channel"] in ("ocr", "speech")
                    for u in records
                ),
                units=len(records),
            )
        )
    require(not cancel(), "measurement cancelled")
    return rows


def _csv(rows):
    return (
        "id,amount\n" + "".join(f"{k},{v}\n" for row in rows for k, v in row.items())
    ).encode("ascii")


@dataclass(frozen=True)
class _Binding:
    project: str
    request: str
    source: str
    location: str
    selection_hash: str
    payload: bytes
    totals: bytes
    count: int


class _Session:
    def __init__(self, config):
        from cognitive_os.studio import Studio

        self._app = Studio(config)
        self._config = config
        self._issued = {}
        self._measuring = set()
        self._lock = Lock()

    def _check(self, db, b):
        from cognitive_os.studio import fetch, check

        task = fetch(db, b.request)
        spec = check(task)
        require(
            task["project"] == b.project
            and spec["kind"] == "report"
            and spec["lane"] == "cpu"
            and task["input"] == b.payload
            and spec["input_hash"] == digest(b.payload),
            "report binding changed",
        )
        require(
            db.execute(
                "SELECT closed FROM projects WHERE id=?", (b.project,)
            ).fetchone()[0]
            == 0,
            "project closed",
        )
        return task

    def _bound(self, owner, request):
        with self._lock:
            b = self._issued.get(request)
        require(
            b
            and b.source == owner._view.expected
            and b.location == str(owner._view.root),
            "unrelated report",
        )
        return b

    def submit(self, owner, *, cancel=lambda: False):
        return self._submit(owner, None, cancel)

    def submit_selected(self, owner, scope, items, *, cancel=lambda: False):
        """Owner chooses an explicit subset. No empty or implicit full selection."""
        require(
            label(scope, 64)
            and type(items) in (list, tuple)
            and 1 <= len(items) <= 128,
            "invalid selection",
        )
        chosen = tuple(items)
        require(
            all(type(k) is str and re.fullmatch(ID, k) for k in chosen)
            and len(set(chosen)) == len(chosen),
            "invalid selection",
        )
        return self._submit(owner, (scope, tuple(sorted(chosen))), cancel)

    def _submit(self, owner, selection, cancel):
        view = owner._view
        stamp = view.current()
        identity = (
            ["public-video-check/1", stamp]
            if selection is None
            else ["selected-video-check/1", stamp, selection]
        )
        # Handover preserves the content revision, but not the authority to
        # reuse jobs. Keep the location in this bounded session only. Neither
        # the local path nor a deterministic path token enters Studio.
        location = str(view.root)
        key = (location, digest(encoded(identity)))
        with self._lock:
            for prior in self._issued.values():
                if (prior.location, prior.selection_hash) == key:
                    require(prior.source == stamp)
                    return prior.request
            require(key not in self._measuring, "already measuring")
            require(len(self._issued) + len(self._measuring) < 32, "session budget")
            self._measuring.add(key)
        try:
            rows = _measure(view, cancel, selection)
            payload = _csv(rows)
            totals = encoded({key: sum(r[key] for r in rows) for key in rows[0]})
            with view.transaction(), self._lock:
                # Same title deliberately. Studio's opaque ID is the binding.
                request = uuid4().hex
                require(request not in self._issued)
                project = self._app.project("Public evidence")
                self._app.submit(project, request, "report", payload)
                self._issued[request] = _Binding(
                    project, request, stamp, location, key[1], payload, totals, len(rows)
                )
            return request
        finally:
            with self._lock:
                self._measuring.remove(key)

    def state(self, owner, request):
        b = self._bound(owner, request)
        with self._app.transaction(False) as db:
            return self._check(db, b)["state"]

    def cancel(self, owner, request):
        # Preserve the ability to discard work after the source is withdrawn.
        self._bound(owner, request)
        self._app.decide(request, "revoke")

    def run(self, owner, request):
        self._bound(owner, request)
        owner._view.current()
        require(self.state(owner, request) == "queued", "no repeat execution")
        self._app.run(request)
        try:
            owner._view.current()
        except (ValueError, OSError):
            if self.state(owner, request) == "review":
                self.cancel(owner, request)
            raise
        return self.state(owner, request)

    @staticmethod
    def _verify(b, body):
        summary = json.loads(body, object_pairs_hook=unique)
        counts = json.loads(b.totals)
        require(
            encoded(summary)
            == encoded(
                {
                    name: dict(rows=b.count, known_sum=value, missing=0)
                    for name, value in counts.items()
                }
            ),
            "independent count mismatch",
        )
        return counts

    def accept(self, owner, request):
        b = self._bound(owner, request)

        def guard(db):
            task = self._check(db, b)
            self._verify(b, task["output"])

        with owner._view.transaction():
            require(self.state(owner, request) == "review")
            suffix, body = self._app.result(request, preview=True)
            require(suffix == "json")
            self._app.decide(request, "accept", digest(body), guard=guard)

    def result(self, owner, request):
        b = self._bound(owner, request)
        with owner._view.transaction():
            require(self.state(owner, request) == "accepted", "no accepted result")
            suffix, body = self._app.result(request)
            require(suffix == "json")
            return dict(active_items=b.count, totals=self._verify(b, body))

    def reopen(self):
        """Reopen the same live scratch session. No retries or forced takeover."""
        from cognitive_os.studio import Studio

        self._app = Studio(self._config)


@contextmanager
def session():
    """No path or executable supplied by a caller or a project."""
    from init_instance import initialize

    with TemporaryDirectory() as name:
        folder = Path(name).resolve()
        setup = initialize(folder / "public")
        yield _Session(setup)


def _finish(jobs, owner, request):
    require(jobs.run(owner, request) == "review")
    jobs.accept(owner, request)
    return jobs.result(owner, request)


def check_project(owner):
    with session() as jobs:
        return _finish(jobs, owner, jobs.submit(owner))


def check_selection(owner, scope, items):
    with session() as jobs:
        return _finish(jobs, owner, jobs.submit_selected(owner, scope, items))
