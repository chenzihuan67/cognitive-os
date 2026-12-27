"""Offline qualification. Reuse one real 32-frame inference for local project queries."""

from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.decode import video
from media_lab.pilot_fixtures import srt
from media_lab.portable import digest, read, require
from media_lab.real_vision import FRAMES, SHA, tensor
from .project import Project, head, create


class _Replay:
    """Only exact input tensors can reuse scores. Unknown contents never trigger inference."""

    dimension = 1000

    def __init__(self, batch, scores, provider):
        import numpy as np

        require(provider in ("CPUExecutionProvider", "DmlExecutionProvider"))
        require(len(batch) == FRAMES and scores.shape == (FRAMES, self.dimension))
        require(np.isfinite(scores).all())
        self.identity = f"public-test-replay/1/{provider}/{SHA}"
        self.used = 0
        self.rows = {}
        for picture, row in zip(batch, scores, strict=True):
            require(picture.shape == (1, 3, 224, 224) and picture.dtype == np.float32)
            key = digest(picture.tobytes())
            if key in self.rows:
                require(
                    np.allclose(self.rows[key], row, atol=1e-5, rtol=1e-5),
                    "ambiguous model results",
                )
            self.rows[key] = row

    def image(self, picture):
        import av

        data = tensor(av.VideoFrame.from_image(picture))
        key = digest(data.tobytes())
        require(key in self.rows, "unverified model input")
        self.used += 1
        return self.rows[key]


def replay(work, batch, scores, provider):
    """Control the evidence chain on known frames. No claim about unseen image accuracy."""
    from .ephemeral import Grid

    model = _Replay(batch, scores, provider)
    purpose = "experiment"
    with TemporaryDirectory() as td:
        root = Path(td).resolve() / "work"
        create(root)

        def live():
            return Project(root, head(root))

        examples = []
        for name in ("T03", "V02"):
            path = work / (name + ".mp4")
            # Different sidecars, same query. No content label is used for ranking.
            side = root.parent / (name + ".srt")
            srt(side, 0, 2000, "sample " + name)
            key = live().add([path, side], purpose)
            png = root.parent / (name + ".png")
            frames = video(read(path))
            try:
                _, frame = next(frames)
                frame.to_image().save(png)
            finally:
                frames.close()
            image = live().add([png], purpose)
            examples.append((image, key))
        view = live()
        start = view.index(model, limit=2)
        ready = view.index(model)
        require(
            start["encoded"] == ready["reused"] == 2 and ready["stop"] == "complete"
        )
        require(ready["total"] == model.used and model.used > len(examples))
        before = model.used

        def lookup(profile):
            packets = []
            for sample, answer in examples:
                found = view.lookup(
                    purpose, text="sample", sample=(sample, 0, 0), profile=profile
                )
                require(found["total"] == 2 and found["model_calls"] == 0)
                winner = found["rows"][0]
                require(winner["item"] == answer and winner["similarity"] > 0.9999)
                require(winner["anchor"]["channel"] == "subtitle")
                page = view.resolve(purpose, found["sources"])
                require(
                    len(page["items"]) == 5
                    and all("body" not in r for r in page["items"])
                )
                packets.append(found["sources"])
            return packets

        links = lookup(ready["profile"])
        grid = Grid()
        other = view.index(grid)
        require(other["profile"] != ready["profile"] and other["total"] == before)
        alternative = lookup(other["profile"])
        # Match sample, winning frame and caption. The other video may rank
        # a different distractor frame under a genuinely different encoder.
        require(
            all(
                a["references"][:3] == b["references"][:3]
                for a, b in zip(links, alternative, strict=True)
            )
        )
        distractors = sum(a != b for a, b in zip(links, alternative, strict=True))
        require(view.drop_index(grid) == before)
        require(view.index(model)["encoded"] == 0 and before == model.used)
        require(lookup(ready["profile"]) == links)
        view.withdraw(examples[0][1])
        refused = 0
        for packet in links:
            try:
                live().refresh_citations(purpose, packet)
            except ValueError:
                refused += 1
        require(refused == len(links))
        require(live().drop_index(model) > 0 and not live().indexes()["profiles"])
    require(not root.parent.exists())
    return dict(
        input_frames=FRAMES,
        unique_inputs=len(model.rows),
        provider=provider,
        sampled_frames=before - len(examples),
        reference_images=len(examples),
        resumed=ready["reused"],
        retrievals=3 * len(links),
        query_inferences=model.used - before,
        swapped_and_restored=True,
        secondary_changes=distractors,
        withdrawal_blocked=refused,
        removed=True,
    )


def local():
    from . import (
        bracket_trial,
        growth_trial,
        recovery_trial,
        scratch_trial,
        sheet_trial,
    )

    summary = {}
    for name in ("motion", "recovery", "learning", "review"):
        try:
            with TemporaryDirectory() as td:
                folder = Path(td).resolve()
                if name == "motion":
                    result = bracket_trial.example(folder)
                elif name == "recovery":
                    result = recovery_trial.exercise()
                elif name == "learning":
                    result = dict(
                        scratch_trial.run(), effects=growth_trial.demo(folder)
                    )
                else:
                    result = sheet_trial.demo(folder, folder / "example")
            require(not folder.exists())
            summary[name] = dict(status="pass", evidence=result)
        except Exception as exc:
            summary[name] = dict(status="unconfirmed", kind=type(exc).__name__)
    return summary
