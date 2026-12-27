"""Two opposite teaching conventions over identical synthetic images. No exported features."""

from contextlib import closing
import io
import sqlite3

from media_lab import vision
from media_lab.portable import digest, encoded, require
from media_lab.transient import _Session
from . import visual


def tiles():
    """Four reference images and one independent query tile."""
    from PIL import Image, ImageDraw

    output = []
    for shape, shift in (
        ("bands", -3),
        ("bands", 4),
        ("dots", -4),
        ("dots", 3),
        ("bands", 0),
    ):
        image = Image.new("RGB", (224, 224), (232, 235, 238))
        pen = ImageDraw.Draw(image)
        if shape == "bands":
            for n in range(0, 224, 28):
                pen.rectangle((n + shift, 0, n + shift + 12, 223), fill=(25, 52, 103))
        else:
            for y in range(20, 224, 40):
                for x in range(20, 224, 40):
                    pen.ellipse(
                        (x - 11 + shift, y - 11, x + 11 + shift, y + 11),
                        fill=(146, 65, 35),
                    )
        f = io.BytesIO()
        image.save(f, format="PNG")
        output.append(f.getvalue())
    return output


class Mobile:
    """Test retrieval using the unmodified public graph's 1000 class scores."""

    dimension = 1000
    limit = 5

    def __init__(self, weights):
        from media_lab.contained_vision import cpu_session
        from media_lab.real_vision import SHA

        self.identity = "public-tile-logits-v1/" + SHA
        self.engine = cpu_session(weights)
        self.calls = 0

    def image(self, picture):
        import av
        from media_lab.real_vision import tensor

        self.calls += 1
        require(self.calls <= self.limit, "unexpected image inference")
        frame = av.VideoFrame.from_image(picture)
        return self.engine.run(None, {"data": tensor(frame)})[0][0]


class SequenceMobile(Mobile):
    limit = 10


def exercise(tag, encoder):
    require(type(tag) is bytes and tag in (b"first", b"second"))
    words = ["blue", "red"] if tag == b"first" else ["red", "blue"]
    with closing(sqlite3.connect(":memory:")) as db:
        lib = _Session(db)
        keys = []
        for blob in tiles():
            asset = dict(kind="png", sha=digest(blob), size=len(blob))
            keys.append(lib._ingest("example", [asset], [blob]))
        require(len(set(keys)) == 5)
        refs = []
        for i, key in enumerate(keys[:-1]):
            lib.correct(key, 0, 0, words[i // 2])
            refs.append((key, 0, 1))
        first = vision.build(lib, encoder, limit=2)
        follow = vision.build(lib, encoder)
        require(first["encoded"] == follow["reused"] == 2 and follow["encoded"] == 3)
        query = keys[-1]
        stamp = lib.current()
        result = visual.suggest(lib, encoder, query, 0, refs)
        require(
            result["status"] == "suggestion"
            and result["text"] == words[0]
            and not result["confirmed"]
        )
        require(lib.current() == stamp and len(result["support"]) == 2)
        class_bit = result["text"] == "blue"
        lib.correct(keys[0], 0, 1, words[1])
        try:
            visual.suggest(lib, encoder, query, 0, refs)
        except ValueError:
            pass
        else:
            raise ValueError("stale example reused")
        lib.withdraw(keys[0])
        try:
            visual.suggest(lib, encoder, query, 0, refs)
        except KeyError:
            pass
        else:
            raise ValueError("withdrawn example reused")
        for key in keys[1:]:
            lib.withdraw(key)
        require(encoder.calls == 5)
        with lib.transaction() as (db, doc):
            require(not doc["items"] and len(doc["denied"]) == 5)
            require(db.execute("SELECT count(*) FROM cache").fetchone() == (0,))
            require(db.execute("SELECT count(*) FROM assets").fetchone() == (0,))
            require(
                all(path == "" for _, _, path in db.execute("PRAGMA database_list"))
            )
    return dict(
        blue=class_bit,
        images=encoder.calls,
        reused=2,
        revision_rejected=True,
        withdrawal_rejected=True,
        cache_empty=True,
        assets_empty=True,
        only_memory=True,
    )


def expected(first):
    require(type(first) is bool)
    return dict(
        blue=first,
        images=5,
        reused=2,
        revision_rejected=True,
        withdrawal_rejected=True,
        cache_empty=True,
        assets_empty=True,
        only_memory=True,
    )


def validate(result, first):
    require(
        encoded(result) == encoded(expected(first)), "unexpected synthetic observation"
    )


class Grid:
    """Model-free spatial color features for testing a second CPU implementation."""

    identity = "synthetic-grid-12-rgb/1"
    dimension = 12 * 12 * 3

    def __init__(self):
        self.calls = 0

    def image(self, picture):
        import numpy as np
        from PIL import Image

        self.calls += 1
        tiny = picture.convert("RGB").resize((12, 12), Image.Resampling.BILINEAR)
        return np.asarray(tiny, dtype=np.float32).reshape(-1) / 127.5 - 1
