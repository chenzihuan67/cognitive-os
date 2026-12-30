"""Bounded integration challenge. Only pinned public footage and artificial captions."""

import argparse
import json
import tempfile
from pathlib import Path

from .compare import FIXTURES
from .evidence import replay
from .library import Library
from .portable import digest, read, require
from .transfer import propose_term
from .vision import Onnx, build, rank


def evaluate(fixtures, folder):
    """No promotion or installation. Test signed-off owner labels before/after replacement."""
    clip = fixtures / "archery.mp4"
    require(digest(read(clip)) == FIXTURES["archery"])
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        lib = Library.create(tmp / "old")
        scope = "demo-route"
        samples = []
        for index, phrase in enumerate(
            ["下一站蓝海站", "蓝海站到了", "明天去蓝海站换车"]
        ):
            sub = tmp / f"{index}.srt"
            sub.write_text(
                "1\n00:00:00,100 --> 00:00:00,800\n" + phrase + "\n", encoding="utf-8"
            )
            if index < 2:
                key = lib.add([sub], scope)
                lib.correct(key, 0, 0, phrase.replace("蓝海站", "南海站"), teach=True)
                samples.append(key)
            else:
                target = lib.add([clip, sub], scope)
        (suggestion,) = propose_term(lib, "蓝海站")
        require(
            suggestion["item"] == target and suggestion["text"] == "明天去南海站换车"
        )
        require(lib.find("明天去")[0]["text"] == "明天去蓝海站换车")
        lib.correct(target, suggestion["unit"], 0, suggestion["text"])
        model = Onnx("siglip", folder)
        a = build(lib, model)
        rows = rank(lib, model, query="射箭", after="南海站", window=6)
        require(
            rows and all(row["item"] == row["anchor"]["item"] == target for row in rows)
        )
        best = rows[0]
        require(not best["action_confirmed"])
        frame = tmp / "selected.png"
        result = replay(lib, target, best["unit"], frame)
        same = rank(lib, model, image=frame, limit=1)[0]
        require(same["item"] == target and same["unit"] == best["unit"])
        before = lib.current()
        nxt = lib.handover(tmp / "successor")
        require(
            before == nxt.current()
            and nxt.find("明天去")[0]["text"] == suggestion["text"]
        )
        try:
            lib.find("明天去")
        except ValueError:
            pass
        else:
            raise RuntimeError("retired source still active")
        with nxt.transaction() as (db, _):
            require(db.execute("SELECT count(*) FROM cache").fetchone()[0] == 0)
        replay(nxt, target, best["unit"], tmp / "cold.png")
        require(read(tmp / "cold.png") == read(frame))
        nxt.withdraw(target)
        require(not nxt.find("明天去"))
    return dict(
        public_video=FIXTURES["archery"],
        synthetic_subtitles=True,
        teacher_sources=len(samples),
        unseen_sentence_suggested=True,
        reviewed=True,
        profile=a["profile"],
        frames=a["total"],
        clock=result["span"],
        same_image_retrieved=True,
        old_disabled=True,
        cold_pixels_equal=True,
        withdrawn=True,
        action_confirmed=False,
        removed=not tmp.exists(),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("fixtures", type=Path)
    p.add_argument("model", type=Path)
    args = p.parse_args()
    print(json.dumps(evaluate(args.fixtures, args.model), indent=2))
