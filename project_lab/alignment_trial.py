"""Known timing controls using a prior synthetic voice track. Offline Linux only."""

import json
from pathlib import Path
import sys
import tempfile

from media_lab.portable import digest, read, require
from .project import Project, create, head

# Millisecond cues measured on the old fixtures. Boundaries vary by decoder,
# even with identical PCM. These are not manual word-level ground truth.
TIMES = {"tiny": (8610, 10510), "small": (8690, 10250)}
OBSERVED = "酒店开门"
LABEL = "九点开门"


def captions(path, start, end, shift):
    def stamp(ms):
        return f"00:00:{ms // 1000:02},{ms % 1000:03}"

    rows = [
        (start - 225, start + shift, "earlier"),
        (start + shift, end + shift, LABEL),
        (end + shift, end + 225, "later"),
    ]
    path.write_text(
        "".join(
            f"{n + 1}\n{stamp(a)} --> {stamp(b)}\n{v}\n\n"
            for n, (a, b, v) in enumerate(rows)
        ),
        encoding="utf-8",
    )


def run_one(root, fixtures, spec, tag, model, shift):
    clip = fixtures / spec["name"]
    require(digest(read(clip)) == spec["sha256"])
    start, end = TIMES[tag]
    side = root / "cues.srt"
    captions(side, start, end, shift)
    path = root / "live"
    create(path)

    def live():
        return Project(path, head(path))

    key = live().add([clip, side], speech=model, speech_model_id=tag)
    before = live()
    require(before.align(key, "speech", LABEL)["status"] == "missing")
    raw = before.align(key, "speech", OBSERVED, context_ms=0)
    require(raw["audio"]["sample_clock_verified"] and raw["decode_count"] == 136)
    require(raw["selected"]["span"] == [start * 16, end * 16, 1, 16000])
    require(raw["selected"]["status"] == "candidate")
    require(not any(r["equal_text"] for r in raw["linked"]["records"]))
    before.correct(key, raw["selected"]["unit"], 0, LABEL)
    token = head(path)
    next_root = root / "active"
    require(live().handover(next_root) == token)
    path = next_root
    after = live()
    linked = after.align(key, "speech", LABEL, context_ms=0)
    require(after.align(key, "speech", OBSERVED)["status"] == "missing")
    require(linked["selected"]["status"] == "reviewed")
    require(linked["frames"] == raw["frames"] and linked["receipt"] == token)
    cues = [r for r in linked["linked"]["records"] if r["channel"] == "subtitle"]
    expected = {
        -1: ["before", "overlap", "overlap"],
        0: ["ends_at_start", "overlap", "starts_at_end"],
        1: ["overlap", "overlap", "after"],
    }[shift]
    # Strict before and after are one millisecond away and excluded by a zero margin.
    seen = [c["relation"] for c in sorted(cues, key=lambda r: r["unit"])]
    require(seen == [x for x in expected if x not in ("before", "after")])
    require(sum(c["equal_text"] for c in cues) == 1)
    if shift:
        require(any(c["seconds"] == [1, 1000] for c in cues))
    reverse = after.align(key, "subtitle", LABEL, context_ms=0)
    require(
        any(
            c["channel"] == "speech"
            and c["equal_text"]
            and c["revision"] == 1
            and c["relation"] == "overlap"
            for c in reverse["linked"]["records"]
        )
    )
    require(head(path) == token)
    after.withdraw(key)
    try:
        live().align(key, "speech", LABEL)
    except KeyError:
        pass
    else:
        raise AssertionError("revoked clip found")
    return dict(
        fixture=spec["name"],
        tag=tag,
        shift_ms=shift,
        relations=seen,
        frames=linked["frames"]["count"],
        speech_span=raw["selected"]["span"],
        source_clock_verified=True,
        raw_label_match=False,
        scripted_correction=True,
        same_frames_after_handover=True,
        withdrawn=True,
    )


def run(fixtures, tiny, small):
    from cognitive_os.linux_worker_policy import apply_linux_policy

    require(apply_linux_policy()["filter_loaded"])
    records = json.loads(
        read(Path(__file__).resolve().parents[1] / "media_lab" / "CUES.json")
    )["synthetic_mp4"]["fixtures"]
    require(len(records) == 6)
    results = []
    for n, spec in enumerate(records):
        tag, model = (("tiny", tiny), ("small", small))[n % 2]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            result = run_one(folder, fixtures, spec, tag, model, n // 2 - 1)
        require(not folder.exists())
        results.append(result)
        print(spec["name"], tag, result["relations"], file=sys.stderr, flush=True)
    return dict(
        seen_fixtures=True,
        single_audio=True,
        unseen_speech_accuracy_measured=False,
        results=results,
        temporary_removed=True,
    )


if __name__ == "__main__":
    require(len(sys.argv) == 4)
    print(json.dumps(run(*(Path(s).absolute() for s in sys.argv[1:])), indent=2))
