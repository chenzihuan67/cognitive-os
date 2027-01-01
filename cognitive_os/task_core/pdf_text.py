"""Explicitly trusted local lab PDFs. Neither Python worker is an OS sandbox."""
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path

from . import digest, integer
from .. import file_layout, file_parsers, layout_worker


def available():
    try:
        return all(version(name) == wanted for name, wanted in
                   [file_parsers.PINS["pdf"], *layout_worker.PINS.items()])
    except PackageNotFoundError:
        return False


def pin():
    parts = [digest(Path(m.__file__).read_bytes()) for m in (file_parsers, file_layout, layout_worker)]
    return digest(("pdf-text-v1:" + ":".join(parts) + ":" + digest(Path(__file__).read_bytes())).encode())


def _words(words):
    return digest(json.dumps(words, separators=(",", ":")).encode())


def observe(data, current):
    """Only call inside the authorized parser attempt. Keep no second full text."""
    checks = []
    total = 1
    while len(checks) < total:
        if not current():
            raise PermissionError("PDF task stopped")
        number = len(checks)+1
        layout = file_layout.worker_extract(data, number)
        if number == 1:
            total = layout["page_count"]
            integer(total, 1, layout_worker.MAX_PAGES)
        if layout["page_count"] != total or layout["page"] != number:
            raise ValueError("page identity changed")
        checks.append(_words([w["text"] for w in layout["words"]]))
    return dict(source=digest(data), pages=checks)


def verify(data, units, evidence):
    """Replay the ordered-token comparison without executing workers on read."""
    if (type(units) is not list or not 1 <= len(units) <= layout_worker.MAX_PAGES
            or type(evidence) is not dict or set(evidence) != {"source", "pages"}
            or evidence["source"] != digest(data) or type(evidence["pages"]) is not list
            or len(units) != len(evidence["pages"])):
        raise ValueError("PDF page count or source differs")
    for number, unit in enumerate(units, 1):
        if (type(unit) is not dict or set(unit) != {"location", "text"}
                or unit["location"] != {"page": number} or type(unit["location"]["page"]) is not int
                or type(unit["text"]) is not str or not unit["text"].strip()
                or _words(unit["text"].split()) != evidence["pages"][number-1]):
            raise ValueError("PDF readers disagree")
