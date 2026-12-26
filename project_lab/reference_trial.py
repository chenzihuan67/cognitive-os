"""Development set for query by example. Optional independent image references.

The target videos are known in all cases. Test two encoders
on identical indexes for text and example queries. Do not tune on the outputs.
"""

import json
from pathlib import Path
import sys
import tempfile

from media_lab.compare import FIXTURES
from media_lab.decode import video
from media_lab.pilot_fixtures import movie
from media_lab.portable import digest, read, require
from media_lab.vision import Onnx
from .order_trial import QUERIES, segments
from .project import Project, create, head

CASES = ("AB", "BA", "ABA", "AAA", "BBB", "XX", "AXB", "AXA", "XBX")


def inputs(root, base):
    """Take references < 1s, targets from 1.5s up to 4.5s, avoiding frame copies."""
    parts = segments(base)
    targets = {k: v[4:28] for k, v in parts.items()}
    selected = []
    for name in ("archery", "tennis"):
        data = read(base / (name + ".mp4"))
        require(digest(data) == FIXTURES[name])
        stream = video(data, continuous=True)
        try:
            span, frame = next(stream)
            require(span[0] * span[2] < span[3])
            path = root / (name + ".png")
            pic = frame.to_image()
            pic.thumbnail((320, 240))
            pic.save(path)
            selected.append(path)
        finally:
            stream.close()
    return targets, selected


COMMONS = {
    "arch-other.jpg": "71180059219487cb5ce3d32fbe4214bfedf9e7a132235594fe5eb27f64e41579",
    "ten-other.jpg": "4fe70484e3251729f62daab1505805ed7536ad5a8a7366fcb85ae25f6ca38e44",
}


def run(base, tag, external=None):
    from cognitive_os.linux_worker_policy import apply_linux_policy

    require(apply_linux_policy()["filter_loaded"])
    require(tag in ("siglip", "openclip32"))
    model = Onnx(tag, base / tag)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        folder = root / "public"
        parts, selected = inputs(root, base)
        create(folder)

        def live():
            return Project(folder, head(folder))

        examples = []
        for path, term in zip(selected, QUERIES["zh"], strict=True):
            src = live().add([path])
            live().correct(src, 0, 0, term)
            examples.append((src, 0, 1))
        cross = []
        if external is not None:
            for (name, sha), term in zip(COMMONS.items(), QUERIES["zh"], strict=True):
                photo = external / name
                require(digest(read(photo)) == sha, "wrong reference photo")
                src = live().add([photo])
                live().correct(src, 0, 0, term)
                cross.append((src, 0, 1))
        keys = {}
        for seq in CASES:
            path = root / "clip.mp4"
            movie(path, [pic for c in seq for pic in parts[c]])
            keys[seq] = live().add([path])
        project = live()
        index = project.index(model)
        require(index["stop"] == "complete")
        results = []
        for seq, key in keys.items():
            target = seq.replace("X", "") if "A" in seq and "B" in seq else ""
            queries = {
                lang: project.contrast(key, model, QUERIES[lang])
                for lang in ("en", "zh")
            }
            queries["examples"] = project.contrast_examples(key, model, examples)
            if cross:
                queries["different_recordings"] = project.contrast_examples(
                    key, model, cross
                )
            observed = {
                method: "".join("AB"[r["term_index"]] for r in res["runs"])
                for method, res in queries.items()
            }
            results.append(
                dict(
                    case=seq,
                    expected=target,
                    observed=observed,
                    flat_samples=queries["examples"]["flat_samples"],
                )
            )
            print(tag, seq, observed, file=sys.stderr, flush=True)
        require(project.index(model)["encoded"] == 0)
        project.withdraw(examples[0][0])
        try:
            live().contrast_examples(keys["AB"], model, examples)
        except KeyError:
            pass
        else:
            raise AssertionError("revoked source was eligible")
        after = live().index(model)
        require(after["total"] == index["total"] - 1 and after["encoded"] == 0)
    return dict(
        model=tag,
        profile=index["profile"],
        indexed=index["total"],
        cases=results,
        text_margin=0.015,
        example_margin=0.05,
        example_minimum=0.55,
        removed=not root.exists(),
        calibration=True,
        same_sources=True,
        separate_references=bool(cross),
        revoked_reference_rejected=True,
    )


if __name__ == "__main__":
    require(len(sys.argv) in (3, 4))
    external = Path(sys.argv[3]).absolute() if len(sys.argv) == 4 else None
    print(
        json.dumps(run(Path(sys.argv[1]).absolute(), sys.argv[2], external), indent=2)
    )
