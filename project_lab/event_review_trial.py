"""Reproduce the generated event benchmark on Linux. No input files or learned models."""

from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from media_lab import decode, vision
from media_lab.evidence import bounds
from media_lab.pilot_fixtures import movie
from media_lab.portable import digest, require
from .action_audit import totals
from .project import create, head, Project
from .recovery import recover
from .test_event_review import Fixed, Mean, clip, examples
from .xclip import confine

BLOCKS = ("steady", "short_reversal", "long_reversal", "opposing_corner")
LEVELS = (228, 39, 232, 46, 222, 31, 217, 25)
EVENTS = [(i, i + 1, 1) for i in range(32)]


class Nonlinear:
    identity = "corner-power-two-test"
    dimension = 2

    def image(self, picture):
        red = picture.getpixel((0, 0))[0]
        return [red**2, (256 - red) ** 2]


def _inputs():
    from PIL import Image

    for n, _, _ in EVENTS:
        level, block = LEVELS[n % 8], n // 8
        for j in range(10):
            reverse = (block == 1 and j in (4, 5)) or (block == 2 and 2 <= j <= 5)
            red = 256 - level if reverse else level
            image = Image.new("RGB", (64, 48), (red, 60, 12))
            image.paste((23, 211, 180), (30 + j % 3, 16, 45 + j % 3, 31))
            if block == 3:
                image.paste((256 - level, 60, 12), (0, 0, 16, 16))
            yield image


def _live(root):
    return Project(root, head(root))


def _add(root, path, label=None):
    item = _live(root).add([path], "demo")
    if label is not None:
        for unit in (0, 4):
            _live(root).correct(item, unit, 0, label)
    return item


def _controls(root):
    from PIL import Image

    controls = []
    for red, corner, label in ((230, 30, "high"), (30, 226, "low")):
        film = []
        for i in range(5):
            image = Image.new("RGB", (64, 48), (red, 60, 12))
            image.paste((corner, 60, 12), (0, 0, 16, 16))
            image.paste((23, 211, 180), (20 + i, 18, 35 + i, 33))
            film.append(image)
        path = root.parent / "challenge.mp4"
        movie(path, film, rate=1)
        key = _add(root, path, label)
        controls.append((key, 0, 1, 4, 1))
    return controls


def _decode(blob):
    baseline, measured = [], []
    for i, (span, frame) in enumerate(decode.video(blob, continuous=True)):
        require(bounds({"span": span}) == (Fraction(i, 10), Fraction(i + 1, 10)))
        rgb = frame.to_image().convert("RGB")
        if i % 10 == 5:
            baseline.append("high" if rgb.getpixel((0, 0))[0] >= 128 else "low")
        require(rgb.size == (64, 48))
        measured.append(sum(rgb.getchannel(0).histogram()[128:]) > 1536)
    require(len(baseline) == 32 and len(measured) == 320)
    gold = []
    for i, _, _ in EVENTS:
        votes = sum(measured[10 * i : 10 * i + 10])
        require(votes != 5 and (votes > 5) == (i % 2 == 0), "unexpected MP4 content")
        gold.append("high" if votes > 5 else "low")
    return baseline, gold


def _score(predictions, gold):
    counts = {k: dict(correct=0, wrong=0, held=0) for k in BLOCKS}
    for i, (label, truth) in enumerate(zip(predictions, gold, strict=True)):
        status = "held" if label is None else "correct" if label == truth else "wrong"
        counts[BLOCKS[i // 8]][status] += 1
    return counts


def _rebuild(project, models):
    for model in models:
        require(project.index(model)["stop"] == "complete")
    return project.indexes()


def _deny(callback, reason):
    try:
        callback()
    except ValueError as exc:
        require(reason in str(exc), "unexpected refusal")
    else:
        raise ValueError("stale request accepted")


def _mixed(base):
    root = base / "sequence"
    create(root)
    refs = examples(root, "demo")
    path = base / "sequence.mp4"
    movie(path, list(_inputs()), rate=10)
    key = _add(root, path)
    controls = _controls(root)
    owner = _live(root)
    models = [Fixed(), Nonlinear(), Mean()]
    state = _rebuild(owner, models)

    def ask(model, **kwargs):
        return owner.event_lessons(
            "demo",
            key,
            EVENTS,
            models[0],
            model,
            refs,
            allow_full_decode=True,
            allow_local_encode=True,
            **kwargs,
        )

    baseline, gold = _decode(path.read_bytes())
    outputs = {"midpoint": baseline}
    for name, model in zip(("shared_bias", "corner_and_mean"), models[1:], strict=True):
        ordinary = ask(model)
        guarded = ask(model, challenges=controls)
        require(guarded["binding"] != ordinary["binding"])
        for suffix, batch in (("", ordinary), ("_guarded", guarded)):
            require(batch["encoder_calls"] == 320 and batch["committed"] is False)
            require(state == owner.indexes())
            rows = batch["results"]
            require(all(len(x["spans"]) == 5 and x["confirmed"] is False for x in rows))
            outputs[name + suffix] = [x.get("text") for x in rows]
        for a, b in zip(ordinary["results"], guarded["results"], strict=True):
            require(
                a == b
                or (
                    a["status"] == "suggestion"
                    and b.get("reason") == "review_conflict"
                    and "text" not in b
                )
            )
    predictions = digest(json.dumps(outputs, sort_keys=True).encode())
    owner.retire_index(
        **owner.plan_retirement(vision.profile(models[-1]), state["inventory"])
    )
    require(state == _rebuild(owner, models[-1:]))
    _deny(
        lambda: ask(models[-1], expected_binding=ordinary["binding"]), "request changed"
    )
    return dict(
        predictions_sha256=predictions,
        scores={name: _score(answers, gold) for name, answers in outputs.items()},
        stale_rejected=True,
    )


def _transfer(base, clock):
    stats = Counter()
    models = Fixed(), Mean()
    files = []
    for red in (245, 209, 15, 55, 225, 0):
        path = base / f"{red}.mp4"
        clip(path, [red] * 5 if red else [226] * 10 + [35] * 10, 1 if red else 10)
        files.append(path)
    require(len({digest(f.read_bytes()) for f in files}) == 6)

    def setup(root, high, low):
        create(root)
        refs = [
            (_add(root, path, label), 0, 1, 4, 1)
            for path, label in zip(files[:5], [high, high, low, low, low], strict=True)
        ]
        key = _add(root, files[5])
        owner = _live(root)
        _rebuild(owner, models)
        return owner, (key, refs[:4], refs[4:])

    def ask(p, inputs, protect=True, binding=None):
        key, refs, controls = inputs
        return p.event_lessons(
            "demo",
            key,
            EVENTS[:2],
            *models,
            refs,
            allow_local_encode=True,
            allow_full_decode=True,
            expires=105,
            challenges=controls if protect else None,
            expected_binding=binding,
        )

    def reject(p, inputs, old, kind, reason="request changed"):
        with patch.object(p._view, "asset", side_effect=AssertionError("stale access")):
            _deny(lambda: ask(p, inputs, binding=old["binding"]), reason)
        stats[kind] += 1

    def pair(p, inputs, high, low):
        raw = ask(p, inputs, False)
        require([x["text"] for x in raw["results"]] == [high, low])
        result = ask(p, inputs)
        first, second = result["results"]
        require(first["reason"] == "review_conflict" and second["text"] == low)
        stats["live_pairs"] += 1
        return result

    source, away = base / "first", base / "away"
    original, a = setup(source, "A", "B")
    other, b = setup(base / "second", "B", "A")
    one = pair(original, a, "A", "B")
    two = pair(other, b, "B", "A")
    entries = original.indexes()
    reject(original, a, two, "cross")
    reject(other, b, one, "cross")
    original.handover(away)
    source.rename(base / "inactive")
    (base / "first.head.sqlite3").rename(base / "inactive.head.sqlite3")
    successor = _live(away)
    require(_rebuild(successor, models) == entries)
    reject(successor, a, one, "transfer")
    mid = pair(successor, a, "A", "B")
    successor.recovery_copy(base / "backup")
    recover(away, head(away), base / "backup", destination=source)
    current = _live(source)
    require(_rebuild(current, models) == entries)
    for old in [one, mid]:
        reject(current, a, old, "transfer")
    reject(original, a, one, "stale_handle", "stale")
    fresh = pair(current, a, "A", "B")
    require(fresh["results"] == one["results"] == mid["results"])
    for old in [one, mid, fresh]:
        reject(other, b, old, "cross")
    for now in (105, 100):
        clock.return_value = now * 10**9
        reject(current, a, fresh, "expired", "expired")
    current.withdraw(a[2][0][0])
    reject(_live(source), a, fresh, "withdrawn", "missing source")
    require(ask(other, b, binding=two["binding"]) == two)
    stats["other_project_unchanged"] += 1
    return dict(stats)


def main():
    confine()
    with TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        result = _mixed(base)
        with (
            patch("project_lab.coverage.time_ns", return_value=100 * 10**9) as clock,
            patch("project_lab.coverage.monotonic_ns", return_value=0),
        ):
            stats = _transfer(base, clock)
    require(not base.exists())
    counts = {
        f"{tag}_{block}_{answer}": n
        for tag, blocks in result["scores"].items()
        for block, values in blocks.items()
        for answer, n in values.items()
    }
    counts.update(stats)
    rows = "".join(f"{name},{n}\n" for name, n in sorted(counts.items()))
    require(totals(("id,amount\n" + rows).encode()) == counts)
    print(
        json.dumps(
            dict(
                synthetic=True,
                windows=32,
                frames=320,
                neural_model_calls=0,
                studio_recount=True,
                temporary_removed=True,
                transfer=stats,
                **result,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
