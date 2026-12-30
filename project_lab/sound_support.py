"""Retrospective timing checks on two pinned public sets. No transcription or models."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as F
import json
from pathlib import Path

from media_lab.portable import (
    digest,
    encoded,
    number,
    path_check,
    read,
    require,
    unique,
)
from media_lab.vosk_review import decode_words
from . import action_windows, coverage, impact_trial
from .cue_windows import Cues
from .ordered_frames import Order

PLAN = "2dea5e2b52d05bf950eacf9f5c8ec3b804cadd0232836380552619750fd9708a"
CLOCKS = {
    "samples": "13af884d11e5364ad2816782a2a5995b4167ed70204d51ff65a5d6385e75965f",
    "vosk-local": "48157e1d0605cece03ac02064b0ae7b093e4ad6b82bc09c3d0574d90430bdb22",
    "tiny-local": "91f59d28438bc3b0cce8ac374e2ca3ac6ce3c8e19b93ae4c822b257d276015cd",
}


def _pinned(path, expected):
    raw = read(path)
    require(digest(raw) == expected, "unexpected public input")
    return json.loads(raw, object_pairs_hook=unique)


def _item(spans):
    return dict(
        assets=[dict(kind="mp4")],
        units=[dict(channel="frame", asset=0, span=s) for s in spans],
    )


def _sound(rows, events):
    bands = action_windows.validate(rows)
    end = bands["all"][-1][1]
    windows = []
    for event in events:
        start, stop = event["timestamps"]
        require(
            number(start) and number(stop) and start < stop and F(stop, 1000000) <= end
        )
        windows.append((start, stop))
    pair = min(((a, b) for a in windows for b in windows if a[1] <= b[0]), default=None)
    report = {}
    for name, frames in bands.items():
        stats = Counter(sources=1, events=len(windows))
        counts = [
            sum(a <= left and right <= b for left, right in frames)
            for a, b in ((F(x, 1000000), F(y, 1000000)) for x, y in windows)
        ]
        stats["with_frame"] = sum(n > 0 for n in counts)
        if pair is None:
            stats["no_pair"] = 1
        else:
            grant = Order.freeze(
                "0" * 32, (*pair[0], 1000000), (*pair[1], 1000000), 2000
            )
            actual = grant.count(_item(rows[name]), lambda: None)
            expected = action_windows.observe(
                frames, *[(F(a, 1000000), F(b, 1000000)) for a, b in pair]
            )
            require(
                actual
                == dict(
                    both_windows=expected["both"], within_gap=expected["near_supported"]
                )
            )
            stats.update(
                {
                    k: expected[k]
                    for k in (
                        "pairs",
                        "both",
                        "near",
                        "near_supported",
                        "near_widened",
                        "near_missing",
                    )
                }
            )
        report[name] = stats
    return report


def _speech(words, size, left, right):
    """Validated word clocks only. No raw text enters the synthetic index."""
    require(0 < left < right < size and right - left == 16000)
    try:
        track = decode_words(encoded(words), size)
    except ValueError:
        return dict(rejected=1)
    stamps = [dict(channel="speech", span=u["span"], asset=0) for u in track]
    full = [[a, min(a + 640, size), 1, 16000] for a in range(0, size, 640)]
    sparse = [s for i, s in enumerate(full) if i % 25 == 0 or s[1] == size]
    cases = dict(
        whole=[(0, size)],
        split=[(0, left), (left, right), (right, size)],
        sides=[(0, left), (right, size)],
        silence=[(left, right)],
    )
    result = Counter(accepted=1, words=len(track))
    for mode, frames in (("dense", full), ("sparse", sparse)):
        item = _item(frames)
        item["units"].extend(stamps)
        for label, cuts in cases.items():
            spans = [((a, 16000), (b, 16000)) for a, b in cuts]
            counters = Cues("speech", True).count(
                item, spans, coverage._complete_intervals(item, *spans), lambda: None
            )
            # Independent reference using integer ticks and the union of
            # complete frame durations, never joining adjacent permissions.
            eligible = [
                (a, b) for a, b, _ in words if any(x <= a < b <= y for x, y in cuts)
            ]
            allowed = [
                (a, b) for a, b, _, _ in frames if any(x <= a < b <= y for x, y in cuts)
            ]
            covered = sum(
                sum(max(0, min(b, y) - max(a, x)) for x, y in allowed) == b - a
                for a, b in eligible
            )
            require(
                counters == dict(indexed_cues=len(eligible), frame_covered_cues=covered)
            )
            result[label + "_words"] = len(eligible)
            result[mode + "_" + label] = covered
    require(result["split_words"] == result["sides_words"] + result["silence_words"])
    result["across_cut"] = result["whole_words"] - result["split_words"]
    return dict(result)


def freeze(data, clocks):
    plan = _pinned(Path(__file__).with_name("SOUND-SUPPORT-PLAN.json"), PLAN)
    seal, rows = action_windows.freeze(data, clocks)
    require(plan["clock"] == seal)
    method = [
        digest(read(path).replace(b"\r\n", b"\n"))
        for path in (__file__, action_windows.__file__, coverage.__file__)
    ]
    return digest(encoded([PLAN, seal, method, CLOCKS, impact_trial.PIN])), rows


def run(data, clocks, speech, expected=None):
    seal, rows = freeze(data, clocks)
    if expected is None:
        return dict(seal=seal, plan=PLAN, clips=len(rows))
    require(seal == expected, "changed references")
    sound = _pinned(
        data / "challenge_sound_localisation_valid_annotations.json",
        impact_trial.config()["annotations"]["sound"],
    )
    groups = {mode: Counter() for mode in action_windows.MODES}
    for key, record in rows.items():
        ref = sound[key]
        require(ref["metadata"]["num_frames"] == len(record["all"]))
        for mode, stats in _sound(record, ref["sound_localisation"]).items():
            groups[mode].update(stats)
    results = {}
    refs = {k: _pinned(speech / (k + ".json"), v) for k, v in CLOCKS.items()}
    for name in ("vosk-local", "tiny-local"):
        counts = Counter()
        for i, (trial, clock) in enumerate(
            zip(refs["samples"], refs[name], strict=True)
        ):
            require(i == trial["slot"] == clock["slot"])
            counts.update(
                _speech(
                    clock["words"], trial["samples"], trial["a_end"], trial["b_start"]
                )
            )
        require(counts["accepted"] + counts["rejected"] == 3)
        results[name] = counts
    return dict(
        seal=seal,
        plan=PLAN,
        sound_windows=groups,
        synthetic_picture=results,
        model_calls=0,
    )


if __name__ == "__main__":
    from .video_trial import confine

    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("data", "clocks", "speech"):
        p.add_argument(name, type=Path)
    p.add_argument("--seal")
    args = p.parse_args()
    confine()
    paths = [
        path_check(d, directory=True) for d in (args.data, args.clocks, args.speech)
    ]
    print(json.dumps(run(*paths, args.seal), sort_keys=True))
