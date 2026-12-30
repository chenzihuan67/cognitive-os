"""Explicit OCR of a selected public frame using Cognitive OS' existing bounded worker."""

import io

from .decode import frames
from .library import unit
from .portable import number, receipt, require


def read_screen(lib, key, n, lang, tessdata):
    from cognitive_os.file_ocr import REVISION, worker_extract

    require(number(n) and lang in ("eng", "jpn", "chi_sim"))
    tag = [n, lang, REVISION]
    with lib.transaction() as (db, doc):
        stamp = receipt(doc)
        item = doc["items"][key]
        u = item["units"][n]
        require(u["channel"] in ("image", "frame"))
        ready = [
            i for i, row in enumerate(item["units"]) if row.get("ocr", [])[:3] == tag
        ]
        if tag in item.get("empty_ocr", []):
            return dict(status="insufficient", units=[], reused=True)
        if ready:
            return dict(status="candidate", units=ready, reused=True)
        asset = item["assets"][0]
        blob = lib.asset(db, asset)
    _, image = next(frames(asset, blob, [u]))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    data = worker_extract("png", buf.getvalue(), lang, tessdata)
    with lib.transaction() as (db, current):
        require(receipt(current) == stamp, "stale OCR")
        rows = current["items"][key]["units"]
        indices = []
        for line in data["lines"]:
            if not line["text"].strip():
                continue
            row = unit("ocr", line["text"], u["span"])
            row["ocr"] = tag + [line["bbox"], data["engine"]]
            indices.append(len(rows))
            rows.append(row)
        if not indices:
            current["items"][key].setdefault("empty_ocr", []).append(tag)
        lib.commit(db, current)
        return dict(
            status="candidate" if indices else "insufficient",
            units=indices,
            reused=False,
        )
