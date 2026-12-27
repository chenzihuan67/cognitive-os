"""Two synthetic conventions for an in-memory video lesson. No source paths or exports."""

from contextlib import closing
from fractions import Fraction
import io
import sqlite3

from media_lab import vision
from media_lab.portable import digest, encoded, require
from media_lab.transient import _Session
from . import transitions


def frames(n):
    from PIL import Image, ImageDraw

    result = []
    for state in range(2):
        image = Image.new("RGB", (224, 224), (221 - 3 * n, 224, 212 + n))
        pen = ImageDraw.Draw(image)
        pos = (n * 3) % 13
        if state == 0:
            for x in range(-32, 224, 32):
                pen.rectangle((x + pos, 0, x + pos + 14, 223), fill=(25, 57 + n, 105))
        else:
            for x in range(-16, 265, 40):
                for y in range(5, 241, 40):
                    pen.ellipse(
                        (x - 13 + pos, y - 13, x + 13 + pos, y + 13),
                        fill=(150, 68, 41 + n),
                    )
        result.append(image)
    return result


def clip(n, reverse=False):
    import av

    require(type(n) is int and 0 <= n <= 12)
    images = frames(n)
    with io.BytesIO() as buffer:
        with av.open(buffer, "w", format="mp4") as out:
            stream = out.add_stream("mpeg4", rate=1)
            context = stream.codec_context
            context.width, context.height = images[0].size
            context.pix_fmt = "yuv420p"
            context.max_b_frames = 0
            context.thread_count = 1
            context.bit_rate = 1500000
            for i, image in enumerate(images[::-1] if reverse else images):
                frame = av.VideoFrame.from_image(image)
                frame.pts = i
                frame.time_base = Fraction(1)
                for packet in stream.encode(frame):
                    out.mux(packet)
            for packet in stream.encode():
                out.mux(packet)
        return buffer.getvalue()


def exercise(tag, encoder):
    require(tag in (b"first", b"second"))
    left, right = ("alpha", "beta") if tag == b"first" else ("beta", "alpha")
    with closing(sqlite3.connect(":memory:")) as db:
        view = _Session(db)
        refs = []
        keys = []
        for n in (0, 1, 3, 2, 4):
            reverse = n in (1, 4)
            raw = clip(n, reverse)
            asset = dict(kind="mp4", sha=digest(raw), size=len(raw))
            key = view._ingest("public", [asset], [raw])
            keys.append(key)
            if n in (0, 1, 3):
                view.correct(key, 0, 0, right if reverse else left)
                view.correct(key, 1, 0, left if reverse else right)
                refs.append((key, 0, 1, 1, 1))
        require(len(set(keys)) == 5)
        require(vision.build(view, encoder, limit=3)["stop"] == "limit")
        resumed = vision.build(view, encoder)
        require(
            resumed["reused"] == 3 and resumed["encoded"] == 7 and encoder.calls == 10
        )
        for k, expected_pair in zip(
            keys[3:], [(left, right), (right, left)], strict=True
        ):
            res = transitions.suggest(view, encoder, k, 0, 1, refs, preview=True)
            require(
                len(res["without"]) == 3
                and all(
                    r["effect"] == "lost" and r["reason"] == "sources"
                    for r in res["without"]
                )
            )
            require(
                res["status"] == "suggestion"
                and (res["before"], res["after"]) == expected_pair
            )
            require(not res["committed"] and not res["confirmed"])
        view.correct(keys[0], 0, 1, right)
        try:
            transitions.suggest(view, encoder, keys[-1], 0, 1, refs)
        except ValueError:
            pass
        else:
            raise ValueError("stale change reference")
        view.withdraw(keys[0])
        try:
            transitions.suggest(view, encoder, keys[-1], 0, 1, refs)
        except KeyError:
            pass
        else:
            raise ValueError("withdrawn pair reused")
        for k in keys[1:]:
            view.withdraw(k)
        require(encoder.calls == 10)
        with view.transaction() as (db, doc):
            require(not doc["items"] and len(doc["denied"]) == 5)
            require(db.execute("SELECT count(*) FROM cache").fetchone() == (0,))
            require(db.execute("SELECT count(*) FROM assets").fetchone() == (0,))
            require(
                all(path == "" for _, _, path in db.execute("PRAGMA database_list"))
            )
    return dict(
        first=left == "alpha",
        clips=5,
        encoded=encoder.calls,
        reused=3,
        orders=2,
        post_index_calls=encoder.calls - 10,
        stale_refused=True,
        withdrawn_refused=True,
        cleared=True,
    )


def expected(first):
    require(type(first) is bool)
    return dict(
        first=first,
        clips=5,
        encoded=10,
        reused=3,
        orders=2,
        post_index_calls=0,
        stale_refused=True,
        withdrawn_refused=True,
        cleared=True,
    )


def validate(record, first):
    require(encoded(record) == encoded(expected(first)))
