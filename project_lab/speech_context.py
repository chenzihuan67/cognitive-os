"""Compare a short utterance with its own preceding sound, never generated hints."""

from media_lab import decode, vosk_review
from media_lab.portable import label, number, require

RATE = 16000


def compare(pcm, start, stop, lead, folder, current):
    """Half-open sample coordinates; crossing words are never credited to the target."""
    require(number(start) and number(stop) and number(lead))
    require(start < stop <= len(pcm) and stop - start <= 8 * RATE and lead <= 4 * RATE)
    left = max(0, start - lead)

    def read(offset):
        current()
        data = decode.pcm16(pcm[offset:stop])
        engine, model, rows = vosk_review.recognize(data, folder)
        current()
        clean, crossing = [], []
        for row in rows:
            a, b, unit, rate = row["span"]
            require(0 <= a < b <= stop - offset and (unit, rate) == (1, RATE))
            x, y = offset + a, offset + b
            if y > start:
                (crossing if x < start else clean).append(
                    dict(word=row["raw"], span=[x, y])
                )
        return (engine, model), dict(target=clean, crossing=crossing)

    profile, direct = read(start)
    if left == start:
        with_context = direct
        state = "no_context"
    else:
        other, with_context = read(left)
        require(profile == other, "speech backend changed during comparison")

        def text(data):
            return "".join(w["word"] for w in data["target"])

        a, b = text(direct), text(with_context)
        if with_context["crossing"]:
            state = "boundary"
        elif not (a and b):
            state = "insufficient"
        else:
            state = "agreed" if a == b else "disputed"
    return dict(
        sample_rate=RATE,
        window=[start, stop],
        context_start=left,
        engine=profile[0],
        model=profile[1],
        direct=direct,
        context=with_context,
        state=state,
        model_calls=1 + int(left < start),
        confirmed=False,
        committed=False,
    )


def review(view, scope, key, start, stop, folder, *, lead=24000):
    require(label(scope, 80) and label(key, 32))
    with view.transaction() as (db, doc):
        item = doc["items"][key]
        require(item["scope"] == scope, "wrong scope")
        asset = item["assets"][0]
        require(asset["kind"] in decode.AUDIO + decode.VIDEO)
        data = view.asset(db, asset)
    pcm = decode.waveform(data, asset["kind"])
    return dict(
        compare(pcm, start, stop, lead, folder, view.current),
        item=key,
        receipt=view.current(),
    )
