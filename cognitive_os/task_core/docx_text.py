"""Bounded DOCX body text for individually approved lab originals. No OS sandbox."""
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

PINS = {"python-docx": "1.2.0", "defusedxml": "0.7.1", "lxml": "6.2.1"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def available():
    try:
        return all(version(name) == expected for name, expected in PINS.items())
    except PackageNotFoundError:
        return False


def pin():
    from .. import file_parsers, worker_limits
    parts = [sha256(Path(m).read_bytes()).hexdigest()
             for m in (__file__, file_parsers.__file__, worker_limits.__file__)]
    return sha256(("docx-body-v1:" + ":".join(parts)).encode()).hexdigest()


def _evidence(data, units):
    normalized = json.dumps(units, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return {"source": sha256(data).hexdigest(), "units": sha256(normalized).hexdigest()}


def verify(data, units, evidence):
    if not units or type(units) is not list or evidence != _evidence(data, units):
        raise ValueError("DOCX body readers disagree")


def _body_units(data):
    from defusedxml import ElementTree
    with ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"), forbid_dtd=True,
                                      forbid_entities=True, forbid_external=True)
    body = root.find(W+"body")
    if root.tag != W+"document" or body is None:
        raise ValueError("missing document body")

    def children(node, allowed):
        for child in node:
            if child.tag not in allowed:
                raise ValueError("unsupported body element")
            yield child

    def paragraph(node):
        chunks = []
        for run in children(node, {W+"pPr", W+"r"}):
            if run.tag == W+"r":
                for part in children(run, {W+"rPr", W+"t", W+"tab", W+"br", W+"cr"}):
                    if part.tag == W+"t":
                        chunks.append(part.text or "")
                    elif part.tag == W+"tab":
                        chunks.append("\t")
                    elif part.tag in (W+"br", W+"cr"):
                        chunks.append("\n")
        return "".join(chunks)

    units = []
    block = 0
    for node in children(body, {W+"p", W+"tbl", W+"sectPr"}):
        if node.tag == W+"sectPr":
            continue
        block += 1
        if node.tag == W+"p":
            text = paragraph(node)
            if text.strip():
                units.append(dict(location=dict(block=block, kind="paragraph"), text=text))
            continue
        row = 0
        for tr in children(node, {W+"tblPr", W+"tblGrid", W+"tr"}):
            if tr.tag != W+"tr":
                continue
            row += 1
            values = []
            for cell in children(tr, {W+"trPr", W+"tc"}):
                if cell.tag == W+"tc":
                    if any(cell.find(".//"+W+tag) is not None for tag in ("gridSpan", "vMerge", "hMerge")):
                        raise ValueError("merged cells unsupported")
                    values.append("\n".join(paragraph(p) for p in children(cell, {W+"tcPr", W+"p"})
                                            if p.tag == W+"p"))
            units.append(dict(location=dict(block=block, kind="table_row", row=row),
                              text=json.dumps(values, ensure_ascii=False)))
    return units


def observe(data):
    from ..file_parsers import ParserRejected
    from ..worker_transport import run_worker
    with TemporaryDirectory(prefix="docx-review-") as folder:
        env = {"HOME": folder, "TMPDIR": folder, "TMP": folder, "TEMP": folder}
        if os.name == "nt":
            env.update({k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ})
        else:
            env.update(LANG="C.UTF-8", PATH="/usr/bin:/bin")
        result = run_worker([sys.executable, "-I", str(Path(__file__).resolve()), "--check"],
                            input=data, cwd=folder, env=env, timeout=15, stdout_limit=1024)
        if result.returncode == 1 and not result.stdout:
            raise ParserRejected("unsupported DOCX body")
        if result.returncode != 0:
            raise ValueError("DOCX cross-check interrupted")
        return json.loads(result.stdout)


if __name__ == "__main__":
    from runpy import run_path
    if sys.argv[1:] != ["--check"]:
        raise SystemExit(2)
    try:
        base = Path(__file__).resolve().parents[1]
        run_path(str(base/"worker_limits.py"))["apply_worker_limits"]()
        raw = sys.stdin.buffer.read(262145)
        if not available() or not 0 < len(raw) <= 262144:
            raise ValueError("unqualified DOCX")
        run_path(str(base/"file_parsers.py"))["office_preflight"](raw, "docx")
        print(json.dumps(_evidence(raw, _body_units(raw))))
    except Exception:
        raise SystemExit(1) from None
