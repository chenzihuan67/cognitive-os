"""Owner's temporary lesson report. The CPU job sees only fixed counters."""

from dataclasses import dataclass

from media_lab.portable import label, number, require
from . import indexes, lesson_preview, scenes

_OUTCOMES = ("correct", "wrong", "held", "novel_held", "novel_wrong")
_EFFECTS = ("lost", "gained", "new_errors", "errors_no_longer_returned")


def inventory(db, doc, selection, check):
    """Hash only the granted observations. A retirement ends older grants."""
    return lesson_preview.index_tag(
        selection.generation, selection.snapshot(db, doc, check)
    )


@dataclass(frozen=True)
class Review:
    selection: lesson_preview.Selection
    token: str

    def verify(self, db, doc, check):
        require(
            self.token == inventory(db, doc, self.selection, check),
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
    delta = row["after_novel_wrong"] - row["before_novel_wrong"]
    require(-len(removed - gained) <= delta <= len(new - lost))
    risk = bool(row["lost"] or row["new_errors"])
    require(report["regression_detected"] is risk)
    row["regression_detected"] = int(risk)
    return row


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
        report = lesson_preview.preview(
            view,
            self.scope,
            *self.profiles,
            *(list(g) for g in self.groups),
            allow_full_decode=True,
            expires=expiry.end // 1_000_000_000,
            strict_frames=self.strict,
            compare_modes=self.compare_modes,
            check_removals=self.check_removals,
            check_withheld_errors=self.check_withheld_errors,
            expected_binding=None,
            expected_index=review.token,
            expected_selection=review.selection,
            cancel=cancel,
            studio_expiry=expiry,
        )
        require(report["receipt"] == view.expected)
        score = joint if self.compare_modes else counters
        row = score(report, len(self.groups[-1]))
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
            validate_returns(row, counts, len(self.groups[1]))
            row.update(counts)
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
