"""One owner-initiated public trial. No network, interactive prompts or writes to memory."""

from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

from media_lab.portable import (
    HEX,
    digest,
    encoded,
    label,
    number,
    path_check,
    require,
    unique,
)
from . import coverage, indexes
from .project import _Store, _View, _gate


def parse(raw):
    """Local JSON on standard input. Keep item and project names out of argv."""

    require(type(raw) is bytes and 0 < len(raw) <= 65536)
    spec = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(
        type(spec) is dict and set(spec) == {"root", "expected", "grant", "binding"}
    )
    require(type(spec["root"]) is str and Path(spec["root"]).is_absolute())
    require(label(spec["expected"], 128))
    require(type(spec["binding"]) is str and re.fullmatch(HEX, spec["binding"]))
    validate(spec["grant"])
    return spec


def validate(grant):
    require(type(grant) is dict and grant.get("scope") == "public")
    require(number(grant.get("expires"), 1))
    common = {"scope", "kind", "expires", "allow_full_decode"}
    if grant.get("kind") in ("cues", "reel_cues"):
        for option in (
            "allow_channel_presence",
            "allow_frame_breakdown",
            "allow_interior_gaps",
        ):
            if option in grant:
                common.add(option)
                require(type(grant[option]) is bool)
        if grant.get("allow_frame_breakdown"):
            require(grant.get("compare_frames") is True)
        if grant.get("allow_interior_gaps"):
            require(grant.get("allow_frame_breakdown") is True)
    if grant.get("kind") == "duration":
        require(set(grant) == common | {"windows", "separate_windows"})
        require(
            grant["allow_full_decode"] is False
            and type(grant["separate_windows"]) is bool
        )
    elif grant.get("kind") == "cues":
        from .cue_windows import Cues

        require(
            set(grant)
            == common | {"windows", "separate_windows", "channel", "compare_frames"}
        )
        require(grant["allow_full_decode"] is False)
        Cues(grant["channel"], grant["compare_frames"])
        coverage._windows(
            "public", grant["windows"], separate_windows=grant["separate_windows"]
        )
    elif grant.get("kind") == "reel_cues":
        from . import reel_coverage
        from .cue_windows import Cues

        require(
            set(grant)
            == common | {"keys", "windows", "grants", "channel", "compare_frames"}
        )
        require(grant["allow_full_decode"] is False)
        Cues(grant["channel"], grant["compare_frames"])
        reel_coverage._terms("public", grant["keys"], grant["windows"], grant["grants"])
    elif grant.get("kind") == "ordered_frames":
        from . import ordered_frames

        require(set(grant) == common | {"item", "first", "second", "gap_ms"})
        require(grant["allow_full_decode"] is False)
        ordered_frames.request(grant)
    elif grant.get("kind") == "sound":
        from .sound_windows import Comparison

        require(set(grant) == common | {"item", "first", "second"})
        Comparison.freeze(
            "public",
            grant["item"],
            grant["first"],
            grant["second"],
            grant["allow_full_decode"],
        )
    else:
        require(
            grant.get("kind") == "paired" and grant.get("allow_full_decode") is True
        )
        for option in ("check_removals", "check_withheld_errors"):
            if option in grant:
                common.add(option)
                require(type(grant[option]) is bool)
        require(set(grant) == common | {"profiles", "examples", "additions", "cases"})
        require(type(grant["profiles"]) is list and len(grant["profiles"]) == 2)


def _stamp(view, db, grant):
    # A stale-request check in the trusted owner process, never authentication.
    gate = _gate(db)
    require(gate.protected and gate.origin is not None, "upgrade the owner gate first")
    generation = (gate.origin, indexes.retirement(db))
    return digest(
        encoded(["studio-local/1", str(view.root), view.expected, generation, grant])
    )


def prepare(owner, grant):
    """Bind explicit choices at the owner. Never auto-issue a replacement."""
    frozen = deepcopy(grant)
    validate(frozen)
    view = owner._view
    if isinstance(view, _Bound):
        require(encoded(frozen) == encoded(view._grant), "changed review grant")
    with view.transaction() as (db, _):
        binding = _stamp(view, db, frozen)
    return dict(
        root=str(view.root), expected=view.expected, grant=frozen, binding=binding
    )


class _Bound(_View):
    def __init__(self, spec):
        self._grant = deepcopy(spec["grant"])
        self._binding = spec["binding"]
        self._review_ticket = object()
        super().__init__(
            _Store(path_check(spec["root"], directory=True)), spec["expected"]
        )

    @contextmanager
    def _snapshot(self):
        with super()._snapshot() as (db, doc, gate):
            # Reuse the existing consistency lock. Restrict statements before
            # passing this connection to any observation or selection code.
            db.execute("PRAGMA query_only=ON")
            require(db.execute("PRAGMA query_only").fetchone() == (1,))
            require(self._binding == _stamp(self, db, self._grant), "stale request")
            yield db, doc, gate


class _Pending:
    def __init__(self, spec):
        self._view = _Bound(spec)


def _submit(jobs, owner, spec):
    # Never let a partial-review handle enter a free-form measurement. Check
    # before projecting a reel, consulting a profile or opening a source.
    spec = deepcopy(spec)
    validate(spec)
    if isinstance(owner._view, _Bound):
        require(encoded(spec) == encoded(owner._view._grant), "changed review grant")
        owner = coverage._Dispatch(owner._view)
    if spec["kind"] == "duration":
        return jobs.submit_duration(
            owner,
            "public",
            spec["windows"],
            separate_windows=spec["separate_windows"],
            expires=spec["expires"],
        )
    if spec["kind"] == "cues":
        return jobs.submit_cues(
            owner,
            "public",
            spec["windows"],
            channel=spec["channel"],
            compare_frames=spec["compare_frames"],
            allow_channel_presence=spec.get("allow_channel_presence", False),
            allow_frame_breakdown=spec.get("allow_frame_breakdown", False),
            allow_interior_gaps=spec.get("allow_interior_gaps", False),
            separate_windows=spec["separate_windows"],
            expires=spec["expires"],
        )
    if spec["kind"] == "reel_cues":
        from . import reel_coverage

        return reel_coverage.submit_cues(
            jobs,
            owner,
            "public",
            spec["keys"],
            spec["windows"],
            grants=spec["grants"],
            expires=spec["expires"],
            channel=spec["channel"],
            compare_frames=spec["compare_frames"],
            allow_channel_presence=spec.get("allow_channel_presence", False),
            allow_frame_breakdown=spec.get("allow_frame_breakdown", False),
            allow_interior_gaps=spec.get("allow_interior_gaps", False),
        )
    if spec["kind"] == "ordered_frames":
        from . import ordered_frames

        return jobs._submit(
            owner,
            None,
            lambda: False,
            expiry=jobs._expiry(owner, spec["expires"]),
            summary=ordered_frames.request(spec),
        )
    if spec["kind"] == "sound":
        return jobs.submit_sound_windows(
            owner,
            "public",
            spec["item"],
            spec["first"],
            spec["second"],
            expires=spec["expires"],
            allow_full_decode=True,
        )
    from .studio_lessons import Request

    expiry = jobs._expiry(owner, spec["expires"])
    request = Request.from_grant(spec)
    return jobs._submit(owner, None, lambda: False, expiry=expiry, summary=request)


def _withheld(totals):
    """Only for paired reports. The paired grader verifies the per-case subset."""
    costs = {}
    for phase in ("before", "after"):

        def counts(mode):
            row = {
                outcome: totals[f"{mode}_{phase}_{outcome}"]
                for outcome in ("correct", "wrong", "held", "novel_wrong", "novel_held")
            }
            require(
                all(number(n) for n in row.values())
                and sum(row.values()) == totals["cases"]
            )
            return row

        regular, strict = counts("regular"), counts("strict")
        changes = {
            name: regular[name] - strict[name]
            for name in ("correct", "wrong", "novel_wrong")
        }
        require(all(n >= 0 for n in changes.values()))
        require(
            strict["held"] - regular["held"] == changes["correct"] + changes["wrong"]
        )
        require(strict["novel_held"] - regular["novel_held"] == changes["novel_wrong"])
        costs[phase] = dict(
            correct=changes["correct"], wrong=changes["wrong"] + changes["novel_wrong"]
        )
    return costs


def _error_changes(totals):
    """A dropped suggestion is not necessarily a corrected answer."""

    def counts(mode):
        def n(key):
            value = totals[mode + "_" + key]
            require(number(value) and value <= totals["cases"])
            return value

        before = n("before_wrong") + n("before_novel_wrong")
        after = n("after_wrong") + n("after_novel_wrong")
        cleared = n("errors_no_longer_returned")
        delayed = n("wrong_to_held")
        new = n("new_errors")
        corrected = cleared - delayed
        require(0 <= corrected <= min(n("gained"), n("before_wrong")))
        require(before - cleared == after - new >= 0)
        require(before + new <= totals["cases"])
        return dict(
            still_wrong=before - cleared,
            corrected=corrected,
            wrong_to_held=delayed,
            new_errors=new,
        )

    rows = {mode: counts(mode) for mode in ("regular", "strict")}
    require(rows["strict"]["still_wrong"] <= rows["regular"]["still_wrong"])
    return rows


def once(owner, grant, *, decide=None):
    """The optional trusted local UI callback can accept a report only.

    No callback means preview only. Neither choice adopts labels or features.
    Release this request on every return, including an interrupted UI.
    """
    return _once(owner, grant, decide=decide, host_guard=None)


def _once(owner, grant, *, decide, host_guard):
    require(decide is None or callable(decide))
    spec = deepcopy(grant)
    validate(spec)
    view = owner._view
    require(view.authority[1] is True, "protected owner gate required")
    if isinstance(view, _Bound):
        require(encoded(spec) == encoded(view._grant), "changed review grant")
    with coverage.session(_host_guard=host_guard) as jobs:
        task = _submit(jobs, owner, spec)
        try:
            require(jobs.run(owner, task) == "review")
            preview = jobs.preview(owner, task)
            require(all(number(x) for x in preview["totals"].values()))
            finding = spec["kind"]
            if finding == "sound":
                from .sound_windows import validate_counts

                validate_counts(preview["totals"])
            if spec["kind"] == "paired":
                from .joint_control import review

                finding = review(preview["totals"])
            proposal = dict(**preview, finding=finding, committed=False)
            if spec["kind"] == "paired":
                # Derived locally from already permitted counts. Never send
                # more data to the worker or convert withheld answers to wins.
                proposal["withheld_by_strict"] = _withheld(preview["totals"])
                proposal["error_changes"] = _error_changes(preview["totals"])
                if spec.get("check_removals", False):
                    proposal["fragile_gain_detected"] = any(
                        preview["totals"][m + "_fragile_gain"]
                        for m in ("regular", "strict")
                    )
            state = "preview_only"
            if decide is not None:
                choice = decide(deepcopy(proposal))
                require(type(choice) is bool, "invalid review decision")
                if choice:
                    jobs.accept(owner, task)
                    require(jobs.result(owner, task) == preview)
                    state = "report_accepted"
                else:
                    return dict(status="declined", committed=False)
            return dict(status=state, **proposal)
        finally:
            jobs.cancel(owner, task)


def command(src, out):
    try:
        spec = parse(src.read(65537))
        owner = _Pending(spec)
        report = once(owner, spec["grant"])
    except (Exception, KeyboardInterrupt):
        # Fixed public rejection. Never print arbitrary exception text, a local
        # path, selection, label, binding, request identifier or model output.
        print('{"status":"rejected"}', file=out)
        return 2
    print(json.dumps(report, allow_nan=False, sort_keys=True), file=out)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 1 or sys.stdin.isatty():
        print(
            "Use a local redirected JSON request on stdin. Preview only.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    raise SystemExit(command(sys.stdin.buffer, sys.stdout))
