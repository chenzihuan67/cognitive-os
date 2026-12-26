"""One owner-selected temporal Web Annotation. No resolver, remote context or file write."""

from uuid import UUID

from .portable import digest, encoded, number, receipt, require, value

SCALE = 10**6


def _npt(ticks):
    return f"{ticks // SCALE}.{ticks % SCALE:06d}"


def fragment(span):
    """Round a display selector outwards. Original exact ticks stay in the export."""
    start, end, n, d = span
    require(all(number(t) for t in span) and end > start and n and d)
    left = start * n * SCALE // d
    right = (end * n * SCALE + d - 1) // d
    return "t=" + _npt(left) + "," + _npt(right)


def marker(view, key, n, revision, *, include_text=False):
    """Read one current time locator. Never promote a proposed text into a body."""
    require(number(n) and number(revision) and type(include_text) is bool)
    with view.transaction() as (db, doc):
        item = doc["items"][key]
        require(item["assets"][0]["kind"] in ("mp4", "mov") and n < len(item["units"]))
        unit = item["units"][n]
        require(
            unit["span"] is not None and len(unit["history"]) == revision,
            "missing or stale marker",
        )
        for asset in item["assets"]:
            view.asset(db, asset)
        stamp = receipt(doc)
        source = UUID(hex=key).urn
        identity = digest(encoded([stamp, key, n, revision, include_text]))
        annotation = {
            "@context": "http://www.w3.org/ns/anno.jsonld",
            "type": "Annotation",
            "id": source + "#annotation-" + identity,
            "motivation": "describing" if include_text else "highlighting",
            "target": {
                "type": "SpecificResource",
                "source": source,
                "selector": {
                    "type": "FragmentSelector",
                    "conformsTo": "http://www.w3.org/TR/media-frags/",
                    "value": fragment(unit["span"]),
                },
            },
        }
        if include_text:
            require(
                unit["channel"] == "subtitle" or bool(unit["history"]),
                "explicit review needed to include text",
            )
            annotation["body"] = {
                "type": "TextualBody",
                "format": "text/plain",
                "value": value(unit),
            }
        return annotation
