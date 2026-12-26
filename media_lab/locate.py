"""Query a single, explicitly selected, short calibration clip. No cross-library discovery."""

from .decode import video, photo
from .motion import scan
from .portable import label, require, read, value, receipt
from .queries import solve


def locate(
    lib,
    key,
    question,
    *,
    encoder=None,
    tessdata=None,
    alphabet_font=None,
    reference=None,
):
    require(label(question, 200))
    with lib.transaction() as (db, doc):
        head = receipt(doc)
        item = doc["items"][key]
        asset = item["assets"][0]
        require(asset["kind"] in ("mov", "mp4"))
        blob = lib.asset(db, asset)
        subs = [
            dict(span=u["span"], raw=value(u))
            for u in item["units"]
            if u["channel"] == "subtitle"
        ]
    # Read no labels or sibling material. Keep the entire working set bounded;
    # long/high-resolution clips can use the streaming trace and strip commands.
    pics = []
    clocks = []
    pixels = 0
    for span, frame in video(blob, continuous=True):
        pixels += frame.width * frame.height
        require(len(pics) < 240 and pixels <= 32_000_000, "clip budget exceeded")
        pics.append(frame.to_image())
        clocks.append(span)
    rows = scan(blob)
    require([s for s, _ in rows] == clocks)
    obs = dict(rows=rows, pics=pics, subs=subs)
    if reference:
        kind = reference.suffix[1:].lower()
        require(kind in ("jpg", "jpeg", "png"))
        obs["reference"] = photo(read(reference), kind)
    result = solve(
        question, obs, encoder, (tessdata, alphabet_font) if tessdata else None
    )
    with lib.transaction() as (_, doc):
        require(receipt(doc) == head, "changed during query")
    return dict(item=key, receipt=head, calibration_only=True, **result)
