"""Fixed public Perception Test experiment, never a media-library endpoint.

Freeze both real sampling policies against the independent complete FFprobe
clock before consulting action timestamps. No object or action recognition.
"""

from collections import Counter
from fractions import Fraction as F
import json

from media_lab import decode
from media_lab.evidence import bounds
from media_lab.portable import digest, encoded, read, require, unique
from . import state_score as source
from .event_paths import Event, page

PLAN = "ordered-actions/1:nonlearn:complete-half-open:gap<=2s:skip-count-mismatch"
MODES = ("periodic", "marked", "all")


def validate(rows):
    full = [bounds({"span": s}) for s in rows["all"]]
    require(full and full[0][0] == 0 and all(a < b for a, b in full))
    require(all(x[1] == y[0] for x, y in zip(full, full[1:])))
    bands = {"all": full}
    prior = set(full)
    for key in ("marked", "periodic"):
        spans = [bounds({"span": s}) for s in rows[key]]
        require(spans and spans[0] == full[0] and spans[-1] == full[-1])
        require(set(spans) <= prior and sorted(set(spans)) == spans)
        bands[key] = spans
        prior = set(spans)
    return bands


def freeze(data, work, *, collect=False):
    groups = source.split()
    method = [
        PLAN,
        source.SPLIT,
        source.media.PIN,
        digest(read(decode.__file__).replace(b"\r\n", b"\n")),
    ]
    records = {}
    for name, row in sorted(source.media.plan().items()):
        if groups[name]["group"] == "learn":
            continue
        clock = json.loads(read(data / "state-ref" / (name + ".json")))
        if len(clock) != row["frames"]:
            require(name == "video_981" and (len(clock), row["frames"]) == (479, 478))
            continue
        binding = [method, name, row["sha"], digest(encoded(clock))]
        path = work / (name + ".json")
        if collect and not path.exists():
            blob = read(data / "states" / (name + ".mp4"))
            require(digest(blob) == row["sha"])
            samples = {
                m: [s for s, _ in decode.video(blob, scene_marks=m == "marked")]
                for m in MODES[:2]
            }
            validate(dict(samples, all=clock))
            source.media.checkpoint(path, binding, samples)
        samples = source.media.load(path, binding)
        require(set(samples) == set(MODES[:2]))
        records[name] = dict(samples, all=clock)
        validate(records[name])
    require(len(records) == 33 and "video_981" not in records)
    return digest(encoded([method, records])), records


def windows(meta, group, annotations, order):
    """Require one unambiguous same-object pair, then use time, not frame ids."""
    labels = source.LABELS[group["task"]]
    events = annotations["action_localisation"]
    left, right = [
        [e for e in events if e["frame_ids"] == span and e["label"] == labels[bit]]
        for span, bit in zip(meta["windows"], order, strict=True)
    ]
    choices = [
        (a, b)
        for a in left
        for b in right
        if a["parent_objects"] and set(a["parent_objects"]) == set(b["parent_objects"])
    ]
    require(len(choices) == 1, "ambiguous object")
    return tuple(tuple(F(t, 1_000_000) for t in e["timestamps"]) for e in choices[0])


def observe(rows, first, second):
    a, b = first
    c, d = second
    require(0 <= a < b <= c < d <= rows[-1][1])

    def layer(start, stop):
        return [Event(x, y, {}) for x, y in rows if start <= x < y <= stop]

    left, right, middle = layer(a, b), layer(c, d), layer(b, c)
    both = bool(left and right)
    gaps = [(F(0), F(2))]
    paths, _ = page([left, right], gaps, limit=1)
    require(page([right, left], gaps, limit=1)[0] == 0)
    require(bool(paths) == (both and right[0].left - left[-1].right <= 2))
    return dict(
        pairs=1,
        frames=len(rows),
        first=int(bool(left)),
        second=int(bool(right)),
        both=int(both),
        middle=int(bool(middle)),
        all_three=int(both and bool(middle)),
        near=int(c - b <= 2),
        near_supported=int(bool(paths)),
        near_missing=int(c - b <= 2 and not both),
        near_widened=int(c - b <= 2 and both and not paths),
    )


def score(data, work, seal):
    checksum, records = freeze(data, work)
    require(checksum == seal, "changed clocks")
    order = source.gold(data)
    raw = read(data / "challenge_action_localisation_valid_annotations.json")
    require(digest(raw) == source.impact_trial.config()["annotations"]["action"])
    truth = json.loads(raw, object_pairs_hook=unique)
    plan = source.media.plan()
    groups = source.split()
    totals = {
        group: {name: Counter() for name in MODES}
        for group in ("test", "uncommon", "combined")
    }
    for key, record in records.items():
        group = groups[key]
        pair = windows(plan[key], group, truth[key], order[key])
        for name, rows in validate(record).items():
            result = observe(rows, *pair)
            for target in (group["group"], "combined"):
                totals[target][name].update(result)
    return dict(
        seal=checksum,
        plan=PLAN,
        excluded_count_mismatch=1,
        groups=totals,
        model_calls=0,
    )


if __name__ == "__main__":
    from argparse import ArgumentParser
    from pathlib import Path
    from .video_trial import confine
    from media_lab.portable import path_check

    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("work", type=Path)
    p.add_argument("--seal")
    args = p.parse_args()
    confine()
    paths = [path_check(k, directory=True) for k in (args.data, args.work)]
    if args.seal is None:
        print(freeze(*paths, collect=True)[0])
    else:
        print(json.dumps(score(*paths, args.seal), sort_keys=True))
