"""Second synthetic challenge. Changed stimuli for every reserved family.

This uses the pilot taxonomy again. It cannot replace the first held-out score.
"""

import json
from .pilot import EXPECTED, cases, observe, solve, report, iou, millis
from .pilot_fixtures import movie, scene, audio, srt
from .portable import read, require, digest, encoded


def changed(root, font, phrases):
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    root.mkdir()
    gold = {}
    for ix, row in enumerate(cases()):
        if row["set"] != "reserved":
            continue
        key = row["id"]
        p = root / key
        p.mkdir()
        delta = 250 if ix % 2 else 375
        if key in ("T03", "T04"):
            delta = 375
        a, b = [int(x) + delta for x in row["target_ms_half_open"].split("-")]
        expected = {
            "T03": "exit",
            "T04": "enter",
            "V04": "蓝",
            "O03": "C27",
            "O04": "24",
            "X04": "左",
            "X03": "蓝|红|冲突",
            "X05": "绿",
            "M03": "远山",
            "M04": "溪水",
        }.get(key, EXPECTED[key])
        gold[key] = {"time": [a, b], "text": expected}
        if key[0] in "VTOX":
            frames = []
            for t in range(0, 8000, 125):
                base = {"T03": "T04", "T04": "T03"}.get(key, key)
                im = scene(base, t, a, b, font)
                if key == "V04":
                    im = ImageOps.flip(im)
                if key == "X04":
                    im.paste(im.crop((0, 0, 178, 288)), (334, 0))
                    old = scene(base, t, a, b, font)
                    im.paste(old.crop((334, 0, 512, 288)), (0, 0))
                if key in ("X03", "X05"):
                    r, g, blue = im.split()
                    im = Image.merge(
                        "RGB",
                        (blue, g, r)
                        if key == "X03"
                        else (r.point(lambda x: x * 0.18), g, blue),
                    )
                if key in ("O03", "O04") and a <= t < b:
                    im.paste((236, 236, 236), (0, 0, *im.size))
                    ImageDraw.Draw(im).text(
                        (43, 440) if key == "O03" else (330, 152),
                        expected,
                        anchor="mm",
                        font=ImageFont.truetype(
                            str(font), 24 if key == "O03" else 84, index=2
                        ),
                        fill="black",
                    )
                if key in ("V03", "V05", "T03", "T04", "T05"):
                    im = ImageOps.mirror(im)
                if key in ("O05", "X04", "V05"):
                    im = ImageOps.expand(im, border=6, fill="#ededed").resize(im.size)
                frames.append(im)
            movie(p / "clip.mp4", frames, turn=90 if key == "V04" else 0)
            if key == "V05":
                frames[round((a + b) / 250)].resize((350, 197)).save(p / "query.png")
        if key in ("S03", "S04", "S05", "X05"):
            events = {"S03": [(1730, 2630), (a, b)], "X05": [(a - 980, a - 105)]}.get(
                key, [(a, b)]
            )
            n = {"S03": 2, "S04": 3, "S05": 4, "X05": 5}[key]
            audio(
                p / "sound.wav", phrases / f"sample{n}.wav", events, noise=key == "S05"
            )
        if key == "X03":
            srt(p / "words.srt", a, b, "蓝色")
        if key.startswith("M"):
            srt(
                p / "document.srt",
                a,
                b,
                {"M03": "旧名", "M04": "溪水", "M05": "站名"}[key],
            )
            srt(
                p / "second.srt",
                a,
                b,
                {"M03": "远山", "M04": "小川", "M05": "地名"}[key],
            )
    files = {
        p.relative_to(root).as_posix(): digest(read(p))
        for p in sorted(root.glob("*/*"))
    }
    (root / "fixed.json").write_bytes(encoded(dict(files=files, gold=gold)))


def evaluate(root, refs, model, ocr, asr, font, destination):
    from .speech_events import ByExample, Mandarin
    from .vision import Onnx

    encoder = Onnx("openclip32", model)
    mic = ByExample({p.stem: read(p) for p in refs.glob("*.wav")})
    whisper = Mandarin(asr)
    frozen = read(root / "fixed.json")
    data = json.loads(frozen)
    require(
        data["files"]
        == {
            p.relative_to(root).as_posix(): digest(read(p))
            for p in sorted(root.glob("*/*"))
        }
    )
    rows = []
    for row in cases():
        if row["set"] != "reserved":
            continue
        k = row["id"]
        obs = observe(root / k, mic, whisper)
        pos, neg = [
            solve(row[field], obs, encoder, (ocr, font))
            for field in ("positive_query", "insufficient_query")
        ]
        spec = data["gold"][k]
        overlap = iou(pos["time"], spec["time"]) if "time" in pos else 0
        frame = pos.get("evidence", {}).get("frame")
        valid = k != "V03" or bool(
            frame and spec["time"][0] <= millis(frame)[0] < spec["time"][1]
        )
        hit = bool(valid and overlap >= 0.5 and pos.get("answer") == spec["text"])
        item = dict(
            id=k,
            split="reserved",
            hit=hit,
            overlap=overlap,
            positive=pos,
            negative=neg,
            refused=neg["status"] in ("insufficient", "unsupported_intent"),
        )
        rows.append(item)
        print(k, hit, pos.get("answer"), flush=True)
    with destination.open("x", encoding="utf8") as f:
        json.dump(
            dict(
                frozen=digest(frozen),
                encoder=encoder.identity,
                results=rows,
                summary=report(rows),
            ),
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(report(rows))
