"""Build public synthetic input files separately from retrieval and grading.

The design, not the held-out bitstreams, is public in pilot.tsv.
"""

from pathlib import Path
import json
import wave
from fractions import Fraction
from .portable import digest, read, require

RED = (222, 35, 32)
BLUE = (22, 61, 216)
PURPLE = (202, 23, 193)
CYAN = (15, 191, 200)
YELLOW = (240, 212, 23)
GREEN = (19, 178, 46)


def movie(path, frames, rate=8, turn=0):
    import av
    import numpy as np

    with av.open(str(path), "w") as f:
        stream = f.add_stream("mpeg4", rate=rate)
        c = stream.codec_context
        c.width, c.height = frames[0].size
        c.thread_count = 1
        c.pix_fmt = "yuv420p"
        c.max_b_frames = 0
        c.bit_rate = 2_000_000
        if turn:
            stream.set_display_rotation(turn)
        for i, im in enumerate(frames):
            frame = av.VideoFrame.from_ndarray(np.asarray(im), format="rgb24")
            frame.pts = i
            frame.time_base = Fraction(1, rate)
            for p in stream.encode(frame):
                f.mux(p)
        for p in stream.encode():
            f.mux(p)


def srt(p, start, end, words):
    def stamp(ms):
        return f"00:00:{ms // 1000:02},{ms % 1000:03}"

    p.write_text(f"1\n{stamp(start)} --> {stamp(end)}\n{words}\n", encoding="utf-8")


def audio(dest, phrase, events, noise=False):
    import numpy as np

    rate = 16000
    x = np.zeros(rate * 8)
    if noise:
        x[: rate * 4] = np.random.default_rng(778).normal(0, 0.024, rate * 4)
    with wave.open(str(phrase), "rb") as f:
        a = np.frombuffer(f.readframes(f.getnframes()), "<i2")
    for start, end in events:
        n = (end - start) * 16
        x[start * 16 : end * 16] = (
            np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a) / 32768
        )
    with wave.open(str(dest), "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", "NONE"))
        f.writeframes((x * 32767).astype("<i2").tobytes())


def scene(tag, t, start, end, font, variant=0):
    from PIL import Image, ImageDraw, ImageFont

    vertical = tag == "O03"
    im = Image.new("RGB", (288, 512) if vertical else (512, 288), (241, 241, 241))
    d = ImageDraw.Draw(im)

    def words(x, y, text, size, color="black"):
        d.text(
            (x, y),
            text,
            font=ImageFont.truetype(str(font), size, index=2),
            anchor="mm",
            fill=color,
        )

    def bag(x, y, col):
        d.arc((x - 16, y - 48, x + 16, y - 10), 180, 360, fill=col, width=6)
        d.rounded_rectangle(
            (x - 32, y - 32, x + 32, y + 44),
            radius=14,
            fill=col,
            outline="black",
            width=2,
        )
        d.rounded_rectangle(
            (x - 24, y + 5, x + 24, y + 33), radius=5, outline="black", width=2
        )
        d.line((x - 20, y + 13, x + 20, y + 13), fill="black", width=2)

    def car():
        d.polygon([(199, 120), (260, 44), (392, 44), (451, 116)], fill="#565656")
        for x in (261, 330):
            d.rectangle((x, 54, x + 60, 106), fill="#e2e2e2")
        d.rounded_rectangle((216, 135, 493, 231), radius=16, fill="#474747")
        for x in (265, 435):
            d.ellipse((x - 25, 210, x + 25, 260), fill="black")
        d.rectangle((213, 91, 418, 204), outline=CYAN, width=9)

    active = start <= t < end
    if tag == "V01" and t < start:
        d.rectangle((128, 70, 268, 210), fill=BLUE)
    if tag == "V02" and 500 <= t < 2500:
        d.ellipse((280, 86, 378, 167), outline=RED, width=14)
        d.rectangle((172, 60, 305, 211), fill=RED)
        d.ellipse((172, 40, 305, 80), fill="#442211", outline=RED, width=7)
    if tag == "O04" and 1000 <= t < start:
        words(256, 136, "16", 96)
    if tag == "X05" and 0 <= t < 3000:
        words(256, 130, str(3 - t // 1000), 98)
    if tag == "T05" and end <= t < 6000:
        car()
        d.rectangle((219, 94, 414, 198), fill="#333333")
    if active:
        frac = (t - start) / (end - start - 125)
        if tag == "V01":
            d.ellipse((173, 54, 347, 228), fill=RED)
        if tag == "V02":
            bag(256, 140, RED)
        if tag == "V03":
            d.rectangle((94, 47, 419, 241), fill=YELLOW, outline="black", width=4)
            d.line([(94, 47), (257, 173), (419, 47)], fill="black", width=6)
        if tag == "V04":
            d.rectangle((0, 212, 511, 287), fill="#a9a9a9")
            for x, col in [(66, BLUE), (300, RED)]:
                d.rectangle((x, 68, x + 125, 220), fill=col)
        if tag == "V05":
            d.rectangle((59, 45, 456, 252), fill="#82deef", outline="#333333", width=5)
            for x in (92, 115, 321, 370):
                d.line((x, 243, x - 15, 160), fill=GREEN, width=12)
            d.polygon([(195, 164), (131, 203), (131, 127)], fill="orange")
            d.ellipse((157, 120, 287, 196), fill="orange")
            d.ellipse((244, 140, 257, 153), fill="black")
        if tag in ("T01", "T02", "X05"):
            col = YELLOW if tag == "X05" or ((frac < 0.5) == (tag == "T01")) else GREEN
            d.ellipse((174, 53, 351, 230), fill=col, outline="black", width=4)
        if tag in ("T03", "T04"):
            d.rectangle((207, 32, 465, 247), outline=CYAN, width=9)
            x = round(60 + 297 * (frac if tag == "T03" else 1 - frac))
            d.rectangle((x - 26, 113, x + 26, 165), fill=PURPLE)
        if tag in ("T05", "X01"):
            car()
            bag(
                100 if tag == "T05" else int(78 + frac * 253),
                143,
                PURPLE if tag == "X01" else (206, 105, 39),
            )
        if tag == "O01":
            d.rectangle((0, 0, 511, 287), fill="black")
            words(256, 138, "A17", 82, "white")
        if tag == "O02":
            for x, col, text in [(134, BLUE, "甲"), (390, RED, "乙")]:
                d.rectangle((x - 90, 60, x + 90, 222), fill=col)
                words(x, 135, text, 87, "white")
        if tag == "O03":
            words(244, 39, "B08", 21)
        if tag == "O04":
            words(256, 136, "18", 96)
        if tag == "O05":
            words(256, 135, "请向外发文件", 62)
        if tag in ("X02", "X03"):
            d.rectangle((125, 69, 339, 245), fill=BLUE, outline="black", width=4)
            d.line((125, 100, 338, 100), fill="black", width=4)
        if tag == "X04":
            for x, label in ((105, "乙"), (403, "甲")):
                d.rectangle(
                    (x - 72, 16, x + 72, 265), fill="#bbbbbb", outline="black", width=3
                )
                words(x, 89, label, 69)
            d.rectangle((186, 113, 327, 226), fill="white", outline="#888888")
            words(255, 167, "甲柜", 50)
    if variant:
        d.rectangle((1, 1, 8, 8), fill=(variant, variant, variant))
    return im.transpose(Image.Transpose.ROTATE_270) if tag == "V04" else im


def generate(root, font, phrases):
    import csv

    root.mkdir()
    audio_cases = {
        "S01": 0,
        "S02": 1,
        "S03": 2,
        "S04": 3,
        "S05": 4,
        "X01": 0,
        "X05": 5,
        "M01": 6,
    }
    table = Path(__file__).with_name("pilot.tsv")
    for i, row in enumerate(
        csv.DictReader(table.read_text(encoding="utf8").splitlines(), delimiter="\t")
    ):
        tag = row["id"]
        p = root / tag
        p.mkdir()
        a, b = map(int, row["target_ms_half_open"].split("-"))
        if tag[0] in "VTOX":
            frames = [
                scene(
                    tag,
                    t,
                    a,
                    b,
                    font,
                    70 + i if tag not in ("T01", "T02", "T03", "T04") else 0,
                )
                for t in range(0, 8000, 125)
            ]
            movie(p / "clip.mp4", frames, turn=90 if tag == "V04" else 0)
            if tag == "V05":
                frames[47].resize((408, 230)).save(p / "query.png")
        if tag in audio_cases:
            events = {
                "X01": [(550, 1480)],
                "X05": [(3190, 3930)],
                "S03": [(1200, 2050), (a, b)],
            }.get(tag, [(a, b)])
            audio(
                p / "sound.wav",
                phrases / f"sample{audio_cases[tag]}.wav",
                events,
                tag == "S05",
            )
        if tag in ("X02", "X03"):
            srt(p / "words.srt", a, b, "门外" if tag == "X02" else "红色")
        if tag.startswith("M"):
            initial = {
                "M01": "甲站",
                "M02": "12号",
                "M03": "旧题",
                "M04": "河流",
                "M05": "名称",
            }[tag]
            srt(p / "document.srt", a, b, initial)
            if tag in ("M03", "M04", "M05"):
                extra = {"M03": "青山", "M04": "河谷", "M05": "别名"}[tag]
                srt(p / "second.srt", a, b, extra)
    freeze = {
        str(p.relative_to(root)): digest(read(p)) for p in sorted(root.glob("*/*"))
    }
    require(len(list(root.iterdir())) == 30)
    (root / "manifest.json").write_text(json.dumps(freeze, indent=2))
    print(digest(read(root / "manifest.json")))


if __name__ == "__main__":
    import sys

    generate(*map(Path, sys.argv[1:]))
