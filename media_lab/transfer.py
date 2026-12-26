"""Owner-requested, scoped generalization to unseen sentences with traceable counterexamples."""

from .library import hit, transferable
from .portable import label, require


def propose_term(lib, term):
    """Hold prefix and suffix fixed, learn one literal substitution across different contexts.

    No regex, automatic edit or inference of identity. Unexplained changes veto
    the candidate. Keep separate from exact correction reuse.
    """
    require(label(term, 48) and len(term) >= 2)
    with lib.transaction() as (_, doc):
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
        results = []
        for g, k, n, u in pending:
            options = groups.get(g, {})
            if None in options or len(options) != 1:
                continue
            ((replacement, refs),) = options.items()
            active = [ref for ref in refs if ref[0] != k]
            if len({r[0] for r in active}) < 2 or len({r[3:] for r in active}) < 2:
                continue
            text = u["raw"].replace(term, replacement)
            if label(text):
                results.append(
                    hit(
                        k,
                        n,
                        u,
                        text,
                        "suggestion",
                        support=[r[:3] for r in active],
                        term=term,
                        replacement=replacement,
                    )
                )
                if len(results) == 20:
                    break
        return results
