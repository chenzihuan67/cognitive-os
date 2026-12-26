"""Owner-requested, scoped generalization to unseen sentences with traceable counterexamples."""

from itertools import islice

from .library import hit, transferable, independent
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


def iter_proposals(doc, term):
    """All candidates on a validated snapshot, including those beyond the UI cap."""
    require(label(term, 48) and len(term) >= 2)
    stamp = receipt(doc)
    groups = {}
    pending = []
    for key, item in doc["items"].items():
        for n, u in enumerate(item["units"]):
            raw = u["raw"]
            if raw.count(term) != 1:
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
            if h["teach"] and transferable(raw) and transferable(answer):
                refs.append((key, n, h["revision"], left, right))
    for g, k, n, u in pending:
        options = groups.get(g, {})
        if None in options or len(options) != 1:
            continue
        ((replacement, refs),) = options.items()
        keys = independent(doc, k, u["channel"], (ref[0] for ref in refs))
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
