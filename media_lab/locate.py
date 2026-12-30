"""Query a single, explicitly selected, short calibration clip. No cross-library discovery."""

from .decode import photo
from .motion import scan
from .portable import label, require, read, value, receipt
from .queries import solve, measurements_only


def snapshot(lib, key, *, suggest=False, expected=None):
    with lib.transaction() as (db, doc):
        head = receipt(doc)
        require(expected is None or expected == head, "outdated library")
        require(not suggest or expected == head, "teaching requires current receipt")
        item = doc["items"][key]
        asset = item["assets"][0]
        require(asset["kind"] in ("mov", "mp4"))
        blob = lib.asset(db, asset)
        subs = [
            dict(span=u["span"], raw=value(u))
            for u in item["units"]
            if u["channel"] == "subtitle"
        ]
        # Only the selected video's own speech can serve as an audio cue.
        spoken = [
            dict(span=u["span"], text=value(u), unit=i, revision=len(u["history"]))
            for i, u in enumerate(item["units"])
            if u["channel"] == "speech" and u["asset"] == 0
        ]
        if suggest:
            from .library import proposals

            cues = {c["unit"]: c for c in spoken}
            for source, n, text, refs in proposals(doc):
                if key == source and n in cues:
                    cues[n].update(suggestion=text, support=refs)
    return head, blob, subs, spoken


def timeline(lib, key, questions, *, suggest=False, expected=None):
    """One read, one clock, one final authority check for the entire batch."""
    require(type(questions) is list and 1 <= len(questions) <= 16)
    require(
        all(label(q, 200) and measurements_only(q) for q in questions),
        "timeline accepts only calibrated measurement queries",
    )
    head, blob, subs, spoken = snapshot(lib, key, suggest=suggest, expected=expected)
    rows = scan(blob)
    obs = dict(rows=rows, subs=subs, spoken=spoken)
    answers = [solve(question, obs) for question in questions]
    with lib.transaction() as (_, doc):
        require(receipt(doc) == head, "changed during query")
    return dict(
        item=key,
        receipt=head,
        calibration_only=True,
        decoded=len(rows),
        results=answers,
    )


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
    head, blob, subs, spoken = snapshot(lib, key)
    # Routes using colour, timed subtitles or motion only keep measurements.
    pics = []
    rows = scan(blob, pictures=None if measurements_only(question) else pics)
    obs = dict(rows=rows, pics=pics, subs=subs, spoken=spoken)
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
