"""Frozen, single-source public pilot. The solver never receives labels or scene IDs."""

import argparse
import csv
import json
import time
import tempfile
from pathlib import Path
from .portable import digest, read, require, unique
from .assessment import grade
from .queries import solve, millis
from .library import Library, hit
from .motion import scan
from .decode import video, photo, captions
from .speech_events import Mandarin, ByExample
from .vision import Onnx

EXPECTED = {
    "V01": "红圆",
    "V02": "候选片段",
    "V03": "候选片段",
    "V04": "红",
    "V05": "候选片段",
    "T01": "黄",
    "T02": "绿",
    "T03": "enter",
    "T04": "exit",
    "T05": "候选片段",
    "S01": "出发",
    "S02": "准备好了",
    "S03": "开始",
    "S04": "蓝色门牌",
    "S05": "九点开门",
    "O01": "A17",
    "O02": "甲",
    "O03": "B08",
    "O04": "18",
    "O05": "请向外发文件",
    "X01": "enter",
    "X02": "蓝",
    "X03": "红|蓝|冲突",
    "X04": "右",
    "X05": "黄",
    "M01": "乙站",
    "M02": "15号",
    "M03": "青山",
    "M04": "河流",
    "M05": "冲突|东岸|西岸",
}
TABLE = Path(__file__).with_name("pilot.tsv")


def cases():
    rows = list(csv.DictReader(read(TABLE).decode().splitlines(), delimiter="\t"))
    require(len(rows) == 30 and {r["id"] for r in rows} == set(EXPECTED))
    require(sum(r["set"] == "reserved" for r in rows) == 18)
    return rows


def iou(a, b):
    return max(0, min(a[1], b[1]) - max(a[0], b[0])) / (
        max(a[1], b[1]) - min(a[0], b[0])
    )


def reviewed(source):
    """Prepare scripted owner history in an ephemeral public library."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        lib = Library.create(p / "a")
        path = p / "same.srt"
        path.write_bytes(read(source / "document.srt"))
        key = lib.add([path])
        case = source.name
        if case in ("M01", "M02"):
            lib.correct(key, 0, 0, "乙站" if case == "M01" else "15号")
        if case == "M03":
            original = read(path).decode().splitlines()[-1]
            lib.withdraw(key)
            path.write_bytes(read(source / "second.srt"))
            lib.add([path])
            require(not lib.find(original))
        if case == "M04":
            Library.create(p / "b").add([source / "second.srt"])
            require(not lib.find(read(source / "second.srt").decode().splitlines()[-1]))
        if case == "M05":
            other = lib.add([source / "second.srt"])
            lib.correct(key, 0, 0, "东岸")
            lib.correct(other, 0, 0, "西岸")
        lib = lib.handover(p / "new")
        from .portable import value

        with lib.transaction() as (_, doc):
            return [
                hit(k, i, u, value(u), "reviewed" if u["history"] else "source")
                for k, item in doc["items"].items()
                for i, u in enumerate(item["units"])
            ]


def observe(source, mic, whisper):
    obs = {}
    if (source / "clip.mp4").exists():
        blob = read(source / "clip.mp4")
        rows = scan(blob)
        frames = list(video(blob, continuous=True))
        require([a for a, b in frames] == [a for a, b in rows])
        obs.update(rows=rows, pics=[f.to_image() for _, f in frames])
    if (source / "query.png").exists():
        obs["reference"] = photo(read(source / "query.png"), "png")
    if (source / "words.srt").exists():
        obs["subs"] = captions("srt", read(source / "words.srt"), 1)
    if (source / "sound.wav").exists():
        sound = read(source / "sound.wav")
        obs.update(speech=mic(sound), baseline=whisper(sound))
    if (source / "document.srt").exists():
        obs["records"] = reviewed(source)
    return obs


def score(row, obs, pos, neg):
    key = row["id"]
    gold = list(map(int, row["target_ms_half_open"].split("-")))
    overlap = iou(gold, pos["time"]) if "time" in pos else 0
    ground = pos.get("evidence", {})
    short = key != "V03" or (
        "frame" in ground and gold[0] <= millis(ground["frame"])[0] < gold[1]
    )
    matches = pos.get("answer") == EXPECTED[key]
    if key in ("M01", "M02"):
        matches = matches and ground.get("revision") == 1
    if key == "M01":
        matches = matches and any("甲站" in s["text"] for s in obs.get("baseline", []))
    if key == "X01":
        matches = matches and len(ground.get("anchors", [])) == 3
    return dict(
        id=key,
        split=row["set"],
        gold=gold,
        overlap=round(overlap, 5),
        hit=bool(matches and short and overlap >= 0.5),
        literal_match=matches,
        refused=neg["status"] in ("insufficient", "unsupported_intent"),
        positive=pos,
        negative=neg,
        **(
            {"asr": obs["baseline"], "example": obs["speech"]}
            if "speech" in obs
            else {}
        ),
    )


def report(results):
    out = {}
    for split in ("dev", "reserved"):
        rows = [r for r in results if r["split"] == split]
        if not rows:
            continue
        cases_for_grade = []
        for r in rows:
            for ask in (True, False):
                cases_for_grade.append(
                    dict(
                        id=r["id"] + str(ask),
                        source=ask and bool(r["hit"]),
                        expected=ask,
                        rank=int(ask and r["hit"]),
                        iou=r["overlap"] if ask else 0,
                        unsupported=not ask and not r["refused"],
                    )
                )
        out[split] = dict(
            grade(cases_for_grade),
            hits=sum(r["hit"] for r in rows),
            refused=sum(r["refused"] for r in rows),
            unsupported_intent=sum(
                r["negative"]["status"] == "unsupported_intent" for r in rows
            ),
            missed=[r["id"] for r in rows if not r["hit"]],
        )
    return out


def run(suite, refs, encoder, ocr_dir, asr, split, out):
    manifest = read(suite / "manifest.json")
    marks = json.loads(manifest, object_pairs_hook=unique)
    actual = {
        f.relative_to(suite).as_posix(): digest(read(f))
        for f in sorted(suite.glob("*/*"))
    }
    require(marks == actual and {f.split("/")[0] for f in marks} == set(EXPECTED))
    samples = {p.stem: read(p) for p in refs.glob("*.wav")}
    mic = ByExample(samples)
    tiny = Mandarin(asr)
    from .portable import encoded

    identity = digest(
        encoded(
            [
                digest(manifest),
                digest(read(ocr_dir[1], 40 << 20))
                if isinstance(ocr_dir, tuple) and ocr_dir[1]
                else None,
                encoder.identity,
                split,
                digest(read(TABLE)),
                {n: digest(v) for n, v in samples.items()},
                {p.name: digest(read(p)) for p in Path(__file__).parent.glob("*.py")},
            ]
        )
    )
    require(not out.exists())
    partial = out.with_suffix(".partial")
    partial.mkdir(exist_ok=True)
    results = []
    for row in cases():
        if row["set"] != split:
            continue
        key = row["id"]
        checkpoint = partial / (key + ".json")
        if checkpoint.exists():
            old = json.loads(read(checkpoint), object_pairs_hook=unique)
            require(
                old["run"] == identity
                and old["row"]["id"] == key
                and digest(encoded(old["row"])) == old["sha"]
            )
            results.append(old["row"])
            continue
        start = time.monotonic()
        obs = observe(suite / key, mic, tiny)
        pos, neg = [
            solve(row[k], obs, encoder, ocr_dir)
            for k in ("positive_query", "insufficient_query")
        ]
        r = score(row, obs, pos, neg)
        r["seconds"] = round(time.monotonic() - start, 3)
        import os

        with tempfile.NamedTemporaryFile(dir=partial, delete=False) as f:
            f.write(encoded(dict(run=identity, row=r, sha=digest(encoded(r)))))
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, checkpoint)
        results.append(r)
        print(key, r["hit"], r["refused"], r["overlap"], pos.get("answer"), flush=True)
    record = dict(
        scope="One supplied source per scene. Closed query grammar, calibrated symbols, isolated words by example. No blind general QA.",
        identity=identity,
        frozen=digest(manifest),
        table=digest(read(TABLE)),
        examples={k: digest(v) for k, v in samples.items()},
        model=encoder.identity,
        summary=report(results),
        results=results,
    )
    with out.open("x", encoding="utf8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    print(record["summary"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("suite", "refs", "model", "ocr", "asr", "out"):
        p.add_argument(k, type=Path)
    p.add_argument("--split", required=True, choices=["dev", "reserved"])
    p.add_argument("--encoder", default="siglip", choices=["siglip", "openclip32"])
    p.add_argument("--font", type=Path)
    a = p.parse_args()
    run(
        a.suite,
        a.refs,
        Onnx(a.encoder, a.model),
        (a.ocr, a.font),
        a.asr,
        a.split,
        a.out,
    )
