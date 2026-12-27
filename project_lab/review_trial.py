"""Deterministic review controls. No downloads, private sources or model calls."""

import json
from pathlib import Path
from fractions import Fraction
from tempfile import TemporaryDirectory

from media_lab.evidence import bounds
from media_lab.pilot_fixtures import srt
from media_lab.portable import require
from .__main__ import run
from .project import create, head, Project
from .test_changes import film


# Two authorized source sentences per language. All query sentences are withheld.
CASES = (
    (
        "zh",
        "蓝海站",
        "南海站",
        ("下一站蓝海站", "乘车从蓝海站出发"),
        ("去蓝海站换车", "明早经过蓝海站。", "蓝海站，到了！"),
        ("蓝海站开往蓝海站", "抵达“蓝海站”", "蓝海站\ufe0f", "蓝海站改名为南海站"),
    ),
    (
        "ja",
        "青海橋",
        "青梅橋",
        ("次は青海橋です", "青海橋へ向かう"),
        ("青海橋に着いた。", "これは青海橋だ", "今夜の青海橋"),
        ("旧称は「青海橋」", "青海橋と青梅橋", "青海橋から青海橋", "橋\u200d青海橋"),
    ),
    (
        "en",
        "cafe",
        "bistro",
        ("the cafe opens", "a cafe again"),
        ("Find a cafe.", "cafe, then home", "take the cafe exit"),
        (
            "a cafe\u0301",
            "decafe",
            "précafe",
            "cafeα",
            "the cafe_5",
            "cafe４",
            "a cafe\u200dX",
            "the cafe and bistro",
            "two cafe cafe",
            "the 'cafe' sign",
        ),
    ),
    (
        "overlap",
        "哈哈",
        "欢迎",
        ("大家哈哈", "哈哈各位"),
        ("开心哈哈。",),
        ("今天哈哈哈", "哈哈哈哈！", "哈\u200d哈哈"),
    ),
)


def exercise(base):
    root = base / "trial"
    create(root)

    def live():
        return Project(root, head(root))

    def add(text, scope):
        src = base / "sample.txt"
        src.write_text(text, encoding="utf8")
        return live().add([src], scope)

    result = {}
    for scope, term, change, teachers, good, bad in CASES:
        for text in teachers:
            key = add(text, scope)
            live().correct(key, 0, 0, text.replace(term, change), teach=True)
        k = add("\n".join(good + bad), scope)
        view = live().review_queue(scope, [term])
        got = {
            (r["item"], r["unit"]): r["alternatives"][0]["text"] for r in view["rows"]
        }
        require(
            got == {(k, i): text.replace(term, change) for i, text in enumerate(good)}
        )
        result[scope] = {"suggested": len(good), "withheld": len(bad)}
    for i, text in enumerate(
        ("首班车开往蓝海站", "乘客从蓝海站出发", "午后去蓝海站换乘")
    ):
        movie, sub = base / "moving.mp4", base / "words.srt"
        film(movie, range(32), [30 + i * 60] * 32)
        srt(sub, 125, 1625, text)
        key = live().add([movie, sub], "rail")
        if i == 0:
            companion = key
        if i < 2:
            n = live().find(text)[0]["unit"]
            live().correct(key, n, 0, text.replace("蓝", "南"), teach=True)
    add("文本去蓝海站", "rail")
    original = head(root)
    prefix = [str(root), "--expected", original]
    options = ["rail", "--term", "蓝海站"]
    view = run(prefix + ["review-queue"] + options)
    (row,) = view["rows"]
    require(row["item"] == key and row["channel"] == "subtitle")
    args = prefix + ["review-picks"] + options + ["--page", view["page"], "--pick", "0"]
    preview = run(args)
    require(head(root) == original and preview["after"]["total"] == 0)
    done = run(args + ["--apply"])
    (actual,) = live().find("午后去南海站换乘")
    require(
        actual["item"] == key
        and actual["revision"] == 1
        and actual["span"] == row["span"]
    )
    pair = live().reel(
        [key, companion],
        cues=[("subtitle", "午后去南海站换乘"), ("subtitle", "午后去蓝海站换乘")],
    )["pair"]
    require(pair["first"]["matches"] == 1 and pair["second"]["matches"] == 0)
    frames = pair["first"]["options"][0]["frames"]
    require(frames["count"] == 24)
    for side, index in (("first", 2), ("last", 25)):
        require(
            bounds({"span": frames[side]})
            == (Fraction(index, 16), Fraction(index + 1, 16))
        )
    return dict(
        review_trial="owner/1",
        boundaries=result,
        subtitle=dict(
            frames=dict(first=2, last=25, count=frames["count"]),
            span=row["span"],
            revision=1,
            scope_hits=view["counts"]["total"],
            teacher_grants=done["teaching_grants"],
            model_calls=done["model_calls"],
        ),
    )


if __name__ == "__main__":
    with TemporaryDirectory() as t:
        print(json.dumps(exercise(Path(t).resolve()), sort_keys=True))
