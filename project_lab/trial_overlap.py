"""Feasibility checks for paired trial counts, without item data or IDs.

Within each mode, questions stay known or novel. Strict can retain the
ordinary answer or withhold it. A maximum of 32 questions bounds the search.
"""

from media_lab.portable import require


def _splits(row, mode, changes):
    """Partition persistent errors. Give the harm range for EACH partition."""

    def count(key):
        return row[mode + "_" + key]

    before, after = count("before_novel_wrong"), count("after_novel_wrong")
    novel = before + count("before_novel_held")
    require(novel == after + count("after_novel_held"))
    corrected = changes["corrected"]
    spare = count("before_held") - (count("gained") - corrected)
    require(spare >= 0)
    persistent = changes["still_wrong"]
    low = max(0, persistent - min(before, after))
    high = min(
        count("before_wrong") - corrected, persistent - max(0, before + after - novel)
    )
    lost = count("lost")
    listed = lost + count("new_errors")
    for known in range(low, high + 1):
        # A new known error was previously either held or correct. Only
        # the latter also appears in losses, so deduct this intersection.
        new = count("after_wrong") - known
        least, most = max(0, new - spare), min(lost, new)
        if least <= most:
            yield (known, persistent - known), listed - most, listed - least


def _exclusive(row, regular, strict, strict_corrected, forced, returned):
    """Count strict-only new errors inside persistent ordinary mistakes.

    In each group take the persistent ordinary mistakes and remove
    those always wrong under strict. The remaining questions can be
    newly answered by strict, newly withheld, or withheld both times.
    The first two uses compete for the same slots.
    """
    low = high = withheld_min = withheld_max = capacity = 0
    for field, p, q in zip(("wrong", "novel_wrong"), regular, strict, strict=True):
        if q > p:
            return None
        slots = p - q
        before = row["strict_before_" + field] - q
        after = row["strict_after_" + field] - q
        # Other places for a strict baseline mistake are regular errors
        # that were corrected or withheld at the end. Novel ones cannot
        # be corrected under either rule.
        fixed, reserved = (strict_corrected, forced) if field == "wrong" else (0, 0)
        cleared = row["regular_before_" + field] - p
        new = row["regular_after_" + field] - p
        minimum = max(0, before - cleared + reserved)
        first = max(0, after - new)
        last = min(after, slots - minimum)
        most = min(before - fixed, slots - first)
        if first > last or minimum > most:
            return None
        low += first
        high += last
        withheld_min += minimum
        withheld_max += most
        # A slot that neither direction can use cannot be lent to
        # the other group when the total number withheld is fixed.
        capacity += min(slots, most + last)
    if returned is not None:
        if not withheld_min <= returned <= withheld_max:
            return None
        high = min(high, capacity - returned)
    return low, high


def validate(row, errors, returned=None):
    """All distinct regressions are ordinary harms or strict-only changes."""
    joint = row["joint_gained"]
    corrected = errors["regular"]["corrected"]
    strict_corrected = errors["strict"]["corrected"]
    require(strict_corrected <= min(joint, corrected))
    # A joint gain not supplied by a held ordinary question uses an
    # ordinary correction. If strict didn't also correct it, strict must
    # have held that baseline error.
    from_held = row["regular_gained"] - corrected
    forced = max(0, joint - from_held - strict_corrected)
    require(corrected - forced >= strict_corrected)
    # Strict-only losses belong to questions correct under ordinary
    # both times, excluding those correct under strict at the end.
    lost = row["strict_lost"]
    retained = row["regular_before_correct"] - row["regular_lost"]
    least = max(0, lost - row["regular_lost"])
    most = min(lost, retained - (row["strict_after_correct"] - joint))
    require(least <= most)
    harm = row["harmed_cases"]
    strict = list(_splits(row, "strict", errors["strict"]))
    for regular, low, high in _splits(row, "regular", errors["regular"]):
        for other, minimum, maximum in strict:
            if not minimum <= harm <= high + maximum:
                continue
            extra = _exclusive(row, regular, other, strict_corrected, forced, returned)
            if (
                extra is not None
                and low + least + extra[0] <= harm <= high + most + extra[1]
            ):
                return
    raise ValueError("inconsistent paired changes")
