"""Optional, explicit printed-code alphabet, kept separate from unrestricted OCR."""

from functools import lru_cache
from .portable import read, require

CODES = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
ORDINALS = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥上下左右东南西北中"


def norm(mask, *, preserve=False):
    import numpy as np
    from PIL import Image

    im = Image.fromarray(mask.astype(np.uint8) * 255)
    box = im.getbbox()
    require(box)
    im = im.crop(box)
    if preserve:
        # Squashing each character to the same width loses the difference
        # between a narrow zero and a wide O. Keep both shape descriptors.
        from PIL import ImageOps

        im = ImageOps.pad(im, (32, 32), color=0)
    else:
        im = im.resize((28, 32))
    z = np.asarray(im, float).ravel()
    return z / np.linalg.norm(z)


def descriptor(mask, alphabet):
    import numpy as np

    shape = norm(mask)
    if alphabet != CODES:
        return shape
    return np.concatenate((shape, norm(mask, preserve=True))) / np.sqrt(2)


@lru_cache(maxsize=4)
def bank(font, alphabet):
    import io
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    face = ImageFont.truetype(io.BytesIO(read(font, 40 << 20)), 92, index=2)

    def glyph(c):
        im = Image.new("L", (160, 160))
        ImageDraw.Draw(im).text((80, 80), c, anchor="mm", font=face, fill=255)
        return descriptor(np.asarray(im) > 127, alphabet)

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
        v = bank(font, alphabet) @ descriptor(part, alphabet)
        idx = int(v.argmax())
        if v[idx] < 0.74 or v[idx] - np.partition(v, -2)[-2] < 0.022:
            return None
        text += alphabet[idx]
        sims.append(round(float(v[idx]), 3))
    return dict(symbols=text, similarity=sims)
