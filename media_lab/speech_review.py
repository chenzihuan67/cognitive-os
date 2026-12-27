"""Read-only alternate speech review for an explicitly selected public source."""

from fractions import Fraction

from .library import TRACK
from .decode import AUDIO, VIDEO, profile, transcribe, speech_tag, PINS
from .portable import MAX_UNITS, number, label, receipt, require, value


def align(original, proposed):
    """Group overlapping intervals. Do not join adjacent or merely similar words."""
    parts = []
    for side, rows in enumerate([original, proposed]):
        require(len(rows) <= MAX_UNITS)
        for index, unit in enumerate(rows):
            if unit["channel"] != "speech":
                continue
            start, end, num, den = unit["span"]
            require(
                number(start)
                and number(end, 1)
                and start < end
                and number(num, 1)
                and number(den, 1)
            )
            scale = Fraction(num, den)
            require(end * scale <= 121 and label(value(unit)))
            row = dict(span=unit["span"], text=value(unit))
            if side == 0:
                row.update(unit=index, revision=len(unit["history"]))
            parts.append((scale * start, scale * end, side, index, row))
    groups = []
    for a, b, side, _, row in sorted(parts):
        if not groups or a >= groups[-1][1]:
            groups.append([a, b, [], []])
        group = groups[-1]
        group[1] = max(group[1], b)
        group[side + 2].append(row)
    decisions = []
    for start, end, stored, alternate in groups:
        if not stored:
            state = "added"
        elif not alternate:
            state = "missing"
        elif len(stored) != 1 or len(alternate) != 1:
            state = "segmentation"
        else:

            def length(r):
                a, b, n, d = r["span"]
                return (b - a) * Fraction(n, d)

            union = end - start
            overlap = length(stored[0]) + length(alternate[0]) - union
            if overlap * 2 < union:
                state = "timing"
            elif stored[0]["text"] != alternate[0]["text"]:
                state = "disagreement"
            else:
                state = "same_text"
        decisions.append(dict(status=state, stored=stored, alternate=alternate))
    return decisions


def review(lib, key, folder, model_id, *, expected=None):
    """No re-ingest, no cache mutation, and no approval or training by consensus."""
    with lib.transaction() as (db, doc):
        head = receipt(doc)
        require(expected is None or head == expected, "outdated library")
        item = doc["items"][key]
        asset = item["assets"][0]
        require(asset["kind"] in AUDIO + VIDEO)
        blob = lib.asset(db, asset)
    if model_id == "vosk-cn":
        from .vosk_review import recognize
        from .decode import pcm16, waveform

        # Only the selected audio is passed over the bounded worker pipe.
        pcm = pcm16(waveform(blob, asset["kind"]))
        target, revision, rows = recognize(pcm, folder)
    else:
        revision = PINS[speech_tag(model_id)]["rev"]
        options = dict(speech=folder, speech_model_id=model_id)
        target = profile(item["assets"], **options)
        # A different frame selection is not a new speech engine.
        if asset["kind"] in VIDEO and item["profile"].partition(TRACK)[0] == profile(
            item["assets"], **options, scene_marks=True
        ):
            target = item["profile"].partition(TRACK)[0]
        rows = transcribe(blob, asset["kind"], folder, model_id=model_id)
    result = align(item["units"], rows)
    with lib.transaction() as (_, doc):
        require(receipt(doc) == head, "changed during review")
    original = item["profile"].partition(TRACK)[0]
    return dict(
        item=key,
        receipt=head,
        original_profile=original,
        alternate_profile=target,
        distinct_profile=target != original,
        model_revision=revision,
        has_alternate_segments=bool(rows),
        segments=result,
        automatic_update=False,
    )
