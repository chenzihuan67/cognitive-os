"""Issue references to generated samples. Optional stages require exact local public inputs."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.pilot_fixtures import movie, srt
from media_lab.portable import require, read, digest, encoded
from .project import create, head, Project

S = "reading"
PUBLIC_SPEECH = "63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715"


def demo(base, *, ocr=None, speech=None):
    from PIL import Image, ImageDraw, ImageFont

    root = base / "catalog"
    create(root)

    def live():
        return Project(root, head(root))

    doc = base / "notes.txt"
    doc.write_bytes("📖 目次\r\n\r\n城南口\n城南口".encode("utf-8-sig"))
    text = live().add([doc], S)
    pic = Image.new("RGB", (540, 200), "white")
    ImageDraw.Draw(pic).text(
        (90, 66), "GATE 47", fill="black", font=ImageFont.load_default(size=56)
    )
    image = base / "frame.png"
    pic.save(image)
    photo = live().add([image], S)
    live().correct(photo, 0, 0, "公开测试图")
    source = base / "video.mp4"
    side = base / "side.srt"
    movie(source, [pic] * 12, rate=4)
    srt(side, 400, 1600, "城南口站")
    vid = live().add([source, side], S)
    sub = live().find("城南口站")[0]["unit"]
    marks = [(text, 2, 0), (photo, 0, 1), (vid, sub, 0)]
    result = dict(citation_trial="public/1", ocr=0, speech=0)
    if ocr:
        for item in (photo, vid):
            info = live().screen(item, 0, "eng", ocr)
            require(info["status"] == "candidate" and not info["reused"])
            require(live().screen(item, 0, "eng", ocr)["reused"])
            matches = [r for r in live().find("GATE 47") if r["item"] == item]
            require(len(matches) == 1)
            n = matches[0]["unit"]
            _withhold(live(), (item, n, 0))
            live().correct(item, n, 0, "GATE 47")
            marks.append((item, n, 1))
            result["ocr"] += 1
    if speech:
        clip, model = speech
        require(digest(read(clip)) == PUBLIC_SPEECH)
        item = live().add([clip], S, speech=model, speech_model_id="tiny")
        _withhold(live(), (item, 0, 0))
        # Exercise a synthetic owner note, never count it as a word-level ASR grade.
        live().correct(item, 0, 0, "公开语音样本")
        marks.append((item, 0, 1))
        result["speech"] = 1
    p = live()
    bundle = p.cite(S, marks)
    plain = p.resolve(S, bundle)
    full = p.resolve(S, bundle, include_text=True)
    require(not any("body" in a for a in plain["items"]))
    require(
        len(full["items"]) == len(marks) and all("body" in a for a in full["items"])
    )
    require("城南口".encode() not in encoded([bundle, plain]))
    root = base / "moved"
    p.handover(root)
    require(live().resolve(S, bundle) == plain)
    try:
        p.resolve(S, bundle)
    except ValueError:
        pass
    else:
        raise AssertionError("retired host still active")
    live().withdraw(vid)
    failures = 0
    for op in (live().resolve, live().refresh_citations):
        try:
            op(S, bundle)
        except ValueError:
            failures += 1
    require(failures == 2)
    result.update(
        items=len(marks), moved=True, withdraw_blocks=failures, unreviewed_bodies=0
    )
    return result, [plain, full]


def _withhold(owner, mark):
    packet = owner.cite(S, [mark])
    try:
        owner.resolve(S, packet, include_text=True)
    except ValueError:
        return
    raise AssertionError("candidate became a body")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--ocr", type=Path)
    p.add_argument(
        "--speech", nargs=2, type=Path, metavar=("PUBLIC_SAMPLE", "WHISPER_TINY")
    )
    args = p.parse_args()
    with TemporaryDirectory() as td:
        result, _ = demo(Path(td).resolve(), ocr=args.ocr, speech=args.speech)
    print(json.dumps(result, sort_keys=True))
