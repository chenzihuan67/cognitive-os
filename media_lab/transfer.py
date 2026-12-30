"""Owner-requested, scoped generalization to unseen sentences with traceable counterexamples."""

from itertools import islice
import unicodedata

from .library import hit, transferable, independent, source_groups
from .portable import label, require, number, receipt


def propose_term(lib, term):
    """Hold prefix and suffix fixed, learn one literal substitution across different contexts.

    No regex, automatic edit or inference of identity. Unexplained changes veto
    the candidate. Keep separate from exact correction reuse.
    """
    require(label(term, 48) and len(term) >= 2)
    with lib.transaction() as (_, doc):
        return _proposals(doc, term)


def _proposals(doc, term):
    return list(islice(iter_proposals(doc, term), 20))


def _fold(text):
    # Only for declining a suggestion or discounting duplicate contexts.
    # Do not match or rewrite source strings with this representation.
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _name(c):
    folded = unicodedata.normalize("NFKC", c)
    return all(ord(s) < 0x0530 for s in folded) and (folded.isalnum() or folded == "_")


def _edge(c):
    """Conservative term edges for the stdlib-only experiment, not a tokenizer.

    Keep common printable Latin, punctuation, CJK, kana and precomposed
    Hangul edges. Defer unfamiliar boundaries instead of cutting a cluster.
    """
    n = ord(c)
    return (
        (
            0x20 <= n <= 0x02AF
            or 0x0370 <= n <= 0x052F
            or 0x2000 <= n <= 0x206F
            or 0x3000 <= n <= 0x30FF
            or 0x3400 <= n <= 0x9FFF
            or 0xAC00 <= n <= 0xD7A3
            or 0xFF01 <= n <= 0xFF60
        )
        and unicodedata.category(c)[0] not in "CM"
        and c not in "\u2028\u2029"
    )


def _seams(left, fragment, right):
    return all(
        _edge(ch) for ch in left[-1:] + fragment[:1] + fragment[-1:] + right[:1]
    ) and not (
        (left and _name(left[-1]) and _name(fragment[0]))
        or (right and _name(right[0]) and _name(fragment[-1]))
    )


def _distinct(raw, term, replacement):
    left, _, right = raw.partition(term)
    if any(unicodedata.category(ch) == "Cf" for ch in raw + replacement):
        return False
    if not (_seams(left, term, right) and _seams(left, replacement, right)):
        return False
    # If both names occur the sentence may be distinguishing them explicitly.
    other = _fold(replacement)
    return bool(other) and other not in _fold(left) and other not in _fold(right)


def iter_proposals(doc, term):
    """All candidates on a validated snapshot, including those beyond the UI cap."""
    require(label(term, 48) and len(term) >= 2)
    stamp = receipt(doc)
    groups = {}
    pending = []
    for key, item in doc["items"].items():
        for n, u in enumerate(item["units"]):
            raw = u["raw"]
            start = raw.find(term)
            if start < 0 or raw.find(term, start + 1) != -1:
                continue
            group = (item["scope"], u["channel"])
            if not u["history"]:
                if transferable(raw):
                    pending.append((group, key, n, u))
                continue
            left, _, right = raw.partition(term)
            h = u["history"][-1]
            answer = h["value"]
            replacement = answer[len(left) : len(answer) - len(right)]
            if (
                not label(replacement, 48)
                or replacement == term
                or answer != left + replacement + right
            ):
                replacement = None
            refs = groups.setdefault(group, {}).setdefault(replacement, [])
            if (
                replacement is not None
                and h["teach"]
                and transferable(raw)
                and transferable(answer)
                and _distinct(raw, term, replacement)
            ):
                refs.append((key, n, h["revision"], _fold(left), _fold(right)))
    sources = source_groups(doc)
    for g, k, n, u in pending:
        options = groups.get(g, {})
        if None in options or len(options) != 1:
            continue
        ((replacement, refs),) = options.items()
        if not _distinct(u["raw"], term, replacement):
            continue
        keys = independent(
            doc, k, u["channel"], (ref[0] for ref in refs), groups=sources
        )
        active = [ref for ref in refs if ref[0] in keys]
        if len({r[0] for r in active}) < 2 or len({r[3:] for r in active}) < 2:
            continue
        text = u["raw"].replace(term, replacement)
        if label(text):
            yield hit(
                k,
                n,
                u,
                text,
                "suggestion",
                support=[r[:3] for r in active],
                receipt=stamp,
                term=term,
                replacement=replacement,
            )


def confirm(lib, term, key, n, text, *, expected):
    """Only commit the exact displayed substitution on the same snapshot.

    Approval is an independent correction, never an additional teaching vote.
    """
    require(label(term, 48) and len(term) >= 2 and number(n) and label(text))
    with lib.transaction() as (db, doc):
        require(receipt(doc) == expected, "outdated support")
        require(
            any(
                r["item"] == key and r["unit"] == n and r["text"] == text
                for r in _proposals(doc, term)
            ),
            "no matching suggestion",
        )
        u = doc["items"][key]["units"][n]
        require(not u["history"])
        u["history"].append(dict(revision=1, value=text, teach=False))
        return lib.commit(db, doc)
