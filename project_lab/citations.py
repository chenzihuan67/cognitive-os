"""Project-bound local reference lists and offline W3C Web Annotation pages.

The list is an integrity check, never a capability. The current owner must
choose a live project, scope and version on each use. No URL resolution.
"""

from uuid import UUID
import json
import re

from media_lab.marker import fragment
from media_lab.portable import (
    HEX,
    ID,
    digest,
    encoded,
    label,
    number,
    read,
    receipt,
    require,
    unique,
    value,
)


FORMAT = "cos-public-references/1"
CONTEXT = "http://www.w3.org/ns/anno.jsonld"
MEDIA = "http://www.w3.org/TR/media-frags/"


def from_file(path):
    # Shell redirection may prepend a UTF-8 signature.
    try:
        data = read(path, 32768).decode("utf-8-sig")
        obj = json.loads(data, object_pairs_hook=unique)
        require(type(obj) is dict, "invalid reference list")
        return obj
    except RecursionError:
        raise ValueError("invalid reference list") from None


def _text_positions(data):
    """Code points of the original UTF-8 text excluding a leading BOM. Keep CRLFs."""
    start = 0
    rows = []
    for line in data.decode("utf-8-sig").splitlines(keepends=True):
        unit = line.splitlines()[0]
        if unit.strip():
            rows.append((start, start + len(unit), unit))
        start += len(line)
    return rows


def _entries(view, db, doc, scope, marks, *, verified=None):
    require(label(scope, 64) and type(marks) in (list, tuple) and 1 <= len(marks) <= 32)
    seen = set()
    if verified is None:
        verified = {}
    result = []
    for selection in marks:
        require(type(selection) in (list, tuple) and len(selection) == 3)
        key, n, rev = selection
        require(
            type(key) is str
            and key in doc["items"]
            and number(n)
            and number(rev)
            and (key, n) not in seen,
            "invalid or missing reference",
        )
        seen.add((key, n))
        item = doc["items"][key]
        require(
            item["scope"] == scope and n < len(item["units"]),
            "invalid or missing reference",
        )
        u = item["units"][n]
        require(len(u["history"]) == rev, "reference revision changed")
        if key not in verified:
            lines = None
            for a in item["assets"]:
                blob = view.asset(db, a)
                if a["kind"] == "txt":
                    lines = _text_positions(blob)
            verified[key] = digest(encoded(item)), lines
        sha, lines = verified[key]
        source = UUID(hex=key).urn
        target = dict(type="SpecificResource", source=source)
        if u["channel"] == "text":
            require(lines is not None and n < len(lines))
            start, end, text = lines[n]
            require(text == u["raw"], "source text mismatch")
            target["selector"] = dict(type="TextPositionSelector", start=start, end=end)
        elif u["channel"] == "image":
            target = source
        else:
            parts = []
            if u["span"]:
                require(
                    item["assets"][0]["kind"] in ("mp4", "mov", "wav", "flac"),
                    "standalone timed text has no verified playback source",
                )
                parts.append(fragment(u["span"]))
            if u["channel"] == "ocr":
                x, y, r, b = u["ocr"][3]
                parts.append(f"xywh=pixel:{x},{y},{r - x},{b - y}")
            require(bool(parts))
            target["selector"] = dict(
                type="FragmentSelector", conformsTo=MEDIA, value="&".join(parts)
            )
        result.append(([key, n, rev, sha], u, target))
    return result


def _issue(doc, entries):
    payload = dict(
        format=FORMAT, version=receipt(doc), references=[row for row, _, _ in entries]
    )
    return dict(payload, seal=digest(encoded(payload)))


def issue(view, scope, marks):
    with view.transaction() as (db, doc):
        return _issue(doc, _entries(view, db, doc, scope, marks))


def _validate(view, db, doc, scope, packet, *, verified=None):
    require(
        type(packet) is dict
        and set(packet) == {"format", "version", "references", "seal"}
        and packet["format"] == FORMAT
    )
    version = packet["version"]
    require(
        label(version, 128)
        and re.fullmatch(ID + r"\.(0|[1-9][0-9]{0,18})\." + HEX, version)
    )
    library, epoch, _ = version.split(".")
    require(
        library == doc["library"] and int(epoch) <= doc["epoch"],
        "different project or future version",
    )
    refs = packet["references"]
    require(
        type(refs) is list
        and 1 <= len(refs) <= 32
        and all(
            type(r) is list
            and len(r) == 4
            and label(r[3], 64)
            and re.fullmatch(HEX, r[3])
            for r in refs
        )
    )
    require(label(packet["seal"], 64))
    entries = _entries(view, db, doc, scope, [r[:3] for r in refs], verified=verified)
    require([r for r, _, _ in entries] == refs, "source changed")
    payload = dict(format=FORMAT, version=version, references=refs)
    require(digest(encoded(payload)) == packet["seal"], "changed reference list")
    return entries


def refresh(view, scope, packet):
    """Explicitly reissue after unrelated changes, without disclosing any body."""
    with view.transaction() as (db, doc):
        return _issue(doc, _validate(view, db, doc, scope, packet))


def resolve(view, scope, packet, *, include_text=False):
    require(type(include_text) is bool)
    with view.transaction() as (db, doc):
        entries = _validate(view, db, doc, scope, packet)
        require(packet["version"] == receipt(doc), "stale reference list")
        base = UUID(hex=doc["library"]).urn
        key = digest(encoded(["cos-page/1", packet["seal"], include_text]))
        annotations = []
        for ref, u, target in entries:
            item = dict(
                type="Annotation",
                id=base + "#entry-" + digest(encoded([key, ref])),
                motivation="describing" if include_text else "highlighting",
                target=target,
            )
            if include_text:
                require(
                    u["history"] or u["channel"] in ("text", "subtitle"),
                    "image, speech or OCR body needs review",
                )
                item["body"] = dict(
                    type="TextualBody", format="text/plain", value=value(u)
                )
            annotations.append(item)
        return {
            "@context": CONTEXT,
            "id": base + "#page-" + key,
            "type": "AnnotationPage",
            "partOf": base + "#collection-" + key,
            "startIndex": 0,
            "items": annotations,
        }
