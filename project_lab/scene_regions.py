"""Offline spatial sensitivity controls for the public scene experiment.

Only pre-approved clips are selected by the caller. No project mutator,
additional model, tracking assumption or foreground category is involved.
"""

from media_lab.portable import require
from media_lab.vision import normalized, profile


def regions(pictures):
    """Rank equal squares in the common centre. Use exact RGB differences."""
    import numpy as np

    require(len(pictures) == 5, "five pictures required")
    w, h = pictures[0].size
    require(8 <= min(w, h) and max(w, h) <= 3840 and w * h <= 3840 * 2160)
    side = min(w, h) // 8
    x0, y0 = (w - 8 * side) // 2, (h - 8 * side) // 2
    change = np.zeros((8, 8), dtype=np.int64)
    previous = None
    for image in pictures:
        require(image.size == (w, h) and image.mode == "RGB", "inconsistent pictures")
        square = image.crop((x0, y0, x0 + 8 * side, y0 + 8 * side))
        current = np.asarray(square, dtype=np.int16)
        if previous is not None:
            diff = np.abs(current - previous).reshape(8, side, 8, side, 3)
            change += diff.sum(axis=(1, 3, 4), dtype=np.int64)
        previous = current

    def box(index):
        row, col = divmod(index, 8)
        x, y = x0 + col * side, y0 + row * side
        return x, y, x + side, y + side

    order = sorted(range(64), key=change.flat.__getitem__)
    return {
        "low": [box(i) for i in order[:16]],
        "high": [box(i) for i in order[-16:]],
    }, bool(change.flat[order[15]] < change.flat[order[-16]])


def measure(pictures, encoders, *, guard):
    """Call guard before work, between calls and before returning any result."""
    import numpy as np

    guard()
    ids = [profile(e) for e in encoders]
    require(len(ids) == len(set(ids)) == 2, "two trusted encoders required")
    masks, separated = regions(pictures)
    output = {}
    for name, boxes in masks.items():
        columns = [[], []]
        visible = True
        for frame in pictures:
            guard()
            image = frame.copy()
            for box in boxes:
                image.paste((128, 128, 128), box)
            visible &= max(hi - lo for lo, hi in image.getextrema()) > 4
            for slot, encoder in enumerate(encoders):
                guard()
                require(profile(encoder) == ids[slot], "changed encoder")
                columns[slot].append(
                    normalized(encoder.image(image.copy()), encoder.dimension)
                )
                guard()
        output[name] = ([np.stack(c) for c in columns], visible)
    require(ids == [profile(e) for e in encoders], "changed encoder")
    guard()
    return output, separated


def retain(original, masked):
    """An occlusion control never proposes a new answer. Zero is a valid class."""
    require(set(masked) == {"low", "high"})
    require(
        all(
            x is None or type(x) is int and 0 <= x < 4
            for x in (original, *masked.values())
        ),
        "invalid scene decision",
    )
    return {
        "low": original if masked["low"] == original else None,
        "high": original if masked["high"] == original else None,
        "both": original if masked["low"] == masked["high"] == original else None,
    }
