"""Optional, explicit printed-code alphabet, kept separate from unrestricted OCR."""

from functools import lru_cache
from .portable import read, require

CODES = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
ORDINALS = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥上下左右东南西北中"


def norm(mask):
    import numpy as np
    from PIL import Image

    im = Image.fromarray(mask.astype(np.uint8) * 255)
    box = im.getbbox()
    require(box)
    z = np.asarray(im.crop(box).resize((28, 32)), float).ravel()
    return z / np.linalg.norm(z)


@lru_cache(maxsize=4)
def bank(font, alphabet):
    import io
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    face = ImageFont.truetype(io.BytesIO(read(font, 40 << 20)), 92, index=2)

    def glyph(c):
        im = Image.new("L", (160, 160))
        ImageDraw.Draw(im).text((80, 80), c, anchor="mm", font=face, fill=255)
        return norm(np.asarray(im) > 127)

    return np.stack([glyph(c) for c in alphabet])


def recognize(image, font, alphabet):
    import numpy as np

    require(alphabet in (CODES, ORDINALS))
    pixels = np.asarray(image)
    mask = pixels < 128
    if not mask.any():
        return None
    if alphabet == CODES:
        ix = np.flatnonzero(mask.any(axis=0))
        chunks = np.split(ix, np.flatnonzero(np.diff(ix) > 1) + 1)
        if not 2 <= len(chunks) <= 10:
            return None
        parts = [mask[:, x[0] : x[-1] + 1] for x in chunks]
    else:
        parts = [mask]
    text = ""
    sims = []
    for part in parts:
        v = bank(font, alphabet) @ norm(part)
        idx = int(v.argmax())
        if v[idx] < 0.74 or v[idx] - np.partition(v, -2)[-2] < 0.022:
            return None
        text += alphabet[idx]
        sims.append(round(float(v[idx]), 3))
    return dict(symbols=text, similarity=sims)
