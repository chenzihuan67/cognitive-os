"""Local owner comparison of current exact and term suggestions, with no automatic teaching."""

from collections import Counter
from copy import deepcopy

from media_lab.library import append_review, proposals
from media_lab.portable import (
    digest,
    encoded,
    label,
    number,
    receipt,
    require,
    validate,
)
from media_lab.transfer import iter_proposals

MAX_OFFSET = 4096
MAX_LINKS = 65536


def unit_position(key, index, unit):
    """Position only. The standalone review kit does not ship owner controls."""
    return dict(item=key, unit=index, revision=len(unit["history"]),
                channel=unit["channel"], span=unit["span"])


def _options(scope, terms, offset, limit):
    require(label(scope, 64) and type(terms) in (list, tuple) and len(terms) <= 8)
    require(
        all(label(s, 48) and len(s) >= 2 for s in terms)
        and len(set(terms)) == len(terms)
    )
    require(number(offset) and offset <= MAX_OFFSET and number(limit, 1) and limit <= 20)
    return scope, sorted(terms), offset, limit


def _rows(doc, scope, terms):
    grouped = {}
    links = 0

    def add(key, n, text, rule, refs):
        nonlocal links
        item = doc["items"][key]
        if item["scope"] != scope:
            return
        unit = item["units"][n]
        require(not unit["history"])
        links += len(refs)
        require(links <= MAX_LINKS, "too many lesson links for one view")
        slot = grouped.setdefault((key, n), {})
        slot.setdefault(text, []).append(dict(rule=rule, support=sorted(refs)))

    for k, n, text, support in proposals(doc):
        add(
            k, n, text, None, [(key, slot, rev) for key, (slot, rev) in support.items()]
        )
    for term in terms:
        for hit in iter_proposals(doc, term):
            add(hit["item"], hit["unit"], hit["text"], term, hit["support"])
    rows = []
    for (k, n), choices in grouped.items():
        unit = doc["items"][k]["units"][n]
        alternatives = [
            dict(text=txt, evidence=reasons) for txt, reasons in sorted(choices.items())
        ]
        status = (
            "conflict"
            if len(choices) > 1
            else "consistent"
            if len(alternatives[0]["evidence"]) > 1
            else "single"
        )
        rows.append(
            dict(
                item=k,
                unit=n,
                channel=unit["channel"],
                span=unit["span"],
                original=unit["raw"],
                alternatives=alternatives,
                status=status,
            )
        )
    return sorted(rows, key=lambda r: (r["status"] != "conflict", r["item"], r["unit"]))


def _summary(rows):
    counts = Counter(row["status"] for row in rows)
    return dict(
        total=len(rows),
        conflict=counts["conflict"],
        consistent=counts["consistent"],
        single=counts["single"],
    )


def _page(view, doc, options):
    scope, terms, offset, limit = options
    rows = _rows(doc, scope, terms)
    shown = rows[offset : offset + limit]
    data = dict(
        receipt=receipt(doc),
        scope=scope,
        terms=terms,
        offset=offset,
        limit=limit,
        counts=_summary(rows),
        more=offset + len(shown) < len(rows),
        rows=shown,
    )
    # Recovery and handover may preserve the entire catalog and its receipt.
    # The temporary in-memory desk has its own identity but no persistent gate.
    binding = (["project", view.authority] if hasattr(view, "authority")
               else ["session", view.identity])
    return dict(data, page=digest(encoded(["owner-review/2", binding, data]))), rows


def pending(view, scope, terms=(), *, offset=0, limit=20):
    options = _options(scope, terms, offset, limit)
    with view.transaction() as (_, doc):
        return _page(view, doc, options)[0]


def _checked_page(view, doc, options, page):
    current, rows = _page(view, doc, options)
    require(current["page"] == page, "stale review page")
    return current, rows


def _position(key, index, unit):
    position = unit_position(key, index, unit)
    if unit["channel"] == "subtitle":
        # Asset zero is the standalone caption file. Sidecar times are also
        # subtitle times, not proof that a matching frame or sound was found.
        position["subtitle_source"] = "sidecar" if unit["asset"] else "standalone"
    return position


def evidence(view, scope, terms, page, index, *, offset=0, limit=20,
             source_offset=0, source_limit=8):
    """Read catalog positions for one visible suggestion, never caller-supplied refs."""
    options = _options(scope, terms, offset, limit)
    require(label(page, 64) and len(page) == 64 and number(index) and index < limit)
    require(number(source_offset) and source_offset < MAX_LINKS)
    require(number(source_limit, 1) and source_limit <= 20)
    with view.transaction() as (_, doc):
        current, _ = _checked_page(view, doc, options, page)
        require(index < len(current["rows"]), "row not displayed")
        row = current["rows"][index]
        key, n = row["item"], row["unit"]
        target = _position(key, n, doc["items"][key]["units"][n])
        # Each reason has its own independent sources. One source may have
        # several matching units, or support both an exact and a term match.
        shown, total = [], 0
        for choice, answer in enumerate(row["alternatives"], 1):
            for reason, match in enumerate(answer["evidence"], 1):
                refs = match["support"]
                start = max(0, source_offset - total)
                total += len(refs)
                if start >= len(refs) or len(shown) == source_limit:
                    continue
                count = len({ref[0] for ref in refs})
                for source, slot, rev in refs[start : start + source_limit - len(shown)]:
                    item = doc["items"][source]
                    unit = item["units"][slot]
                    history = unit["history"]
                    require(item["scope"] == scope and unit["channel"] == target["channel"])
                    require(history and len(history) == rev and history[-1]["teach"] is True)
                    shown.append(dict(
                        choice=choice, reason=reason,
                        kind="exact" if match["rule"] is None else "term",
                        sources=count, units=len(refs), source=_position(source, slot, unit),
                    ))
        require(shown, "no evidence at this offset")
        return dict(target=target, status=row["status"], rows=shown,
                    total=total, offset=source_offset, more=source_offset + len(shown) < total)


def decide(view, scope, terms, page, picks, *, offset=0, limit=20, apply=False):
    """Choose a nonempty explicit subset. Every choice is from the original page."""
    options = _options(scope, terms, offset, limit)
    require(type(apply) is bool and label(page, 64) and len(page) == 64)
    require(
        type(picks) in (tuple, list)
        and 1 <= len(picks) <= limit
        and all(number(x) and x < limit for x in picks)
        and len(set(picks)) == len(picks)
    )
    with view.transaction() as (db, doc):
        current, all_before = _checked_page(view, doc, options, page)
        selected = set()
        candidate = deepcopy(doc)
        for index in sorted(picks):
            require(index < len(current["rows"]), "row not displayed")
            row = current["rows"][index]
            require(
                len(row["alternatives"]) == 1,
                "conflicting proposals need direct review",
            )
            key, n = row["item"], row["unit"]
            selected.add((key, n))
            append_review(
                candidate, key, n, 0, row["alternatives"][0]["text"], teach=False
            )
        validate(candidate)

        # A non-teaching correction can still veto a hypothesis elsewhere.
        # Don't apply proposals in sequence or allow one to endorse the next.
        def answers(items):
            return {
                (r["item"], r["unit"]): tuple(o["text"] for o in r["alternatives"])
                for r in items
                if (r["item"], r["unit"]) not in selected
            }

        old = answers(all_before)
        after = _rows(candidate, scope, options[1])
        fresh = answers(after)
        require(all((r["item"], r["unit"]) not in selected for r in after))
        effects = dict(
            withdrawn=len(old.keys() - fresh.keys()),
            appeared=len(fresh.keys() - old.keys()),
            changed=sum(old[k] != fresh[k] for k in old.keys() & fresh.keys()),
        )
        new = view.commit(db, candidate) if apply else current["receipt"]
        return dict(
            head=new,
            previous=current["receipt"],
            committed=apply,
            selected=len(selected),
            before=current["counts"],
            after=_summary(after),
            other_proposals=effects,
            teaching_grants=0,
            model_calls=0,
        )
