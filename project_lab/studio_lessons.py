"""Owner's temporary lesson report. The CPU job sees only fixed counters."""

from dataclasses import dataclass

from media_lab.portable import label, number, require
from . import indexes, lesson_preview, scenes

_OUTCOMES = ("correct", "wrong", "held", "novel_held", "novel_wrong")
_EFFECTS = ("lost", "gained", "new_errors", "errors_no_longer_returned")


def inventory(db, doc, selection, check):
    """Hash only the granted observations. A retirement ends older grants."""
    return selection.snapshot(db, doc, check)["inventory"]


@dataclass(frozen=True)
class Review:
    selection: lesson_preview.Selection
    selected_digest: str

    @property
    def token(self):
        return lesson_preview.index_tag(self.selection.generation, self.selected_digest)

    def verify(self, db, doc, check):
        require(
            self.selected_digest == inventory(db, doc, self.selection, check),
            "lesson index changed",
        )


def counters(report, count):
    """Refuse unexpected values rather than passing dynamic fields to CSV."""
    require(
        report["committed"] is False
        and type(report["model_calls"]) is int
        and report["model_calls"] == 0
        and number(count, 1)
        and count <= 32
    )
    row = {"cases": count}
    for phase in ("before", "after"):
        outcomes = report[phase]
        require(
            set(outcomes) == set(_OUTCOMES)
            and all(number(n) for n in outcomes.values())
        )
        require(sum(outcomes.values()) == count)
        for name in _OUTCOMES:
            row[phase + "_" + name] = outcomes[name]
    effects = report["changes"]
    require(set(effects) == set(_EFFECTS))
    for name in _EFFECTS:
        positions = effects[name]
        require(
            type(positions) is list
            and len(positions) <= count
            and all(number(i) and i < count for i in positions)
            and len(set(positions)) == len(positions)
        )
        row[name] = len(positions)
    require(not set(effects["lost"]).intersection(effects["gained"]))
    require(
        not set(effects["new_errors"]).intersection(
            effects["errors_no_longer_returned"]
        )
    )
    require(row["after_correct"] - row["before_correct"] == row["gained"] - row["lost"])
    require(
        row["after_wrong"]
        + row["after_novel_wrong"]
        - row["before_wrong"]
        - row["before_novel_wrong"]
        == row["new_errors"] - row["errors_no_longer_returned"]
    )
    # Matching net totals alone would also accept impossible swaps, e.g.
    # claiming a lost and a gained answer on entirely unanswered cases.
    require(
        row["before_novel_held"] + row["before_novel_wrong"]
        == row["after_novel_held"] + row["after_novel_wrong"]
    )
    for phase, correct, wrong in (
        ("before", "lost", "errors_no_longer_returned"),
        ("after", "gained", "new_errors"),
    ):
        require(not set(effects[correct]).intersection(effects[wrong]))
        require(row[correct] <= row[phase + "_correct"])
        require(row[wrong] <= row[phase + "_wrong"] + row[phase + "_novel_wrong"])
        row[phase + "_answered"] = (
            count - row[phase + "_held"] - row[phase + "_novel_held"]
        )
    # Rows that switch from correct to wrong (or the reverse) appear
    # in both lists. All other changed rows must consume a held slot.
    lost, gained, new, removed = (set(effects[k]) for k in _EFFECTS)
    require(len((new - lost) | (gained - removed)) <= count - row["before_answered"])
    require(len((lost - new) | (removed - gained)) <= count - row["after_answered"])
    require(
        len(lost & new) <= row["after_wrong"]
        and len(gained & removed) <= row["before_wrong"]
    )
    require(
        len(lost - new) <= row["after_held"]
        and len(gained - removed) <= row["before_held"]
    )
    # An error from a previously held answer must fit the same group
    # at both ends. Correct answers only exist in the known group.
    known = min(
        row["before_held"] - len(gained - removed),
        row["after_wrong"] - len(lost & new),
    )
    novel = min(row["before_novel_held"], row["after_novel_wrong"])
    require(len(new - lost) <= known + novel)
    delta = row["after_novel_wrong"] - row["before_novel_wrong"]
    require(-len(removed - gained) <= delta <= len(new - lost))
    risk = bool(row["lost"] or row["new_errors"])
    require(report["regression_detected"] is risk)
    row["regression_detected"] = int(risk)
    return row


def _check_positions(sides, row):
    """Strict can hide an answer but never substitute a different one.

    A strict-only change must refer to an answer that persisted under
    regular. Changes on other questions cannot supply these slots.
    Keep all positions on the owner side.
    """
    regular, strict = sides["regular"], sides["strict"]
    reserved = set().union(*regular.values())
    for kind, left, entered in (
        ("correct", "lost", "gained"),
        ("wrong", "errors_no_longer_returned", "new_errors"),
    ):
        extra = (strict[left] - regular[left]) | (strict[entered] - regular[entered])
        require(reserved.isdisjoint(extra), "inconsistent paired positions")
        # A stable regular answer cannot be both correct and wrong.
        reserved.update(extra)

        def retained(mode):
            before = row[mode + "_before_" + kind]
            if kind == "wrong":
                before += row[mode + "_before_novel_wrong"]
            return before - row[mode + "_" + left]

        require(
            len(extra) + retained("strict") <= retained("regular"),
            "insufficient persistent answers",
        )


def _check_novel_positions(sides, row):
    """Can the same questions supply the novel counts at both stages?

    After the coarse position check, only three paired states can be
    novel: both wrong, only regular wrong, or both held. Any transition
    involving a correct answer must be left for known questions.
    """

    def demand(phase):
        regular = row[f"regular_{phase}_novel_wrong"]
        strict = row[f"strict_{phase}_novel_wrong"]
        held = row[f"regular_{phase}_novel_held"]
        require(regular + held == strict + row[f"strict_{phase}_novel_held"])
        return strict, regular - strict, held

    before, after = demand("before"), demand("after")
    require(sum(before) == sum(after))
    if not sum(before):
        return

    regular, strict = sides["regular"], sides["strict"]
    gained, lost = regular["gained"], regular["lost"]
    cleared, new = regular["errors_no_longer_returned"], regular["new_errors"]
    stopped, started = strict["errors_no_longer_returned"], strict["new_errors"]
    # Each strict-only change consumes a persistent regular mistake.
    hidden, revealed = len(stopped - cleared), len(started - new)
    both = row["strict_before_wrong"] + row["strict_before_novel_wrong"] - len(stopped)
    persistent = (
        row["regular_before_wrong"] + row["regular_before_novel_wrong"] - len(cleared)
    )
    held = row["regular_before_held"] + row["regular_before_novel_held"]
    capacity = (
        (both, hidden, len((cleared & stopped) - gained)),
        (
            revealed,
            persistent - both - hidden - revealed,
            len(cleared - stopped - gained),
        ),
        (
            len((new & started) - lost),
            len(new - started - lost),
            held - len((gained - cleared) | (new - lost)),
        ),
    )
    require(all(n >= 0 for group in capacity for n in group))
    # Integral flow from before to after through these nine capacities.
    # For each nonempty set of source rows, cap each destination by its
    # demand. These seven cuts suffice, with no assignment of identities.
    for mask in range(1, 8):
        subset = [i for i in range(3) if mask & (1 << i)]
        available = sum(
            min(limit, sum(capacity[i][j] for i in subset))
            for j, limit in enumerate(after)
        )
        require(
            sum(before[i] for i in subset) <= available, "inconsistent novel positions"
        )


def joint(report, count):
    """Never hide new errors behind a net improvement or count one case twice."""
    result = {"cases": count}
    sides = {}
    for mode in ("regular", "strict"):
        metrics = report[mode]
        row = counters(
            dict(
                **metrics,
                committed=report["committed"],
                model_calls=report["model_calls"],
            ),
            count,
        )
        result.update({mode + "_" + k: v for k, v in row.items() if k != "cases"})
        sides[mode] = {k: set(v) for k, v in metrics["changes"].items()}
    for phase in ("before", "after"):
        for key in ("correct", "wrong", "novel_wrong"):
            field = f"_{phase}_{key}"
            require(result["strict" + field] <= result["regular" + field])
    _check_positions(sides, result)
    _check_novel_positions(sides, result)
    a, b = sides.values()
    harmed = set()
    for mode, side in sides.items():
        harmed.update(side["lost"] | side["new_errors"])
        result[mode + "_wrong_to_held"] = len(
            side["errors_no_longer_returned"] - side["gained"]
        )
    result["harmed_cases"] = len(harmed)
    result["joint_gained"] = len(a["gained"] & b["gained"])
    result["one_mode_gained"] = len(a["gained"] ^ b["gained"])
    result["regression_detected"] = int(bool(harmed))
    return result


@dataclass(frozen=True)
class Request:
    scope: str
    profiles: tuple
    groups: tuple
    strict: bool
    compare_modes: bool = False
    check_removals: bool = False
    check_withheld_errors: bool = False

    @classmethod
    def from_grant(cls, spec):
        """Bind the exact paired choices of a validated owner request."""
        require(spec["kind"] == "paired" and spec["scope"] == "public")
        return cls.freeze(
            "public",
            *spec["profiles"],
            spec["examples"],
            spec["additions"],
            spec["cases"],
            False,
            spec["allow_full_decode"],
            True,
            spec.get("check_removals", False),
            spec.get("check_withheld_errors", False),
        )

    @classmethod
    def freeze(
        cls,
        scope,
        first,
        second,
        examples,
        additions,
        cases,
        strict,
        allow_full_decode,
        compare_modes=False,
        check_removals=False,
        check_withheld_errors=False,
    ):
        lesson_preview._review_tag(compare_modes, check_removals, check_withheld_errors)
        require(type(compare_modes) is bool and not (compare_modes and strict))
        require(allow_full_decode is True, "full video access required")
        require(label(scope, 64) and type(strict) is bool and first != second)
        profiles = (indexes._hex(first), indexes._hex(second))
        seen = set()
        base = tuple(sorted(scenes._rows(examples, True, seen)))
        extra = tuple(sorted(scenes._rows(additions, True, seen, minimum=1)))
        tests = tuple(scenes._rows(cases, True, seen, minimum=1))
        require(len(base) + len(extra) <= 32, "combined source budget")
        return cls(
            scope,
            profiles,
            (base, extra, tests),
            strict,
            compare_modes,
            check_removals,
            check_withheld_errors,
        )

    def identity(self, view, expiry, cancel):
        # Observe the retirement generation before calling owner code. An
        # early cancellation must not open the feature cache, nor may a
        # callback silently replace the original index we are about to read.
        with view.transaction() as (db, doc):
            expiry.check()
            selection = lesson_preview.Selection.choose(
                db,
                doc,
                self.scope,
                self.profiles,
                [row for group in self.groups for row in group],
            )
            generation = selection.generation
        expiry.check()
        require(cancel() is False, "lesson preview cancelled")
        with view.transaction() as (db, doc):
            expiry.check()
            require(indexes.review_generation(db) == generation, "lesson index changed")
        # Look up an existing (possibly cancelled) grant before reading vectors.
        return selection, [
            "scene-summary/"
            + lesson_preview._review_tag(
                self.compare_modes, self.check_removals, self.check_withheld_errors
            ),
            self.scope,
            self.profiles,
            self.groups,
            self.strict,
            expiry.end,
            generation,
        ]

    def measure(self, view, expiry, cancel, review):
        expires = expiry.end // 1_000_000_000
        # Reconstruct from the frozen grant, never from the returned report.
        expected = lesson_preview.report_binding(
            lesson_preview._review_tag(
                self.compare_modes, self.check_removals, self.check_withheld_errors
            ),
            review.selection.generation,
            self.scope,
            review.selected_digest,
            view.expected,
            self.profiles,
            self.groups,
            self.strict,
            [["expires", expires]],
        )
        report = lesson_preview.preview(
            view,
            self.scope,
            *self.profiles,
            *(list(g) for g in self.groups),
            allow_full_decode=True,
            expires=expires,
            strict_frames=self.strict,
            compare_modes=self.compare_modes,
            check_removals=self.check_removals,
            check_withheld_errors=self.check_withheld_errors,
            expected_binding=expected,
            expected_index=review.token,
            expected_selection=review.selection,
            cancel=cancel,
            studio_expiry=expiry,
        )

        def checkpoint():
            # The completed report does not extend the host or lesson grant.
            expiry.check()
            with view.transaction() as (db, _):
                require(
                    indexes.review_generation(db) == review.selection.generation,
                    "lesson index changed",
                )
            expiry.check()

        checkpoint()
        require(
            type(report) is dict
            and report.get("receipt") == view.expected
            and report.get("binding") == expected,
            "lesson report changed",
        )
        score = joint if self.compare_modes else counters
        row = score(report, len(self.groups[-1]))
        if self.compare_modes:
            checkpoint()
        if self.check_removals:
            for mode in ("regular", "strict"):
                changes = report["removals"][mode]
                dropped = changes["fragile_gain"]
                mistaken = changes["gain_lost_to_wrong"]
                require(
                    number(dropped)
                    and number(mistaken)
                    and mistaken <= dropped <= row[mode + "_gained"]
                )
                row[mode + "_fragile_gain"] = dropped
                row[mode + "_gain_lost_to_wrong"] = mistaken
        if self.check_withheld_errors:
            counts = report["withheld_errors"]
            require(set(counts) == {"returned_errors", "affected_omissions"})
            if len(self.groups[1]) == 1:
                # The only omission restores the baseline. A strict error
                # returns precisely when it disappeared under strict but
                # remained an error under regular on the same question.
                key = "errors_no_longer_returned"
                cleared = set(report["strict"]["changes"][key])
                persistent = cleared.difference(report["regular"]["changes"][key])
                require(counts["returned_errors"] == len(persistent))
            row.update(counts)
        if self.compare_modes:
            paired_counts(
                row,
                cases=len(self.groups[-1]),
                additions=len(self.groups[1]),
                removals=self.check_removals,
                returns=self.check_withheld_errors,
            )
        return [row], sum(map(len, self.groups))


def validate_returns(row, counts, additions):
    returned, affected = counts["returned_errors"], counts["affected_omissions"]
    withheld = sum(
        row["regular_after_" + key] - row["strict_after_" + key]
        for key in ("wrong", "novel_wrong")
    )
    require(number(returned) and number(affected) and number(additions, 1))
    require(
        returned <= withheld
        and affected <= additions
        and bool(returned) == bool(affected)
    )
    if additions == 1:
        # The only omission equals the baseline. Returned errors must be
        # among the strict baseline errors whose answers are now withheld.
        require(returned <= row["strict_wrong_to_held"])

        # Let R and S be the regular and strict sets of wrong answers.
        # S is a subset of R in each phase. Persistent R minus persistent
        # S consists of the returns plus persistent errors that strict
        # already withheld before the addition. No case IDs are needed.
        def before(mode):
            return row[mode + "_before_wrong"] + row[mode + "_before_novel_wrong"]

        def persistent(mode):
            return before(mode) - row[mode + "_errors_no_longer_returned"]

        excess = persistent("regular") - persistent("strict")
        prior_gap = before("regular") - before("strict")
        require(0 <= excess - returned <= prior_gap)


def withheld_counts(totals):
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


def error_changes(totals):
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


def paired_counts(totals, *, cases, additions, removals, returns):
    """Check aggregate feasibility before worker submission and owner use.

    Only the two independent permissions and group sizes are needed.
    """
    from . import trial_overlap

    require(type(totals) is dict and all(number(v) for v in totals.values()))
    modes = ("regular", "strict")
    phases = ("before", "after")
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
        require(number(additions, 1) and additions <= 32)
    withheld = withheld_counts(totals)
    errors = error_changes(totals)
    n = totals["cases"]
    if cases is not None:
        require(number(cases, 1) and n == cases)
    gains = []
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
        if removals:
            fragile, wrong = count("fragile_gain"), count("gain_lost_to_wrong")
            require(wrong <= fragile <= gained)
            if additions == 1:
                require(fragile == gained and wrong == errors[mode]["corrected"])
    if returns:
        validate_returns(totals, totals, additions)
    joint, one, harm = (
        totals["joint_gained"],
        totals["one_mode_gained"],
        totals["harmed_cases"],
    )
    require(joint <= min(gains) and 2 * joint + one == sum(gains))
    returned = totals["returned_errors"] if returns and additions == 1 else None
    trial_overlap.validate(totals, errors, returned)
    if removals:
        _joint_removals(totals, joint)
    # Strict can withhold but cannot replace an answer. A gain under
    # either rule precludes a loss or a new error under the other.
    require(
        joint + one + harm <= n and totals["regression_detected"] == int(bool(harm))
    )
    return withheld, errors
