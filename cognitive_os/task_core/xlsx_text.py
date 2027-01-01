"""Bounded XLSX body text for individually approved lab originals. No OS sandbox."""
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

PINS = {"openpyxl": "3.1.5", "defusedxml": "0.7.1", "et_xmlfile": "2.0.0"}
W = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def available():
    try:
        return all(version(name) == expected for name, expected in PINS.items())
    except PackageNotFoundError:
        return False


def pin():
    from .. import file_parsers, worker_limits
    parts = [sha256(Path(m).read_bytes()).hexdigest()
             for m in (__file__, file_parsers.__file__, worker_limits.__file__)]
    return sha256(("xlsx-body-v1:" + ":".join(parts)).encode()).hexdigest()


def _evidence(data, units):
    normalized = json.dumps(units, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return {"source": sha256(data).hexdigest(), "units": sha256(normalized).hexdigest()}


def verify(data, units, evidence):
    if not units or type(units) is not list or evidence != _evidence(data, units):
        raise ValueError("XLSX body readers disagree")


def _body_units(data):
    from defusedxml import ElementTree
    import re

    def xml(path):
        return ElementTree.fromstring(archive.read(path), forbid_dtd=True, forbid_entities=True,
                                      forbid_external=True)

    def value(cell):
        kind = cell.get("t", "n")
        formula = cell.find(W+"f")
        if formula is not None:
            if formula.attrib or not formula.text:
                raise ValueError("unsupported formula")
            return "=" + formula.text
        if kind == "inlineStr":
            inline = cell.find(W+"is")
            if inline is None:
                return None
            if len(inline) != 1 or inline[0].tag != W+"t":
                raise ValueError("unsupported inline string")
            return inline[0].text or ""
        raw = cell.findtext(W+"v")
        if kind == "n" and (raw is None or re.fullmatch(r"-?[0-9]{1,15}", raw)):
            return raw
        raise ValueError("unsupported cell type")

    units = []
    with ZipFile(io.BytesIO(data)) as archive:
        book = xml("xl/workbook.xml")
        rels = xml("xl/_rels/workbook.xml.rels")
        targets = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}
        if len(targets) != len(rels):
            raise ValueError("duplicate sheet relationship")
        for sheet in book.find(W+"sheets"):
            if sheet.get("state", "visible") != "visible":
                continue
            ref = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            target = targets[sheet.attrib[ref]].removeprefix("/xl/")
            if not re.fullmatch(r"worksheets/sheet[0-9]+[.]xml", target):
                raise ValueError("unsupported worksheet path")
            root = xml("xl/"+target)
            if root.find(W+"mergeCells") is not None:
                raise ValueError("merged cells unsupported")
            previous = 0
            for row in root.find(W+"sheetData"):
                i = int(row.attrib["r"])
                if row.tag != W+"row" or i <= previous or row.get("hidden", "0") != "0":
                    raise ValueError("hidden or unordered row")
                previous = i
                values = []
                for cell in row:
                    address = re.fullmatch(r"([A-Z]+)([0-9]+)", cell.attrib["r"])
                    if cell.tag != W+"c" or not address or int(address[2]) != i:
                        raise ValueError("invalid cell reference")
                    col = 0
                    for letter in address[1]:
                        col = col*26 + ord(letter)-64
                    if col <= len(values):
                        raise ValueError("unordered cell")
                    values.extend([None]*(col-len(values)-1))
                    values.append(value(cell))
                while values and values[-1] is None:
                    values.pop()
                if values:
                    units.append(dict(location=dict(sheet=sheet.attrib["name"], row=i),
                                      text=json.dumps([v or "" for v in values], ensure_ascii=False)))
    return units


def observe(data):
    from ..file_parsers import ParserRejected
    from ..worker_transport import run_worker
    with TemporaryDirectory(prefix="xlsx-review-") as folder:
        env = {"HOME": folder, "TMPDIR": folder, "TMP": folder, "TEMP": folder}
        if os.name == "nt":
            env.update({k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ})
        else:
            env.update(LANG="C.UTF-8", PATH="/usr/bin:/bin")
        result = run_worker([sys.executable, "-I", str(Path(__file__).resolve()), "--check"],
                            input=data, cwd=folder, env=env, timeout=15, stdout_limit=1024)
        if result.returncode == 1 and not result.stdout:
            raise ParserRejected("unsupported XLSX body")
        if result.returncode != 0:
            raise ValueError("XLSX cross-check interrupted")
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
            raise ValueError("unqualified XLSX")
        run_path(str(base/"file_parsers.py"))["office_preflight"](raw, "xlsx")
        print(json.dumps(_evidence(raw, _body_units(raw))))
    except Exception:
        raise SystemExit(1) from None
