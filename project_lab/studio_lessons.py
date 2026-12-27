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
    risk = bool(row["lost"] or row["new_errors"])
    require(report["regression_detected"] is risk)
    row["regression_detected"] = int(risk)
    return row


@dataclass(frozen=True)
class Request:
    scope: str
    profiles: tuple
    groups: tuple
    strict: bool

    @classmethod
    def freeze(
        cls, scope, first, second, examples, additions, cases, strict, allow_full_decode
    ):
        require(allow_full_decode is True, "full video access required")
        require(label(scope, 64) and type(strict) is bool and first != second)
        profiles = (indexes._hex(first), indexes._hex(second))
        seen = set()
        base = tuple(sorted(scenes._rows(examples, True, seen)))
        extra = tuple(sorted(scenes._rows(additions, True, seen, minimum=1)))
        tests = tuple(scenes._rows(cases, True, seen, minimum=1))
        require(len(base) + len(extra) <= 32, "combined source budget")
        return cls(scope, profiles, (base, extra, tests), strict)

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
            "scene-summary/2",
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
            expected_binding=None,
            expected_index=review.token,
            expected_selection=review.selection,
            cancel=cancel,
            studio_expiry=expiry,
        )
        require(report["receipt"] == view.expected)
        return [counters(report, len(self.groups[-1]))], sum(map(len, self.groups))
