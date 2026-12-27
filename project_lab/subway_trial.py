"""Single public silent film. Fixed controls, no inference or persistent frames."""

import argparse
from fractions import Fraction
import io
import json
from pathlib import Path

from media_lab import changes, decode
from media_lab.portable import digest, encoded, read, require
from . import framecheck, motion_controls, motion_spans, repeats

PLAN = "08a6d3385a7603257869acc1ea98e1b40c1ffd60dd78c6cc0d994e2ef84a3ba0"
SOURCE = "ba5768646dd4484da382cc21f6ecd847fccbd59acce851c3810e9a02fdfa467a"
STARTS = (0, 1702, 3478, 5070, 6687)
N = STARTS[-1]
TICK = Fraction(100, 2997)
MARKS = [s * 2997 // 100 for s in range(217)]


def verify(raw):
    """Check global dts/pts before local rebasing against both frozen reel references."""
    plan = read(Path(__file__).with_name("SUBWAY-PLAN.json"), 16384)
    require(digest(plan) == PLAN)
    rows = raw.splitlines()
    require(
        len(rows) == N + 10
        and raw.endswith(b"\n")
        and rows[4] == b"#tb 0: 100/2997"
        and rows[7] == b"#dimensions 0: 640x480"
    )
    gold = []
    for ref in json.loads(plan)["reference"]:
        chunk = rows[:10]
        for j in range(ref["frames"]):
            row = rows[10 + len(gold)]
            require(len(row) <= 256)
            cells = [x.strip() for x in row.split(b",")]
            stamp = str(1 + len(gold)).encode()
            require(
                len(cells) == 6 and cells[:5] == [b"0", stamp, stamp, b"1", b"460800"]
            )
            gold.append(cells[5].decode("ascii"))
            local = str(j).encode()
            chunk.append(b",".join([b"0", local, local, *cells[3:]]))
        require(framecheck.parse(b"\n".join(chunk) + b"\n") == ref)
    require(len(gold) == N)
    return gold


def parts(blob):
    """In-memory packet copy only. Do not increase the decoder's file limits."""
    import av

    require(digest(blob) == SOURCE)
    with av.open(
        io.BytesIO(blob), format="mov", options={"ignore_editlist": "1"}
    ) as src:
        (stream,) = src.streams
        require(
            stream.type == "video"
            and stream.time_base == Fraction(1, 11988)
            and stream.start_time == 0
            and stream.duration == 400 * N
        )
        packets = (p for p in src.demux(stream) if p.size)
        for first, stop in zip(STARTS, STARTS[1:]):
            out = io.BytesIO()
            with av.open(out, mode="w", format="mp4") as mux:
                target = mux.add_stream_from_template(stream)
                for i in range(first, stop):
                    p = next(packets)
                    require(
                        p.pts == p.dts == i * 400
                        and p.duration == 400
                        and (i != first or p.is_keyframe)
                    )
                    p.pts = p.dts = (i - first) * 400
                    p.stream = target
                    mux.mux(p)
            data = out.getvalue()
            require(len(data) <= 8 << 20)
            yield first, stop, data
        require(next(packets, None) is None)


def interventions(gold):
    require(len(gold) == N)
    controls = {}
    for k in range(27):
        a = ((32 * k + 13) * 2997 + 399) // 400
        b = ((32 * k + 15) * 2997) // 400
        if any(a <= m < b for m in MARKS) or all(
            gold[i] == gold[a - 1] for i in range(a, b)
        ):
            continue
        controls[k] = (a, b)
    return controls


class Freeze:
    """Keep FFmpeg event times distinct from the frames carrying the tags."""

    def __init__(self):
        self.graph = None
        self.begin = None
        self.events = []

    def add(self, frame, i):
        import av

        frame.pts = i
        frame.time_base = TICK
        frame.metadata.clear()
        if self.graph is None:
            g = av.filter.Graph()
            g.threads = 1
            g.link_nodes(
                g.add_buffer(template=frame),
                g.add("freezedetect", "noise=0:duration=0.4"),
                g.add("buffersink"),
            )
            g.configure()
            self.graph = g
        self.graph.push(frame)
        out = self.graph.pull()
        require(out.pts == i and out.time_base == TICK)
        for key in ("start", "end"):
            value = out.metadata.get("lavfi.freezedetect.freeze_" + key)
            if value is None:
                continue
            scaled = Fraction(value) / TICK
            n = round(scaled)
            require(abs(n - scaled) < Fraction(1, 10) and 0 <= n <= i)
            if key == "start":
                require(self.begin is None)
                self.begin = n
            else:
                require(self.begin is not None and self.begin < n)
                self.events.append((self.begin, n))
                self.begin = None


def scan(blob, gold, controls):
    import av
    import cv2
    import numpy as np

    identity = digest(encoded([SOURCE, list(controls.values())]))
    full = repeats.Repeats(identity, TICK, N)
    joined = repeats.Repeats(identity, TICK, N)
    splits = set(STARTS[1:-1]) | {(a + b) // 2 for a, b in controls.values()}
    targets = {i: a - 1 for a, b in controls.values() for i in range(a, b)}
    stops, recovered, sparse = [], [], {}
    freeze = Freeze()
    changed = 0
    max_state = 0

    def frames():
        nonlocal joined, changed, max_state
        previous = prior = None
        for start, end, part in parts(blob):
            count = 0
            for span, frame in decode.video(part, continuous=True):
                i = start + count
                a, b, n, d = span
                require(
                    Fraction(a * n, d) == count * TICK
                    and Fraction(b * n, d) == (count + 1) * TICK
                )
                require(
                    frame.format.name == "yuv420p"
                    and (frame.width, frame.height) == (640, 480)
                )
                data = frame.to_ndarray()
                sha = digest(data.tobytes())
                require(i < end and sha == gold[i])
                if i in targets:
                    require(prior == gold[targets[i]])
                    changed += int(sha != prior)
                    data, sha = previous, prior
                if i in splits:
                    saved = joined.save()
                    max_state = max(max_state, len(saved))
                    joined = repeats.Repeats.resume(
                        saved, identity, TICK, N, at=i, previous=prior
                    )
                for tracking, result in ((full, stops), (joined, recovered)):
                    found = tracking.add(i, sha)
                    if found:
                        result.append(found)
                current = av.VideoFrame.from_ndarray(data, format="yuv420p")
                if i in MARKS:
                    require(sha == gold[i])
                    grey = np.asarray(current.to_image().convert("L"))
                    sparse[i] = cv2.resize(
                        grey, (320, 240), interpolation=cv2.INTER_AREA
                    )
                freeze.add(current, i)
                yield [i, i + 1, 100, 2997], current
                previous, prior = data, sha
                count += 1
            require(count == end - start)

    result = changes.scan_frames(frames())
    for tracker, out in ((full, stops), (joined, recovered)):
        found = tracker.end()
        if found:
            out.append(found)
    require(result["decoded"] == N and list(sparse) == MARKS and recovered == stops)
    edges = {c["frame"][0]: c["signal"] for c in result["candidates"]}
    return dict(
        exact=stops,
        ffmpeg=freeze.events,
        unclosed=freeze.begin,
        checkpoint_bytes=max_state,
        restored=len(splits),
        edge_types=edges,
        runtime=result["runtime"],
        changed=changed,
    ), sparse


def comparison(runs, controls):
    intervals = list(controls.values())
    return dict(
        events=len(runs),
        overlap=sum(any(x < b and a < y for x, y in runs) for a, b in intervals),
        covered=sum(any(x <= a and b <= y for x, y in runs) for a, b in intervals),
        outside=sum(not any(x < b and a < y for a, b in intervals) for x, y in runs),
    )


def scores(stats, controls, measurements):
    edges = stats["edge_types"]
    report = {k: comparison(stats[k], controls) for k in ("exact", "ffmpeg")}
    for method in ("scene_candidate", "adjacent_change", "combined"):
        report[method] = comparison(
            [(p, p + 1) for p, label in edges.items() if method in (label, "combined")],
            controls,
        )
    for method in ("sparse", "dense", "plus_repeats"):
        totals = dict(
            answered=0,
            interrupted=0,
            breaks=0,
            partial_windows=0,
            partial_spans=0,
            unprotected=0,
            crossing=0,
            weak=0,
            unsupported=0,
        )
        for k, (a, b) in controls.items():
            marks = MARKS[8 * k : 8 * k + 9]
            basic, values, _ = measurements[k]
            cuts = set()
            if method != "sparse":
                cuts.update(p for p in edges if marks[0] < p <= marks[-1])
            if method == "plus_repeats":
                cuts.update(repeats.boundaries(stats["exact"], marks))
            result = motion_spans.partition(
                marks, sorted(cuts), basic["weak_links"], values
            )
            failed = result["interrupted"]
            pieces = result["supported_spans"] if failed else []
            totals["answered"] += int(bool(result["apparent_scale"]))
            totals["interrupted"] += int(bool(failed))
            totals["breaks"] += len(failed)
            totals["weak"] += len(basic["weak_links"])
            totals["unsupported"] += sum(v is None for v in values)
            totals["partial_spans"] += len(pieces)
            totals["partial_windows"] += int(bool(pieces))
            totals["unprotected"] += int(4 not in failed)
            totals["crossing"] += sum(
                row["first"] < b and a <= row["last"]
                for row in result["supported_spans"]
            )
        report[method] = totals
    report.update(
        checkpoint_bytes=stats["checkpoint_bytes"],
        restored=stats["restored"],
        open_ffmpeg=stats["unclosed"] is not None,
        changed=stats["changed"],
        exact_sha=digest(encoded(stats["exact"])),
        ffmpeg_sha=digest(encoded(stats["ffmpeg"])),
    )
    return report


def run(source, reference):
    import cv2
    import numpy as np

    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    gold = verify(read(reference, 1 << 20))
    blob = read(source, 20 << 20)
    controls = interventions(gold)
    require(controls)
    clean, first = scan(blob, gold, {})
    held, second = scan(blob, gold, controls)
    require(all(np.array_equal(first[m], second[m]) for m in MARKS))
    measures = {}
    for k in controls:
        marks = MARKS[k * 8 : k * 8 + 9]
        measures[k] = motion_controls.inspect([first[p] for p in marks], details=True)
    main = scores(held, controls, measures)
    require(
        main["plus_repeats"]["unprotected"] == main["plus_repeats"]["crossing"] == 0
    )
    return dict(
        plan=PLAN,
        framehash_matches=N,
        excluded=27 - len(controls),
        windows=len(controls),
        tested_seconds=216,
        tail_seconds=list((N * TICK - 216).as_integer_ratio()),
        unchanged_marks=len(first),
        runtime=clean["runtime"],
        cv2=cv2.__version__,
        original=scores(clean, controls, measures),
        intervention=main,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.source, args.reference), sort_keys=True, indent=2))
