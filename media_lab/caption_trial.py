"""Run a fixed public swap challenge with a sealed ground-truth list."""

import argparse
import gc
import json
import re
import tempfile
import time
from pathlib import Path

from .compare import FIXTURES
from .library import Library
from .observations import LocalCaption, observe
from .portable import digest, read, require


def run(fixtures, folders, names=("florence", "smol")):
    result = {}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        lib = Library.create(p / "source")
        keys = {}
        for sport, sha in FIXTURES.items():
            file = fixtures / (sport + ".mp4")
            require(digest(read(file)) == sha)
            key = lib.add([file])
            with lib.transaction() as (_, doc):
                units = doc["items"][key]["units"]
                i = len(units) // 2
            keys[sport] = (key, i)
            lib.correct(key, i, 0, "public sample")
        head = lib.export(p / "bundle")
        for name in names:
            t = time.monotonic()
            model = LocalCaption(name, folders[name])
            scores = {}
            for sport, (k, i) in keys.items():
                row = observe(lib, k, i, model)
                text = row["description"].lower()
                hits = {
                    label: bool(re.search(pattern, text))
                    for label, pattern in [
                        ("archery", r"\b(?:archery|archers?|bow|arrows?)\b"),
                        ("tennis", r"\btennis\b"),
                    ]
                }
                scores[sport] = dict(
                    span=row["span"],
                    words=len(text.split()),
                    target_term=hits[sport],
                    competing_term=any(
                        v for label, v in hits.items() if label != sport
                    ),
                )
            result[name] = dict(
                profile=model.revision,
                seconds=round(time.monotonic() - t, 3),
                checks=scores,
            )
            require(lib.current() == head and len(lib.find("public sample")) == 2)
            del model
            gc.collect()
            lib = Library.create(p / name, restore=p / "bundle", expected=head)
            require(lib.current() == head and len(lib.find("public sample")) == 2)
    return dict(
        result=result,
        device="cpu",
        corrected_records_preserved=True,
        automatic_promotion=False,
        generated_memory_writes=0,
        cleaned=not p.exists(),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("fixtures", type=Path)
    p.add_argument("florence", type=Path)
    p.add_argument("smol", type=Path)
    args = p.parse_args()
    print(json.dumps(run(args.fixtures, vars(args)), indent=2))
