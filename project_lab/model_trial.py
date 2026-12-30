"""Bounded offline comparison on two pinned public sports clips, never owner media."""

import json
from pathlib import Path
import tempfile
from media_lab.compare import FIXTURES
from media_lab.portable import digest, read, require
from media_lab.vision import Onnx
from .project import Project, create, head

TESTS = (
    ("射箭", "archery"),
    ("打网球", "tennis"),
    ("archery", "archery"),
    ("tennis", "tennis"),
)


def run(base):
    from cognitive_os.linux_worker_policy import apply_linux_policy

    require(apply_linux_policy()["filter_loaded"])
    results = {}
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        clips = {}
        for name, sha in FIXTURES.items():
            clip = base / (name + ".mp4")
            require(digest(read(clip)) == sha, "wrong public clip")
            clips[name] = clip
        for tag in ("siglip", "openclip32"):
            path = root / tag
            create(path)

            def view():
                return Project(path, head(path))

            keys = {name: view().add([clip]) for name, clip in clips.items()}
            model = Onnx(tag, base / tag)
            require(view().index(model, limit=2)["stop"] == "limit")
            complete = view().index(model)
            require(complete["reused"] == 2 and complete["stop"] == "complete")

            def answers(p, model):
                return [
                    p.rank(model, q, limit=1)[0]["item"] == keys[ref]
                    for q, ref in TESTS
                ]

            live = view()
            original = answers(live, model)
            name = keys["archery"]
            live.trash(name)
            try:
                live.rank(model, "archery")
            except ValueError as exc:
                require("stale" in str(exc))
            else:
                raise AssertionError("stale view")
            pending = view()
            require(pending.pending() == [name])
            require(
                all(
                    h["item"] == keys["tennis"]
                    for h in pending.rank(model, "archery", limit=20)
                )
            )
            survivors = pending.index(model)
            require(
                survivors["encoded"] == 0 and survivors["total"] < complete["total"]
            )
            pending.restore(name)
            restored = view()
            try:
                restored.rank(model, "archery")
            except ValueError as exc:
                require("incomplete" in str(exc))
            else:
                raise AssertionError("reused retired vectors")
            rebuilt = restored.index(model)
            require(
                rebuilt["reused"] == survivors["total"]
                and rebuilt["total"] == complete["total"]
            )
            require(original == answers(restored, model))
            restored.withdraw(name)
            require(view().drop_index(model) == survivors["total"])
            results[tag] = dict(
                profile=complete["profile"],
                dimension=model.dimension,
                total=complete["total"],
                resumed=complete["reused"],
                kept=survivors["total"],
                rebuilt=rebuilt["encoded"],
                top1=original,
                stale_rejected=True,
                retained_excluded=True,
                ranking_blocked_until_rebuilt=True,
                same_after_restore=True,
                withdrawal_and_drop=True,
            )
            del model
    require(not root.exists())
    return dict(public_only=True, temporary_removed=True, models=results)


if __name__ == "__main__":
    import sys

    require(len(sys.argv) == 2)
    print(json.dumps(run(Path(sys.argv[1]).absolute()), indent=2))
