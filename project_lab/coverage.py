"""Count active public observations using a temporary local Cognitive OS Studio.

Only comma-separated fixed metric names and integers enter the CPU report
adapter. This is an owner-side experiment. No persistence in the real Studio.
"""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, get_ident
from time import monotonic_ns, time_ns
from uuid import uuid4
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .studio_lessons import Review

from media_lab.align import _verify_audio
from media_lab.changes import changes
from media_lab.evidence import bounds
from media_lab.portable import ID, digest, encoded, label, number, require, unique


class _Clock:
    """Track the latest UTC estimate seen anywhere in this live session."""

    def __init__(self):
        self._lock = Lock()
        self._last = None

    def now(self):
        # Independent lock: expiry checks also run inside submission and review.
        with self._lock:
            tick, wall = monotonic_ns(), time_ns()
            if self._last is not None:
                prior_tick, prior_wall = self._last
                wall = max(wall, prior_wall + max(0, tick - prior_tick))
            self._last = (tick, wall)
            return wall

    @staticmethod
    def synchronize(*clocks):
        # Sample without holding another lock. With all clocks then locked
        # in stable order, project every observation to ONE monotonic tick.
        # No reader can be left with a lower watermark than a peer.
        peers = tuple(dict.fromkeys(clocks))
        wall = max(c.now() for c in peers)
        with ExitStack() as stack:
            for clock in sorted(peers, key=id):
                stack.enter_context(clock._lock)
            observations = [c._last for c in peers if c._last is not None]
            tick = max([monotonic_ns()] + [t for t, _ in observations])
            for earlier, value in observations:
                wall = max(wall, value + tick - earlier)
            for c in peers:
                c._last = (tick, wall)
            return wall


def _owner_clock(view):
    return vars(view).setdefault("_event_clock", _Clock())


class _Expiry:
    def __init__(self, clock, expires, *, owner_clock=None, active=None):
        self.active = active
        require(number(expires, 1), "invalid expiry")
        self.clock = clock
        self.owner_clock = owner_clock
        self.end = expires * 1_000_000_000
        self.check()

    def check(self, view=None):
        if self.active is not None:
            self.active()
        if self.owner_clock is None:
            now = self.clock.now()
        else:
            client = self.owner_clock if view is None else _owner_clock(view)
            now = _Clock.synchronize(self.clock, self.owner_clock, client)
        require(now < self.end, "expired frame request")


def _windows(scope, windows, *, separate_windows=False):
    """Canonicalize the explicit grants without joining touching intervals."""
    require(type(separate_windows) is bool, "invalid window mode")
    require(label(scope, 64) and type(windows) in (list, tuple))
    require(1 <= len(windows) <= 128)
    chosen = {}
    for row in windows:
        require(type(row) in (list, tuple) and len(row) == 4)
        key, start, stop, rate = row
        require(
            type(key) is str
            and re.fullmatch(ID, key)
            and (separate_windows or key not in chosen)
        )
        require(number(start) and number(stop) and number(rate, 1) and start < stop)
        a, b = Fraction(start, rate), Fraction(stop, rate)
        chosen.setdefault(key, []).append((a, b))
    return _grouped_windows(scope, chosen)


def _grouped_windows(scope, chosen):
    """Canonical identity for validated local cuts, including exact reel offsets."""
    require(1 <= sum(map(len, chosen.values())) <= 128, "too many projected windows")
    grouped = []
    for key, spans in sorted(chosen.items()):
        spans.sort()
        require(
            all(prev[1] <= curr[0] for prev, curr in zip(spans, spans[1:])),
            "overlapping windows",
        )
        grouped.append(
            (key, tuple((a.as_integer_ratio(), b.as_integer_ratio()) for a, b in spans))
        )
    return scope, tuple(grouped)


def _complete_intervals(item, limits, *more, checkpoint=None):
    """Sweep disjoint ranges without fusing even exactly adjacent grants."""
    require(item["assets"][0]["kind"] in ("mp4", "mov"), "expected video")
    spans = [(Fraction(*a), Fraction(*b)) for a, b in (limits, *more)]
    pos = 0
    end = None
    for i, row in enumerate(item["units"]):
        # Bound cancellation latency even when the iterator never yields.
        if checkpoint is not None and i and i % 64 == 0:
            checkpoint()
        if row["channel"] != "frame":
            continue
        left, right = bounds(row)
        # Gaps are expected in a sparse index. Never infer their contents.
        require(row["asset"] == 0 and (left == 0 if end is None else left >= end))
        require(left < right <= 120, "invalid frame clock")
        while pos < len(spans) and spans[pos][1] <= left:
            pos += 1
        if pos < len(spans) and spans[pos][0] <= left and right <= spans[pos][1]:
            yield left, right
        end = right
    require(end is not None and spans[-1][1] <= end, "outside indexed video")


def _contained(item, limits, *more, checkpoint=None):
    return sum(
        1 for _ in _complete_intervals(item, limits, *more, checkpoint=checkpoint)
    )


class _Duration:
    """Exact until the final aggregate. Bound work on mixed-denominator catalogs."""

    def __init__(self):
        self.covered = Fraction()
        self.requested = Fraction()

    @staticmethod
    def _add(total, span):
        result = total + span
        require(result.denominator.bit_length() <= 16384, "duration precision budget")
        return result

    def include(self, item, limits, *more, checkpoint=None):
        for left, right in _complete_intervals(
            item, limits, *more, checkpoint=checkpoint
        ):
            self.covered = self._add(self.covered, right - left)
        for a, b in (limits, *more):
            self.requested = self._add(self.requested, Fraction(*b) - Fraction(*a))

    def report(self):
        require(0 <= self.covered <= self.requested <= 128 * 120)
        result = {}
        for name, value in (
            ("covered", self.covered),
            ("unrepresented", self.requested - self.covered),
        ):
            low, rem = divmod(value.numerator * 1_000_000_000, value.denominator)
            result[name + "_ns_floor"] = low
            result[name + "_ns_ceil"] = low + bool(rem)
        return result


def _indexed(view, selection, cancel, expiry, *, duration=False, cues=None):
    """Owner-side metadata only. Never use _measure, even for an empty hit set."""
    scope, windows = selection
    expiry.check()
    with view.transaction() as (_, doc):
        items = doc["items"]
        require(
            all(k in items and items[k]["scope"] == scope for k, _ in windows),
            "unavailable selection",
        )
    # Keep callbacks outside project transactions. A callback may itself
    # withdraw a source, even when it returns False.
    total = 0
    lengths = _Duration() if duration else None
    cue_totals = {}

    def checkpoint():
        expiry.check()
        stopped = cancel()
        require(
            stopped is False if cues is not None else not stopped,
            "measurement cancelled",
        )
        expiry.check()
        with view.transaction():
            # The view is bound to the original revision and scope.
            expiry.check()

    for key, spans in windows:
        checkpoint()
        if cues is not None:
            row = cues.count(
                items[key],
                spans,
                _complete_intervals(items[key], *spans, checkpoint=checkpoint),
                checkpoint,
            )
            for name, value in row.items():
                cue_totals[name] = cue_totals.get(name, 0) + value
        elif lengths is None:
            total += _contained(items[key], *spans, checkpoint=checkpoint)
        else:
            lengths.include(items[key], *spans, checkpoint=checkpoint)
    checkpoint()
    if cues is not None:
        return [cue_totals]
    return [dict(indexed_positions=total) if lengths is None else lengths.report()]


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

    def checkpoint():
        require(not cancel(), "measurement cancelled")
        with view.transaction():
            pass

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
        if video:
            checkpoint()
            scan = changes(data, include_clock=True, checkpoint=checkpoint)
            checkpoint()
        else:
            scan = {}
        records = item["units"]
        if video:
            samples = {tuple(u["span"]) for u in records if u["channel"] == "frame"}
            spans = {tuple(t) for t in scan["clock"]}
            require(samples and samples <= spans, "unresolved frame position")
            _verify_audio(item, data)
            checkpoint()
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
class _Dispatch:
    """Local adapter used only after checking the complete review request."""

    _view: object


def _ticket(owner):
    return getattr(owner._view, "_review_ticket", None)


def _admit(owner):
    ticket = _ticket(owner)
    require(ticket is None or type(owner) is _Dispatch, "use the exact review grant")
    return ticket


@dataclass(frozen=True)
class _Binding:
    project: str
    request: str
    source: str
    location: str
    authority: tuple[str | None, bool]
    selection_hash: str
    payload: bytes
    totals: bytes
    count: int
    report_rows: int
    expiry: _Expiry | None
    review: "Review | None" = None
    strict_cancel: bool = False
    ticket: object | None = field(default=None, repr=False)
    ended: Event = field(default_factory=Event, compare=False, repr=False)

    def check_access(self, view):
        # An explicit cancellation can finish while a read or an owner
        # transaction is returning. Keep the database status checks too.
        self.check_time(view)
        require(not self.ended.is_set(), "frame grant ended")

    def check_source(self, db, doc, view):
        self.check_access(view)
        if self.review is not None:
            self.review.verify(db, doc, lambda: self.check_access(view))

    def check_time(self, view=None):
        if self.expiry is not None:
            self.expiry.check(view)


class _Session:
    def __init__(self, config, *, host_guard=None):
        from cognitive_os.studio import Studio

        self._app = Studio(config)
        self._config = config
        self._host_guard = host_guard
        self._clock = _Clock()
        self._closed = False
        self._issued = {}
        self._measuring = set()
        self._rechecking = set()
        self._identifying = set()
        self._lock = Lock()

    def _ensure_open(self):
        require(not self._closed, "closed report session")

    def _close(self):
        with self._lock:
            self._closed = True
            self._issued.clear()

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
            self._ensure_open()
            b = self._issued.get(request)
        require(
            b
            and b.ticket is _ticket(owner)
            and b.source == owner._view.expected
            and b.location == str(owner._view.root)
            and b.authority == owner._view.authority,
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

    def _active(self):
        # Trusted, read-only host check. Unlike cancellation callbacks this
        # also runs under locks and must not mutate or re-enter this session.
        self._ensure_open()
        if self._host_guard is not None:
            self._host_guard()

    def _expiry(self, owner, expires):
        self._ensure_open()
        _admit(owner)
        return _Expiry(
            self._clock,
            expires,
            owner_clock=_owner_clock(owner._view),
            active=self._active,
        )

    def submit_ranges(
        self,
        owner,
        scope,
        windows,
        *,
        expires,
        separate_windows=False,
        cancel=lambda: False,
    ):
        """Grant one interval per video, or explicitly opt in to independent cuts."""
        deadline = self._expiry(owner, expires)
        return self._submit(
            owner,
            _windows(scope, windows, separate_windows=separate_windows),
            cancel,
            expiry=deadline,
        )

    def submit_duration(
        self,
        owner,
        scope,
        windows,
        *,
        expires,
        separate_windows=False,
        cancel=lambda: False,
    ):
        """Separate grant for aggregate time represented by whole indexed frames."""
        deadline = self._expiry(owner, expires)
        return self._submit(
            owner,
            _windows(scope, windows, separate_windows=separate_windows),
            cancel,
            expiry=deadline,
            duration=True,
        )

    def submit_cues(
        self,
        owner,
        scope,
        windows,
        *,
        channel,
        compare_frames,
        expires,
        allow_channel_presence=False,
        allow_frame_breakdown=False,
        allow_interior_gaps=False,
        separate_windows=False,
        cancel=lambda: False,
    ):
        """Authorize one indexed channel. Frame support needs a separate opt-in."""
        from .cue_windows import Cues

        deadline = self._expiry(owner, expires)
        return self._submit(
            owner,
            _windows(scope, windows, separate_windows=separate_windows),
            cancel,
            expiry=deadline,
            cues=Cues(
                channel,
                compare_frames,
                allow_channel_presence,
                allow_frame_breakdown,
                allow_interior_gaps,
            ),
        )

    def submit_lesson_preview(
        self,
        owner,
        scope,
        first,
        second,
        examples,
        additions,
        cases,
        *,
        expires,
        allow_full_decode=False,
        strict_frames=False,
        compare_modes=False,
        check_removals=False,
        cancel=lambda: False,
    ):
        """Only explicit full-video grants can generate lesson totals on the owner side."""
        from .studio_lessons import Request

        expiry = self._expiry(owner, expires)
        request = Request.freeze(
            scope,
            first,
            second,
            examples,
            additions,
            cases,
            strict_frames,
            allow_full_decode,
            compare_modes,
            check_removals,
        )
        return self._submit(owner, None, cancel, expiry=expiry, summary=request)

    def submit_sound_windows(
        self,
        owner,
        scope,
        item,
        first,
        second,
        *,
        expires,
        allow_full_decode=False,
        cancel=lambda: False,
    ):
        """Compare the local analysis windows of two plans for the same whole movie."""
        from .sound_windows import Comparison

        request = Comparison.freeze(scope, item, first, second, allow_full_decode)
        expiry = self._expiry(owner, expires)
        return self._submit(owner, None, cancel, expiry=expiry, summary=request)

    def _reuse(self, view, prior, cancel):
        # Cancellation belongs to this lookup. Only explicit revoke ends the
        # grant. User callbacks may themselves query Studio or change the project.
        def checkpoint():
            prior.check_access(view)
            stopped = cancel()
            require(
                stopped is False if prior.strict_cancel else not stopped,
                "measurement cancelled",
            )
            prior.check_access(view)

        checkpoint()
        require(not self._status(prior)[1], "frame grant ended")
        checkpoint()
        # The status read or the second callback can outlast a grant, change
        # ownership or retire this report. Check both stores after it.
        with view.transaction() as (db, doc):
            if prior.review is not None:
                require(not self._status(prior)[1], "frame grant ended")
            prior.check_source(db, doc, view)
            require(not self._status(prior)[1], "frame grant ended")
        prior.check_access(view)
        self._ensure_open()
        return prior.request

    def _submit(
        self,
        owner,
        selection,
        cancel,
        *,
        expiry=None,
        duration=False,
        summary=None,
        cues=None,
    ):
        self._ensure_open()
        ticket = _admit(owner)
        callback = cancel
        require(callable(callback))

        def cancel():
            self._ensure_open()
            value = callback()
            self._ensure_open()
            return value

        require(not duration or expiry is not None)
        if cues is not None:
            require(
                not duration
                and summary is None
                and expiry is not None
                and selection is not None
            )
        view = owner._view
        stamp = view.current()
        review = None
        if summary is not None:
            require(
                selection is None
                and not duration
                and expiry is not None
                and callable(cancel)
            )
            expiry.check()
            thread = get_ident()
            with self._lock:
                require(thread not in self._identifying, "already checking")
                self._identifying.add(thread)
            try:
                review, key_data = summary.identity(view, expiry, cancel)
            finally:
                with self._lock:
                    self._identifying.remove(thread)
            identity = [stamp, key_data]
        elif cues is not None:
            expiry.check()
            identity = [
                "indexed-cues/1",
                stamp,
                selection,
                expiry.end,
                cues.channel,
                cues.compare_frames,
                cues.allow_channel_presence,
            ]
            if cues.allow_frame_breakdown:
                identity.append("frame-breakdown/1")
            if cues.allow_interior_gaps:
                identity.append("interior-gaps/1")
        elif expiry is not None:
            expiry.check()
            kind = "indexed-duration/1" if duration else "indexed-frames/1"
            identity = [kind, stamp, selection, expiry.end]
        elif selection is not None:
            identity = ["selected-video-check/1", stamp, selection]
        else:
            identity = ["public-video-check/1", stamp]
        # Handover preserves the content revision, but not the authority to
        # reuse jobs. Even a return to the original path has a new gate.
        # Neither the path nor the gate identity enters Studio.
        location = str(view.root)
        # A protected review gets its own lifetime, even for identical grants.
        # Plain owner calls retain their existing equivalent-selection reuse.
        key = (location, view.authority, digest(encoded(identity)), ticket)
        with self._lock:
            self._ensure_open()
            prior = next(
                (
                    b
                    for b in self._issued.values()
                    if (b.location, b.authority, b.selection_hash, b.ticket) == key
                ),
                None,
            )
            if prior is not None:
                require(prior.source == stamp)
                if prior.expiry is None:
                    return prior.request
                # Refuse recursion without reserving another report slot or
                # blocking a concurrent reader on a different thread.
                lookup = get_ident(), prior.request
                require(lookup not in self._rechecking, "already checking")
                self._rechecking.add(lookup)
            else:
                require(key not in self._measuring, "already measuring")
                require(len(self._issued) + len(self._measuring) < 32, "session budget")
                self._measuring.add(key)
        if prior is not None:
            try:
                return self._reuse(view, prior, cancel)
            finally:
                with self._lock:
                    self._rechecking.remove(lookup)
        try:
            if review is not None:
                from .studio_lessons import inventory, Review

                with view.transaction() as (db, doc):
                    expiry.check()
                    review = Review(review, inventory(db, doc, review, expiry.check))
            if summary is not None:
                rows, count = summary.measure(view, expiry, cancel, review)
            elif expiry is None:
                rows = _measure(view, cancel, selection)
                count = len(rows)
            else:
                rows = _indexed(
                    view, selection, cancel, expiry, duration=duration, cues=cues
                )
                count = len(selection[1])
            if expiry is not None:
                expiry.check()
            with view.transaction() as (db, doc), self._lock:
                self._ensure_open()
                if review is not None:
                    expiry.check()
                    review.verify(db, doc, expiry.check)
                if expiry is not None:
                    expiry.check()
                # Build worker input only after the final source and host checks.
                payload = _csv(rows)
                totals = encoded({key: sum(r[key] for r in rows) for key in rows[0]})
                if expiry is not None:
                    expiry.check()
                # Same title deliberately. Studio's opaque ID is the binding.
                request = uuid4().hex
                require(request not in self._issued)
                project = self._app.project("Public evidence")
                self._app.submit(project, request, "report", payload)
                binding = _Binding(
                    project,
                    request,
                    stamp,
                    location,
                    view.authority,
                    key[2],
                    payload,
                    totals,
                    count,
                    len(rows),
                    expiry,
                    review,
                    ticket=ticket,
                    strict_cancel=summary is not None or cues is not None,
                )
                self._issued[request] = binding
                try:
                    binding.check_time()
                except ValueError:
                    self._app.decide(request, "revoke")
                    raise
            return request
        finally:
            with self._lock:
                self._measuring.remove(key)

    def _status(self, b):
        """Report execution state separately from whether access has ended."""
        with self._app.transaction(False) as db:
            if b.expiry is not None:
                closed = db.execute(
                    "SELECT closed FROM projects WHERE id=?", (b.project,)
                ).fetchone()
                require(closed is not None, "missing report project")
                if closed[0]:
                    return "access_ended", True
            task = self._check(db, b)
            return task["state"], bool(task["revoked"])

    def state(self, owner, request):
        return self._status(self._bound(owner, request))[0]

    def cancel(self, owner, request):
        # Preserve the ability to discard work after the source is withdrawn.
        b = self._bound(owner, request)
        if b.expiry is None:
            return self._app.decide(request, "revoke")

        # Acceptance and revoke are serialized by Studio. If acceptance won,
        # end access through this private one-report project. Its audit stays
        # accepted. Copies that already left the adapter cannot be recalled.
        def accepted(db):
            require(self._check(db, b)["state"] == "accepted", "not accepted")

        if self._status(b)[1]:
            b.ended.set()
            return
        try:
            self._app.decide(request, "revoke")
        except ValueError:
            with self._lock:
                state, ended = self._status(b)
                if not ended:
                    if state != "accepted":
                        raise
                    self._app.close_project(b.project, guard=accepted)
        b.ended.set()

    def _live(self, owner, request, expected):
        b = self._bound(owner, request)
        b.check_access(owner._view)
        if b.review is not None:
            # Refuse a stale phase before any permitted vector is fetched.
            require(
                self._status(b) == (expected, False), "no live " + expected + " report"
            )
        return b

    def run(self, owner, request):
        b = self._live(owner, request, "queued")
        with owner._view.transaction() as (db, doc):
            if b.review is not None:
                require(self._status(b) == ("queued", False), "no repeat execution")
            b.check_source(db, doc, owner._view)
        require(self.state(owner, request) == "queued", "no repeat execution")
        b.check_access(owner._view)
        self._ensure_open()
        self._app.run(request)
        # The worker may have completed a revoke. Return only the terminal
        # status and avoid reopening any owner material for a dead grant.
        if b.ended.is_set():
            return self.state(owner, request)
        try:
            with owner._view.transaction() as (db, doc):
                if b.review is not None or b.ended.is_set():
                    state, ended = self._status(b)
                    if ended or state != "review":
                        return state
                b.check_source(db, doc, owner._view)
            b.check_time(owner._view)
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
                    name: dict(
                        rows=b.report_rows,
                        known_sum=value,
                        missing=0,
                    )
                    for name, value in counts.items()
                }
            ),
            "independent count mismatch",
        )
        return counts

    def accept(self, owner, request):
        b = self._live(owner, request, "review")

        def guard(db):
            task = self._check(db, b)
            self._verify(b, task["output"])
            b.check_time(owner._view)

        with owner._view.transaction() as (db, doc):
            require(self._status(b) == ("review", False))
            b.check_source(db, doc, owner._view)
            suffix, body = self._app.result(request, preview=True)
            require(suffix == "json")
            b.check_access(owner._view)
            self._ensure_open()
            self._app.decide(request, "accept", digest(body), guard=guard)

    def _read(self, owner, request, *, preview):
        phase = "review" if preview else "accepted"
        b = self._live(owner, request, phase)
        with owner._view.transaction() as (db, doc):
            require(self._status(b) == (phase, False), "no " + phase + " result")
            b.check_source(db, doc, owner._view)
            suffix, body = (
                self._app.result(request, preview=True)
                if preview
                else self._app.result(request)
            )
            require(suffix == "json")
            self._ensure_open()
            b.check_access(owner._view)
            report = dict(active_items=b.count, totals=self._verify(b, body))
            if preview or b.expiry is not None:
                require(self._status(b) == (phase, False), "frame grant ended")
        b.check_access(owner._view)
        self._ensure_open()
        return report

    def preview(self, owner, request):
        """Read a pending aggregate without accepting it or enabling teaching."""
        return self._read(owner, request, preview=True)

    def result(self, owner, request):
        return self._read(owner, request, preview=False)

    def reopen(self):
        """Reopen the same live scratch session. No retries or forced takeover."""
        from cognitive_os.studio import Studio

        self._ensure_open()
        self._app = Studio(self._config)


@contextmanager
def session(*, _host_guard=None):
    """No path or executable supplied by a caller or a project."""
    from init_instance import initialize

    with TemporaryDirectory() as name:
        folder = Path(name).resolve()
        setup = initialize(folder / "public")
        jobs = _Session(setup, host_guard=_host_guard)
        try:
            yield jobs
        finally:
            jobs._close()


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


def check_ranges(owner, scope, windows, *, expires, separate_windows=False):
    with session() as jobs:
        request = jobs.submit_ranges(
            owner, scope, windows, expires=expires, separate_windows=separate_windows
        )
        return _finish(jobs, owner, request)


def check_duration(owner, scope, windows, *, expires, separate_windows=False):
    with session() as jobs:
        request = jobs.submit_duration(
            owner, scope, windows, expires=expires, separate_windows=separate_windows
        )
        return _finish(jobs, owner, request)


def check_lessons(
    owner,
    scope,
    first,
    second,
    examples,
    additions,
    cases,
    *,
    expires,
    allow_full_decode=False,
    strict_frames=False,
    compare_modes=False,
):
    """Run the fixed local owner preview through one disposable CPU report."""
    with session() as jobs:
        request = jobs.submit_lesson_preview(
            owner,
            scope,
            first,
            second,
            examples,
            additions,
            cases,
            expires=expires,
            allow_full_decode=allow_full_decode,
            strict_frames=strict_frames,
            compare_modes=compare_modes,
        )
        return _finish(jobs, owner, request)


def check_sound_windows(
    owner, scope, item, first, second, *, expires, allow_full_decode=False
):
    """Compare cut plans using a temporary aggregate-only CPU report."""
    with session() as jobs:
        request = jobs.submit_sound_windows(
            owner,
            scope,
            item,
            first,
            second,
            expires=expires,
            allow_full_decode=allow_full_decode,
        )
        return _finish(jobs, owner, request)
