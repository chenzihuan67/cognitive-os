"""Offline, owner-run benchmark on two explicitly supplied public test fixtures."""

import argparse
import json
import tempfile
import time
from pathlib import Path

from .library import Library
from .portable import digest, read, require
from .vision import Onnx, build, rank

FIXTURES = {
    "archery": "8d029ab048f571b136a8c0afddbbac022606022ca95307a78655dbde9735a562",
    "tennis": "cc0868023eb6fa2d68338406964396b2cb1123610fdc6af05ba37c539ee9e92a",
}


def run(base):
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        lib = Library.create(root / "local")
        keys = {}
        for name, sha in FIXTURES.items():
            f = base / (name + ".mp4")
            require(digest(read(f)) == sha, "unexpected fixture")
            keys[name] = lib.add([f])
        for tag in ("siglip", "openclip32"):
            start = time.monotonic()
            model = Onnx(tag, base / tag)
            print("Qualifying", tag, file=__import__("sys").stderr, flush=True)
            part = build(lib, model, limit=2)
            require(part["stop"] == "limit")
            lib = Library(root / "local")
            resume = build(lib, model)
            require(resume["stop"] == "complete" and resume["reused"] == 2)
            repeat = build(lib, model)
            require(repeat["encoded"] == 0)
            scores = {}
            for q, reference in (
                ("射箭", "archery"),
                ("打网球", "tennis"),
                ("archery", "archery"),
                ("tennis", "tennis"),
            ):
                top = rank(lib, model, query=q, limit=1)[0]
                scores[q] = dict(
                    correct=top["item"] == keys[reference], span=top["span"]
                )
            results[tag] = dict(
                dimension=model.dimension,
                seconds=round(time.monotonic() - start, 2),
                resume=resume,
                repeat_encoded=repeat["encoded"],
                answers=scores,
            )
            del model
        before = lib.current()
        lib.export(root / "export")
        reopened = Library.create(
            root / "other", restore=root / "export", expected=before
        )
        require(reopened.current() == before)
        with reopened.transaction() as (db, _):
            require(db.execute("SELECT count(*) FROM cache").fetchone()[0] == 0)
        lib.withdraw(keys["archery"])
        with lib.transaction() as (db, _):
            require(
                db.execute(
                    "SELECT count(*) FROM cache WHERE item=?", (keys["archery"],)
                ).fetchone()[0]
                == 0
            )
    return dict(
        models=results,
        cold_without_vectors=True,
        withdrawal_both=True,
        removed=not root.exists(),
        device="CPU",
        automatic_promotion=False,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("fixtures", type=Path)
    print(json.dumps(run(p.parse_args().fixtures), indent=2))
