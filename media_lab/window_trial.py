"""Re-run the final candidate once with matched missing-evidence controls."""

from pathlib import Path
import json
import sys
import time

from .pilot import (
    cases,
    observe,
    score,
    report,
    solve,
    Onnx,
    ByExample,
    Mandarin,
)
from .portable import digest, read, require


def deprive(key, obs, truth):
    negative = dict(obs)
    a, _ = truth
    if (
        key == "O04"
    ):  # Truncate before the first digit, not just before the final change.
        a = 1000
    if key.startswith("M"):
        negative["records"] = obs["records"][:1] if key == "M05" else []
    elif key.startswith("S") or key == "X05":
        negative["speech"] = obs["speech"][:1] if key == "S03" else []
    elif key == "X03":
        negative["subs"] = []
    else:
        stop = next(
            i
            for i, (span, m) in enumerate(obs["rows"])
            if span[0] * span[2] * 1000 >= a * span[3]
        )
        if key in ("T03", "T04"):
            stop += 3
        require(stop > 0)
        negative["rows"] = obs["rows"][:stop]
        negative["pics"] = obs["pics"][:stop]
    return negative


def run(suite, refs, model, ocr, asr, font, dest):
    require(not dest.exists())
    pins = json.loads(read(Path(__file__).with_name("FROZEN.json")))
    require(pins["video_inputs"] == digest(read(suite / "manifest.json")))
    require(
        pins["frozen_files"]
        == {
            f.relative_to(suite).as_posix(): digest(read(f))
            for f in sorted(suite.glob("*/*"))
        }
    )
    require(
        pins["reference_speech"]
        == {f.name: digest(read(f)) for f in refs.glob("*.wav")}
    )
    require(pins["font"] == digest(read(font, 40 << 20)))
    enc = Onnx("siglip", model)
    mic = ByExample({f.stem: read(f) for f in refs.glob("*.wav")})
    voice = Mandarin(asr)
    outputs = []
    controls = []
    windows = []
    for row in cases():
        key = row["id"]
        t = time.monotonic()
        obs = observe(suite / key, mic, voice)
        pos, neg = [
            solve(row[x], obs, enc, (ocr, font))
            for x in ("positive_query", "insufficient_query")
        ]
        s = score(row, obs, pos, neg)
        s["seconds"] = round(time.monotonic() - t, 3)
        outputs.append(s)
        cutoff = s["gold"][0]
        if key == "O04":
            cutoff = 1000
        if key in ("T01", "T02"):
            cutoff = 3000  # end-exclusive, just before second lamp
        if key == "S03":
            cutoff = 4500
        ask = f"前{cutoff / 1000:g}秒，" + row["positive_query"]
        partial = solve(ask, obs, enc, (ocr, font))
        windows.append(dict(id=key, question=ask, result=partial))
        if partial["status"] != "insufficient":
            print("CHECK", key, partial, flush=True)
        if row["set"] == "reserved":
            ctl = solve(
                row["positive_query"], deprive(key, obs, s["gold"]), enc, (ocr, font)
            )
            controls.append(dict(id=key, result=ctl["status"]))
        print(key, s["hit"], neg["status"], flush=True)
    counts = report(outputs)
    rejects = sum(x["result"] == "insufficient" for x in controls)
    result = dict(
        scope="Original fixtures after inspection. Not held out.",
        encoder=enc.identity,
        frozen=pins["video_inputs"],
        summary=counts,
        results=outputs,
        controlled=controls,
        windows=windows,
        controlled_refusals=rejects,
    )
    with dest.open("x", encoding="utf8") as file:
        json.dump(result, file, indent=2, ensure_ascii=False)
    print(counts, rejects)
    require(
        rejects == 18 and all(t["result"]["status"] == "insufficient" for t in windows),
        "unexpected answer or unsupported query in evidence controls",
    )


if __name__ == "__main__":
    if len(sys.argv) != 8:
        raise SystemExit(
            "python -m media_lab.window_trial SUITE REFS SIGLIP OCR ASR FONT NEW_JSON"
        )
    run(*(Path(x).absolute() for x in sys.argv[1:]))
