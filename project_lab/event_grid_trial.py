"""Generated ten-frame event controls for the optional second observation grid."""

from pathlib import Path
import json
from tempfile import TemporaryDirectory

from media_lab import decode
from media_lab.pilot_fixtures import movie
from media_lab.portable import digest, encoded, read, require
from . import event_review_trial as trial
from .action_audit import totals
from .xclip import confine


GROUPS = ("steady", "primary_flip", "early_flip", "corner_bias")
EVENTS = [(k, k + 1, 1) for k in range(16)]


def _film():
    from PIL import Image

    for k, _, _ in EVENTS:
        level = trial.LEVELS[k % 4]
        for i in range(10):
            flipped = (k // 4 == 1 and i in (1, 3, 5, 7)) or (
                k // 4 == 2 and i in (0, 2, 4, 6)
            )
            red = 256 - level if flipped else level
            image = Image.new("RGB", (64, 48), (red, 60, 12))
            image.paste((23, 211, 180), (30 + i % 3, 16, 45 + i % 3, 31))
            if k // 4 == 3:
                image.paste((256 - level, 60, 12), (0, 0, 16, 16))
            yield image


def _truth(blob):
    high = []
    for _, frame in decode.video(blob, continuous=True):
        red = frame.to_image().getchannel(0)
        high.append(sum(red.histogram()[128:]) > red.width * red.height // 2)
    require(len(high) == 160)
    counts = [sum(high[i : i + 10]) for i in range(0, 160, 10)]
    require(5 not in counts)
    return ["high" if n > 5 else "low" for n in counts]


def _trial(base):
    root = base / "grid"
    trial.create(root)
    refs = trial.examples(root, "demo")
    path = base / "events.mp4"
    movie(path, list(_film()), rate=10)
    key = trial._add(root, path)
    owner = trial._live(root)
    first, mean, nonlinear = trial.Fixed(), trial.Mean(), trial.Nonlinear()
    state = trial._rebuild(owner, (first, mean, nonlinear))
    guesses = {}
    for label, other in (("mean", mean), ("corner", nonlinear)):
        for cross in (False, True):
            answer = owner.event_lessons(
                "demo",
                key,
                EVENTS,
                first,
                other,
                refs,
                allow_full_decode=True,
                allow_local_encode=True,
                cross_sample=cross,
            )
            require(answer["committed"] is False and state == owner.indexes())
            require(
                answer["decoded"] == 160
                and answer["encoder_calls"] == (320 if cross else 160)
            )
            rows = answer["results"]
            require(len(rows) == 16 and all(x["confirmed"] is False for x in rows))
            votes = [x.get("text") for x in rows]
            if cross:
                require(
                    all(
                        x["alternate"]["status"] == "sampled"
                        and "text" not in x["alternate"]
                        for x in rows
                    )
                )
                require(
                    all(
                        y is None or x == y
                        for x, y in zip(guesses[label], votes, strict=True)
                    )
                )
            guesses[label + ("_cross" if cross else "")] = votes
    frozen = digest(encoded(guesses))
    truth = _truth(read(path))
    report = {}
    for mode, answers in guesses.items():
        scores = {block: dict(correct=0, wrong=0, held=0) for block in GROUPS}
        for i, (answer, expected) in enumerate(zip(answers, truth, strict=True)):
            status = (
                "held"
                if answer is None
                else "correct"
                if answer == expected
                else "wrong"
            )
            scores[GROUPS[i // 4]][status] += 1
        report[mode] = scores
    return dict(decisions=frozen, results=report)


def run():
    with TemporaryDirectory() as name:
        base = Path(name).resolve()
        result = _trial(base)
    require(not base.exists())
    counts = {
        f"{method}_{group}_{state}": value
        for method, groups in result["results"].items()
        for group, cells in groups.items()
        for state, value in cells.items()
    }
    csv = "id,amount\n" + "".join(f"{key},{value}\n" for key, value in counts.items())
    require(totals(csv.encode()) == counts)
    return dict(**result, temporary_removed=True, studio_recount=True)


if __name__ == "__main__":
    confine()
    print(json.dumps(run(), sort_keys=True))
