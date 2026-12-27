"""Version-bound, reversible associations between draft lines and source locations.

A public owner-selected relation makes no assertion about truth or authorship.
No body text, asset paths, or external resolution in the interchange format.
"""

from uuid import UUID

from media_lab.portable import digest, encoded, receipt, require, value
from . import citations

FORMAT = "cos-public-note/1"


def _roles(entries):
    require(2 <= len(entries) <= 9, "choose one to eight sources")
    draft, *sources = entries
    require(draft[1]["channel"] == "text", "expected a line of a text draft")
    require(all(ref[0] != draft[0][0] for ref, _, _ in sources), "self-reference")
    return draft, sources


def _wrap(doc, entries):
    _roles(entries)
    payload = dict(format=FORMAT, locations=citations._issue(doc, entries))
    return dict(payload, seal=digest(encoded(payload)))


def bind(view, scope, mark, packet):
    with view.transaction() as (db, doc):
        sources = citations._validate(view, db, doc, scope, packet)
        require(packet["version"] == receipt(doc), "stale reference list")
        draft = citations._entries(view, db, doc, scope, [mark])
        return _wrap(doc, draft + sources)


def _read(view, db, doc, scope, note, *, current=True, verified=None):
    require(
        type(note) is dict
        and set(note) == {"format", "locations", "seal"}
        and note["format"] == FORMAT
    )
    packet = note["locations"]
    entries = citations._validate(view, db, doc, scope, packet, verified=verified)
    require(
        note["seal"] == digest(encoded(dict(format=FORMAT, locations=packet))),
        "changed note",
    )
    if current:
        require(packet["version"] == receipt(doc), "stale note")
    return entries


def refresh(view, scope, note):
    """Explicit owner action. Require all selected items active and unchanged."""
    with view.transaction() as (db, doc):
        return _wrap(doc, _read(view, db, doc, scope, note, current=False))


def _batch(view, db, doc, scope, notes):
    require(type(notes) in (list, tuple) and 1 <= len(notes) <= 8)
    # Shared only for this owner transaction, never for a later resolution.
    verified = {}
    links = [_roles(_read(view, db, doc, scope, n, verified=verified)) for n in notes]
    require(len({d[0][0] for d, _ in links}) == 1, "one draft at a time")
    require(len({d[0][1] for d, _ in links}) == len(links), "repeated draft line")
    return sorted(links, key=lambda pair: pair[0][0][1])


def page(view, scope, notes):
    """Emit offline W3C Web Annotations. Never accept a page back as authority."""
    with view.transaction() as (db, doc):
        links = _batch(view, db, doc, scope, notes)
        base = UUID(hex=doc["library"]).urn
        items = []
        stamp = receipt(doc)
        for draft, sources in links:
            anchor = digest(
                encoded([FORMAT, stamp, draft[0], [r for r, _, _ in sources]])
            )
            items.append(
                dict(
                    type="Annotation",
                    id=base + "#association-" + anchor,
                    motivation="linking",
                    target=draft[2],
                    body=[t for _, _, t in sources],
                )
            )
        suffix = digest(encoded([a["id"] for a in items]))
        return {
            "@context": citations.CONTEXT,
            "id": base + "#page-" + suffix,
            "type": "AnnotationPage",
            "partOf": base + "#collection-" + suffix,
            "startIndex": 0,
            "items": items,
        }


def export(view, scope, notes, destination, *, include_text=False, neighbors=False):
    """Print a complete set of time-based video links. Reject partial projections."""
    from . import sheet

    def select(db, doc):
        links = _batch(view, db, doc, scope, notes)
        mapping = {}
        for (ref, u, _), sources in links:
            heading = dict(unit=ref[1], revision=ref[2])
            if include_text:
                heading["text"] = value(u)
            for mark, _, _ in sources:
                mapping.setdefault(tuple(mark[:3]), []).append(heading)
        keys, rows = sheet._select(doc, list(mapping), include_text)
        for row in rows:
            key = keys[row["part"]]
            row["draft"] = mapping[(key, row["unit"], row["revision"])]
        return keys, rows

    return sheet._export(view, destination, select, include_text, neighbors)
