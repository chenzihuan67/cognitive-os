"""Resolve open joint counts from sealed public clocks and archived votes.

Offline CLI only. No examples, clip names, question keys or removal rankings
are returned. Never run the timing observer in an interactive Studio.
"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require, unique
from . import omission_review as omissions
from . import sampling_replay as replay

STUDY = "b2005cdecc1dc454e5b8b9cad160621ff16c1b478a66a95ed43df12665574b81"


def _saved(name):
    return json.loads(read(Path(__file__).with_name(name)), object_pairs_hook=unique)


def _marker(kind, source, *dependencies):
    files = [__file__, *(module.__file__ for module in dependencies)]
    methods = [digest(read(Path(f)).replace(b"\r\n", b"\n")) for f in files]
    return digest(encoded(["public-scope/2", kind, source, methods]))


def _flags(statuses):
    require(statuses)
    return {
        "error": bool(statuses.intersection(replay.ORDER)),
        "witness": "witnessed" in statuses,
        "held": bool(
            statuses.intersection(
                {"interior_gap", "missing_overlap", "missing_separate"}
            )
        ),
    }


def by_clip(rows):
    counts = Counter(
        clips=0,
        error_before=0,
        error_after=0,
        error_cleared=0,
        witness_and_error=0,
        held_before=0,
        held_after=0,
        hold_cleared=0,
        corrected_pair_present=0,
        corrected_but_still_wrong=0,
    )
    for pairs in rows:
        old = _flags({a for a, _ in pairs})
        new = _flags({b for _, b in pairs})
        corrected = any(a in replay.ORDER and b == "witnessed" for a, b in pairs)
        counts.update(
            clips=1,
            error_before=old["error"],
            error_after=new["error"],
            error_cleared=old["error"] and not new["error"],
            witness_and_error=new["witness"] and new["error"],
            held_before=old["held"],
            held_after=new["held"],
            hold_cleared=old["held"] and not new["held"],
            corrected_pair_present=corrected,
            corrected_but_still_wrong=corrected and new["error"],
        )
    return dict(counts)


def timing(data, clocks, seal=None):
    study = replay.study
    require(study.action_windows.MODES == replay.MODES)
    marker = _marker("timing", replay.PREVIOUS, replay, study)
    if seal is None:
        require(study.run(data, clocks)["seal"] == replay.PREVIOUS)
        return dict(seal=marker)
    require(marker == seal, "unsealed timing")
    # The original traversal opens one pair of action windows per clip.
    # Keep only a set of status changes per clip, never the timestamps.
    windows, evidence = study.action_windows.windows, study.evidence
    clips, pending = [], []
    totals = Counter()

    def start(*args):
        require(not pending)
        clips.append(set())
        return windows(*args)

    def observe(frames, action, sound):
        status = evidence(frames, action, sound)
        if pending:
            require(pending[0][:2] == (action, sound))
        pending.append((action, sound, status))
        if len(pending) == len(replay.MODES):
            a, b, _ = [p[2] for p in pending]
            clips[-1].add((a, b))
            totals[a + "->" + b] += 1
            pending.clear()
        return status

    with (
        patch.object(study.action_windows, "windows", start),
        patch.object(study, "evidence", observe),
    ):
        measured = study.run(data, clocks, replay.PREVIOUS)
    require(not pending and len(clips) == 33)
    require(
        encoded(measured)
        == encoded(_saved("REVIEW-LIFECYCLE.json")["overlap"]["study"])
    )
    cross = _saved("NATIVE-RESULTS.json")["clock_cross_check"]
    sources = Counter(a + "->" + b for pairs in clips for a, b in pairs)
    require(dict(totals) == cross["pairs"] and dict(sources) == cross["sources"])
    return dict(seal=marker, observed=by_clip(clips))


def _returns(full, trials, truth):
    """For each omission count only errors initially withheld by strict."""
    regular, strict = omissions.steps._choices(full, len(truth))
    eligible = {
        i
        for i, (a, b, t) in enumerate(zip(regular, strict, truth, strict=True))
        if a not in (None, t) and b is None
    }
    hits = []
    for trial in trials:
        _, replies = omissions.steps._choices(trial, len(truth))
        hits.append({i for i in eligible if replies[i] not in (None, truth[i])})
    return len(eligible), len(set().union(*hits)), [len(row) for row in hits]


def _truth(scene, labels, keys):
    answers = [scene._answer(labels[k]) for k in keys]
    require(all(type(v) is int and 0 <= v < 4 for v in answers), "invalid answer")
    return [str(v) for v in answers]


def learning(reference, features, work, previous, seal=None, answers=None):
    require((answers is None) == (seal is None))
    lab = omissions.lab
    cases, raw = lab._inputs(reference, features, work, previous)
    selected = {k: omissions._slices(raw[k], len(v)) for k, v in cases.items()}
    method = digest(read(Path(omissions.__file__)).replace(b"\r\n", b"\n"))
    original = digest(
        encoded(["public-omissions/1", method, lab.PREDICTIONS, cases, selected])
    )
    require(original == STUDY, "wrong public cohort")
    scene = lab.transfer.lab.scene
    marker = _marker("omissions", original, scene, scene.perception_score)
    if seal is None:
        return dict(seal=marker)
    require(marker == seal, "unsealed omissions")
    payload = read(answers, 16 << 20)
    require(digest(payload) == omissions.steps.pt.plan()["annotation"])
    labels = json.loads(payload, object_pairs_hook=unique)
    expected = _saved("SCOPE-COUNTS.json")["data"]["learning"]["groups"]
    require(set(cases) == set(expected))
    by_trial = [0] * omissions.steps.WIDTH
    for group, keys in cases.items():
        truth = _truth(scene, labels, keys)
        _, full, *trials = selected[group]
        withheld, returned, counts = _returns(full, trials, truth)
        require(withheld == expected[group]["withheldWrong"])
        require(returned == expected[group]["reappeared"])
        by_trial = [a + b for a, b in zip(by_trial, counts, strict=True)]
    # No trial names, masks or per-question labels leave the process.
    return dict(
        seal=marker,
        omissions=len(by_trial),
        return_histogram=dict(sorted(Counter(by_trial).items())),
    )


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(required=True)
    for fn, names in [
        (timing, ("data", "clocks")),
        (learning, ("reference", "features", "work", "previous")),
    ]:
        p = sub.add_parser(fn.__name__, allow_abbrev=False)
        p.set_defaults(fn=fn)
        for name in names:
            p.add_argument(name, type=lambda s: path_check(Path(s), directory=True))
        p.add_argument("--seal")
        if fn is learning:
            p.add_argument("--answers", type=Path)
    args = vars(parser.parse_args())
    omissions.steps.video.confine()
    fn = args.pop("fn")
    print(json.dumps(fn(**args), sort_keys=True))


if __name__ == "__main__":
    main()
