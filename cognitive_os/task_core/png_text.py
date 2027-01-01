"""Opt-in PNG transcription candidates, compared against independently supplied text."""
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import struct
import sys

from . import check_hash, digest
from .. import file_ocr, ocr_worker, worker_transport


def available():
    try:
        return (sys.platform == "linux" and version("tesserocr") == "2.13.0"
                and version("pillow") == "13.0.0")
    except PackageNotFoundError:
        return False


def pin():
    parts = [digest(Path(m.__file__).read_bytes()) for m in (file_ocr, ocr_worker, worker_transport)]
    return digest(("png-lines-v1:" + ":".join(parts) + ":" + digest(Path(__file__).read_bytes())).encode())


def dimensions(raw):
    if (type(raw) is not bytes or not 24 <= len(raw) <= 262144
            or raw[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"):
        raise ValueError("expected bounded PNG")
    width, height = struct.unpack(">II", raw[16:24])
    if not 0 < width * height <= ocr_worker.MAX_PIXELS:
        raise ValueError("invalid PNG dimensions")
    return width, height


def reference(language, transcript):
    check_hash(transcript)
    if language not in ocr_worker.DATA:
        raise ValueError("unqualified OCR language")
    return dict(language=language, transcript=transcript, traineddata=ocr_worker.DATA[language][1])


def _units(result, language):
    file_ocr.validate_response(result, "png", None)
    if not result["engine"].strip():
        raise ValueError("missing OCR engine")
    return [dict(text=line["text"], location=dict(kind="ocr_candidate", language=language,
                 line=i, bbox=line["bbox"])) for i, line in enumerate(result["lines"], 1)]


def observe(raw, expected, directory):
    dimensions(raw)
    if expected != reference(expected["language"], expected["transcript"]) or not available():
        raise PermissionError("qualified OCR reference and lab required")
    result = file_ocr.worker_extract("png", raw, expected["language"], directory)
    units = _units(result, expected["language"])
    return units, dict(source=digest(raw), reference=expected, result=result)


def verify(raw, units, evidence, expected):
    """Replay receipts without native parsing. A transcript match cannot prove a claim."""
    if (type(evidence) is not dict or set(evidence) != {"source", "reference", "result"}
            or evidence["source"] != digest(raw) or expected != evidence["reference"]
            or expected != reference(expected["language"], expected["transcript"])):
        raise ValueError("different OCR source or reference")
    result = evidence["result"]
    observed = _units(result, expected["language"])
    if not observed or units != observed or dimensions(raw) != (result["width"], result["height"]):
        raise ValueError("invalid OCR units")
    for unit in units:
        location = unit["location"]
        if (type(location["line"]) is not int or any(type(x) is not int for x in location["bbox"])
                or unit["text"].splitlines() != [unit["text"]] or not unit["text"].strip()):
            raise ValueError("invalid OCR line")
    if digest("\n".join(unit["text"] for unit in units).encode()) != expected["transcript"]:
        raise ValueError("independent transcription differs")


@dataclass(frozen=True)
class Offer:
    source: str
    language: str
    transcript: str
    directory: Path

    def expected(self):
        return reference(self.language, self.transcript)

    def __post_init__(self):
        check_hash(self.source)
        self.expected()
        if not available() or not self.directory.is_absolute():
            raise PermissionError("qualified Linux OCR lab required")
        ocr_worker.checked_data(self.directory)


def matches(offer, raw, expected):
    if (type(offer) is not Offer or not available() or digest(raw) != offer.source
            or expected != offer.expected()):
        return False
    try:
        ocr_worker.checked_data(offer.directory)
    except (ValueError, OSError):
        return False
    return True
