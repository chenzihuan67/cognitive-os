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


def _order_counts(spec, totals):
    from fractions import Fraction
    from .ordered_frames import request

    require(set(totals) == {"both_windows", "within_gap"})
    require(all(number(x) for x in totals.values()))
    require(totals["within_gap"] <= totals["both_windows"] <= 1)
    if not totals["both_windows"]:
        return
    # A complete frame in each cut bounds the closest possible distance.
    # At the lower bound equality is possible, not mandatory.
    order = request(spec)
    (start, stop), (left, right) = order.spans
    limit = Fraction(order.gap_ms, 1000)
    if totals["within_gap"]:
        require(Fraction(*left) - Fraction(*stop) <= limit)
    else:
        require(limit < Fraction(*right) - Fraction(*start))


def _cue_counts(spec, totals, active):
    """Only allow the projections selected for this particular review."""
    require(all(number(v) for v in totals.values()))
    require(type(spec["compare_frames"]) is bool)
    for flag in (
        "allow_channel_presence",
        "allow_frame_breakdown",
        "allow_interior_gaps",
    ):
        require(type(spec.get(flag, False)) is bool)
    keys = {"indexed_cues"}
    if spec["compare_frames"]:
        keys.add("frame_covered_cues")
    if spec.get("allow_frame_breakdown"):
        require(
            spec["allow_frame_breakdown"] is True and spec["compare_frames"] is True
        )
        keys.update(("partial_frame_cues", "unobserved_cues"))
    if spec.get("allow_interior_gaps"):
        require(
            spec["allow_interior_gaps"] is True
            and spec.get("allow_frame_breakdown") is True
        )
        keys.add("interior_gap_cues")
    presence = spec.get("allow_channel_presence", False)
    categories = ("items_with_match", "items_without_match", "items_without_rows")
    if presence:
        keys.update(categories)
    require(set(totals) == keys)
    if presence:
        hits = totals["items_with_match"]
        cues = totals["indexed_cues"]
        require(number(active, 1) and sum(totals[k] for k in categories) == active)
        require(hits <= cues and bool(hits) == bool(cues))
        if spec["kind"] == "cues" and "windows" in spec:
            require(active == len({row[0] for row in spec["windows"]}))
        if spec["kind"] == "reel_cues" and "keys" in spec:
            # Unused declared clips do not contribute to any category.
            require(active <= len(spec["keys"]))
    if spec["compare_frames"]:
        require(totals["frame_covered_cues"] <= totals["indexed_cues"])
        if spec.get("allow_frame_breakdown"):
            require(
                totals["frame_covered_cues"]
                + totals["partial_frame_cues"]
                + totals["unobserved_cues"]
                == totals["indexed_cues"]
            )
        if spec.get("allow_interior_gaps"):
            require(totals["interior_gap_cues"] <= totals["unobserved_cues"])


def _duration_bounds(spec, totals):
    """Use only the granted cuts. No access to assets or the frame index."""
    from fractions import Fraction

    require(
        type(totals) is dict
        and set(totals)
        == {
            f"{name}_ns_{side}"
            for name in ("covered", "unrepresented")
            for side in ("floor", "ceil")
        }
    )
    require(all(number(n) for n in totals.values()))
    _, groups = coverage._windows(
        spec["scope"], spec["windows"], separate_windows=spec["separate_windows"]
    )
    span = Fraction()
    for _, cuts in groups:
        for a, b in cuts:
            span = coverage._Duration._add(span, Fraction(*b) - Fraction(*a))
    require(0 < span <= 128 * 120)
    low = high = 0
    for name in ("covered", "unrepresented"):
        a, b = totals[name + "_ns_floor"], totals[name + "_ns_ceil"]
        require(b - a in (0, 1))
        low += a
        high += b
    # Exact ticks are singletons. Any nonintegral component makes both
    # endpoints of the sum unattainable, even if the total is integral.
    ns = span * 1_000_000_000
    require(low == ns == high or low < ns < high)


def _harm_range(row, changes):
    """Min/max distinct harmed questions for one rule, without case IDs.

    row(name) returns an approved counter. A known question can be
    correct, wrong or held. A novel one can only be wrong or held.
    """
    before, after = row("before_novel_wrong"), row("after_novel_wrong")
    novel = before + row("before_novel_held")
    require(novel == after + row("after_novel_held"))

    # Gains come from corrected errors or from known questions held before.
    corrected = changes["corrected"]
    spare = row("before_held") - (row("gained") - corrected)
    require(spare >= 0)
    # Partition persistent errors. Novel errors can overlap only within
    # the same fixed group, and must overlap when their union would overflow.
    persistent = changes["still_wrong"]
    low = max(0, persistent - min(before, after))
    high = min(
        row("before_wrong") - corrected, persistent - max(0, before + after - novel)
    )
    require(low <= high)

    # Every known error after the trial was persistent, a formerly correct
    # answer, or one of the remaining held questions. Only formerly correct
    # answers appear in BOTH losses and new errors.
    wrong = row("after_wrong")
    min_both = max(0, wrong - high - spare)
    max_both = min(row("lost"), wrong - low)
    require(min_both <= max_both)
    listed = row("lost") + row("new_errors")
    return listed - max_both, listed - min_both


def _joint_removals(row, joint):
    """Strict may abstain, never invent an answer under any omission."""
    regular = row["regular_gained"] - joint
    strict = row["strict_gained"] - joint
    fragile = row["regular_fragile_gain"]
    other = row["strict_fragile_gain"]
    wrong = row["regular_gain_lost_to_wrong"]
    strict_wrong = row["strict_gain_lost_to_wrong"]
    # Discount all nonshared gains before comparing the shared subset.
    # On a shared gain, regular held-only implies strict held-only.
    require(fragile <= regular + other and strict_wrong <= strict + wrong)
    require(fragile - wrong <= regular + other - strict_wrong)


def _trial_counts(spec, totals):
    """Check grant and shared count identities before deciding or rendering."""
    from .studio_lessons import _OUTCOMES, _EFFECTS, validate_returns

    require(type(totals) is dict and all(number(v) for v in totals.values()))
    modes = ("regular", "strict")
    phases = ("before", "after")
    removals = spec.get("check_removals", False)
    returns = spec.get("check_withheld_errors", False)
    require(type(removals) is bool and type(returns) is bool)
    allowed = {
        "cases",
        "joint_gained",
        "one_mode_gained",
        "regression_detected",
        "harmed_cases",
    }
    for mode in modes:
        allowed.update(
            f"{mode}_{phase}_{key}"
            for phase in phases
            for key in (*_OUTCOMES, "answered")
        )
        allowed.update(
            f"{mode}_{key}"
            for key in (*_EFFECTS, "wrong_to_held", "regression_detected")
        )
        if removals:
            allowed.update((mode + "_fragile_gain", mode + "_gain_lost_to_wrong"))
    if returns:
        allowed.update(("returned_errors", "affected_omissions"))
    require(set(totals) == allowed and 0 < totals["cases"] <= 32)
    # One question can be wrong under more than one omission.
    require(all(totals[k] <= totals["cases"] for k in allowed - {"affected_omissions"}))
    if removals or returns:
        additions = spec.get("additions")
        require(type(additions) is list and 1 <= len(additions) <= 32)
    withheld = _withheld(totals)
    errors = _error_changes(totals)
    n = totals["cases"]
    if "cases" in spec:
        require(n == len(spec["cases"]))
    gains = []
    harms = []
    ranges = {}
    for mode in modes:

        def count(name):
            return totals[mode + "_" + name]

        for phase in phases:
            prefix = phase + "_"
            require(
                count(prefix + "answered")
                == n - count(prefix + "held") - count(prefix + "novel_held")
            )
        gained, lost, new = count("gained"), count("lost"), count("new_errors")
        require(count("before_correct") - lost == count("after_correct") - gained >= 0)
        require(count("regression_detected") == int(bool(lost or new)))
        gains.append(gained)
        harms.extend((lost, new))
        ranges[mode] = _harm_range(count, errors[mode])
        if removals:
            fragile, wrong = count("fragile_gain"), count("gain_lost_to_wrong")
            require(wrong <= fragile <= gained)
            if len(additions) == 1:
                require(fragile == gained and wrong == errors[mode]["corrected"])
    if returns:
        validate_returns(totals, totals, len(additions))
    joint, one, harm = (
        totals["joint_gained"],
        totals["one_mode_gained"],
        totals["harmed_cases"],
    )
    require(joint <= min(gains) and 2 * joint + one == sum(gains))
    # A strict-only loss was correct under regular both times. A
    # strict-only new error was already wrong under regular. These two
    # groups and the cases harmed under regular are pairwise disjoint.
    lost, new, strict_lost, strict_new = harms
    extra_lost = max(0, strict_lost - lost)
    extra_wrong = max(0, strict_new - new)
    regular_min, regular_max = ranges["regular"]
    strict_min, strict_max = ranges["strict"]
    can_lose = (
        totals["regular_before_correct"]
        - lost
        - (totals["strict_before_correct"] - strict_lost)
        - (gains[1] - joint)
    )
    can_err = errors["regular"]["still_wrong"] - errors["strict"]["still_wrong"]
    require(can_err <= withheld["before"]["wrong"] + withheld["after"]["wrong"])
    if returns and len(additions) == 1:
        # Returned errors were strict errors before and held after.
        can_err -= totals["returned_errors"]
    require(extra_lost <= can_lose and extra_wrong <= can_err)
    require(
        max(strict_min, regular_min + extra_lost + extra_wrong)
        <= harm
        <= min(
            strict_max + regular_max,
            regular_max + min(strict_lost, can_lose) + min(strict_new, can_err),
        )
    )
    if removals:
        _joint_removals(totals, joint)
    require(errors["strict"]["corrected"] <= min(joint, errors["regular"]["corrected"]))
    # Strict can withhold but cannot replace an answer. A gain under
    # either rule precludes a loss or a new error under the other.
    require(
        joint + one + harm <= n and totals["regression_detected"] == int(bool(harm))
    )
    return withheld, errors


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
            require(
                type(preview) is dict and set(preview) == {"active_items", "totals"}
            )
            require(
                number(preview["active_items"], 1) and type(preview["totals"]) is dict
            )
            require(all(number(x) for x in preview["totals"].values()))
            finding = spec["kind"]
            if finding in ("cues", "reel_cues"):
                _cue_counts(spec, preview["totals"], preview["active_items"])
            elif finding == "ordered_frames":
                _order_counts(spec, preview["totals"])
            elif finding == "duration":
                _duration_bounds(spec, preview["totals"])
            elif finding == "sound":
                from .sound_windows import validate_counts

                validate_counts(preview["totals"])
            if spec["kind"] == "paired":
                from .joint_control import review

                require(
                    preview["active_items"]
                    == sum(len(spec[k]) for k in ("examples", "additions", "cases"))
                )
                withheld, errors = _trial_counts(spec, preview["totals"])
                finding = review(preview["totals"])
            # Reel projections may use fewer items than the declared list.
            # Compare to this live, owner-bound job without reopening a clip.
            binding = jobs._bound(owner, task)
            require(
                preview["active_items"] == binding.count
                and encoded(preview["totals"]) == binding.totals,
                "owner preview changed",
            )
            proposal = dict(**preview, finding=finding, committed=False)
            if spec["kind"] == "paired":
                # Derived locally from already permitted counts. Never send
                # more data to the worker or convert withheld answers to wins.
                proposal["withheld_by_strict"] = withheld
                proposal["error_changes"] = errors
                if spec.get("check_removals", False):
                    proposal["fragile_gain_detected"] = any(
                        preview["totals"][m + "_fragile_gain"]
                        for m in ("regular", "strict")
                    )
            # The direct API can also be called without the Studio panel.
            # Recheck the source revision and retirement fence immediately
            # before delivery. Never hold an owner lock across a callback.
            binding.check_time(view)
            with view.transaction() as (db, _):
                if binding.review is not None:
                    require(
                        indexes.review_generation(db)
                        == binding.review.selection.generation,
                        "lesson index changed",
                    )
                require(jobs._status(binding) == ("review", False))
            binding.check_time(view)
            require(not binding.ended.is_set())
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
