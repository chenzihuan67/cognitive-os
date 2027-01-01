"""Bounded extraction from selected trusted lab document bytes.

Optional upstream parsers run in a short-lived isolated-Python process. This is not
an OS sandbox and must not be used for attacker-controlled documents.
"""
import base64
import csv
import io
import json
from importlib.metadata import version
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tempfile
import zipfile

MAX_BYTES = 1_048_576
MAX_UNITS = 512
MAX_TEXT = 262_144
MAX_UNIT = 16_384
MAX_ROWS = 256
MAX_COLUMNS = 32
MAX_RESPONSE = 2_000_000
PINS = {"pdf": ("pypdf", "6.21.4"), "docx": ("python-docx", "1.2.0"),
        "xlsx": ("openpyxl", "3.1.5")}
FORMATS = ("txt", "md", "csv", "pdf", "docx", "xlsx")
COVERAGE = {
    "txt": "UTF-8 text lines",
    "md": "UTF-8 Markdown source lines; no active rendering",
    "csv": "UTF-8 CSV logical records; cells serialized as JSON strings",
    "pdf": "extractable page text only; no OCR, attachments or layout guarantee",
    "docx": "top-level body paragraphs and table rows; no header/footer or drawing text",
    "xlsx": "visible worksheet populated rows; formulas stored as text, not evaluated",
}


class ParserRejected(ValueError):
    """A bounded synchronous worker exited with code 1 and no output."""


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify_version(name, wanted):
    check(version(name) == wanted, "unqualified parser version")


def office_preflight(body, kind):
    """Reject unsafe or out-of-budget ZIP/XML structure before optional library loading."""
    from defusedxml import ElementTree as safe_xml
    verify_version("defusedxml", "0.7.1")
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        infos = archive.infolist()
        check(0 < len(infos) <= 128 and sum(i.file_size for i in infos) <= 8*MAX_BYTES,
              "office archive budget")
        names = set()
        for item in infos:
            name = item.filename
            path = PurePosixPath(name)
            check(name not in names and not path.is_absolute() and "\\" not in name and
                  ".." not in path.parts and not item.flag_bits & 1 and
                  stat.S_IFMT(item.external_attr >> 16) != stat.S_IFLNK and
                  item.file_size <= 2*MAX_BYTES, "unsupported office member")
            names.add(name)
            low = name.lower()
            check(not any(term in low for term in ("vbaproject", "/embeddings/", "/activex/", "/externallinks/")),
                  "embedded or external office content rejected")
            if low.endswith((".xml", ".rels")):
                data = archive.read(item)
                tree = safe_xml.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
                if low.endswith(".rels"):
                    check(all(node.attrib.get("TargetMode", "").lower() != "external" for node in tree.iter()),
                          "external relationship rejected")
                if kind == "xlsx" and tree.tag.rsplit("}",1)[-1]=="worksheet":
                    for node in tree.iter():
                        tag = node.tag.rsplit("}", 1)[-1]
                        if tag == "row":
                            r = node.attrib.get("r", "")
                            check(r.isascii() and r.isdigit() and len(r)<=3 and 1<=int(r)<=MAX_ROWS,
                                  "worksheet row budget")
                        if tag == "c":
                            address = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,2})",node.attrib.get("r",""))
                            check(address is not None, "invalid worksheet coordinate")
                            column = 0
                            for char in address[1]:
                                column = column*26 + ord(char)-64
                            check(column<=MAX_COLUMNS and int(address[2])<=MAX_ROWS, "worksheet cell budget")


def extract(kind, body):
    check(kind in FORMATS and type(body) is bytes and 0 < len(body)<=MAX_BYTES, "file size or type")
    units = []
    total = 0

    def add(location, text):
        nonlocal total
        check(type(text) is str and "\x00" not in text and len(text)<=MAX_UNIT, "extracted unit budget")
        if not text.strip():
            return
        total += len(text)
        check(len(units)<MAX_UNITS and total<=MAX_TEXT, "extraction budget")
        units.append({"location": location, "text": text})

    def cells(values):
        check(len(values)<=MAX_COLUMNS, "column budget")
        return json.dumps([str(v) if v is not None else "" for v in values], ensure_ascii=False)

    if kind in ("txt","md"):
        for i, line in enumerate(body.decode("utf-8-sig").splitlines(), 1):
            add({"line": i}, line)
    elif kind == "csv":
        reader = csv.reader(io.StringIO(body.decode("utf-8-sig"), newline=""), strict=True)
        for i, row in enumerate(reader, 1):
            check(i<=MAX_ROWS, "CSV row budget")
            add({"record": i}, cells(row))
    elif kind == "pdf":
        verify_version(*PINS[kind])
        from pypdf import PdfReader, apply_configuration
        # Upstream exposes bounded parsing configuration. Disable the optional
        # external jbig2dec binary as well; only text extraction is requested.
        with apply_configuration(maximum_declared_stream_length=4*MAX_BYTES,
                                 array_based_stream_maximum_output_length=4*MAX_BYTES,
                                 zlib_maximum_output_length=4*MAX_BYTES,
                                 zlib_maximum_recovery_input_length=MAX_BYTES,
                                 lzw_maximum_output_length=4*MAX_BYTES,
                                 run_length_maximum_output_length=4*MAX_BYTES,
                                 jbig2_maximum_output_length=4*MAX_BYTES,
                                 brotli_maximum_output_length=4*MAX_BYTES,
                                 stream_decoding_work_maximum_length=8*MAX_BYTES,
                                 page_tree_maximum_entries=128,page_tree_maximum_depth=32,
                                 page_tree_maximum_page_entries=4096,jbig2dec_binary=None,
                                 disable_legacy_handling=True):
            reader = PdfReader(io.BytesIO(body), strict=True,xref_stream_maximum_entries=16384)
            check(not reader.is_encrypted and 0<len(reader.pages)<=16, "encrypted or over-budget PDF")
            for i, page in enumerate(reader.pages, 1):
                add({"page": i}, page.extract_text() or "")
    elif kind == "docx":
        office_preflight(body, kind)
        verify_version(*PINS[kind])
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        document = Document(io.BytesIO(body))
        for i, item in enumerate(document.iter_inner_content(), 1):
            if isinstance(item, Paragraph):
                add({"block": i, "kind": "paragraph"}, item.text)
            elif isinstance(item, Table):
                for j, row in enumerate(item.rows, 1):
                    add({"block": i, "kind": "table_row", "row": j}, cells([cell.text for cell in row.cells]))
    else:
        office_preflight(body, kind)
        verify_version(*PINS[kind])
        from openpyxl import load_workbook
        workbook = load_workbook(io.BytesIO(body), read_only=True, data_only=False, keep_links=False, keep_vba=False)
        try:
            check(len(workbook.worksheets)<=8, "worksheet count budget")
            for sheet in workbook.worksheets:
                if sheet.sheet_state != "visible":
                    continue
                # Do not trust a stale worksheet dimension to silently omit populated rows.
                sheet.reset_dimensions()
                for i, row in enumerate(sheet.iter_rows(min_row=1, max_row=MAX_ROWS,
                                                       min_col=1, max_col=MAX_COLUMNS, values_only=True), 1):
                    if any(value is not None for value in row):
                        end = max(j for j, value in enumerate(row, 1) if value is not None)
                        add({"sheet": sheet.title, "row": i}, cells(row[:end]))
        finally:
            workbook.close()
    return units


def worker_extract(kind, body, *, timeout=15):
    """No original filenames, root paths, private environment, or subprocess retries."""
    from .worker_transport import run_worker, WorkerTimeout, WorkerTransportError
    check(kind in FORMATS and type(body) is bytes and 0 < len(body)<=MAX_BYTES, "file size or type")
    with tempfile.TemporaryDirectory(prefix="file-parser-") as directory:
        env = {"HOME":directory,"TMPDIR":directory,"TMP":directory,"TEMP":directory}
        if os.name == "nt":
            for name in ("SystemRoot","WINDIR"):
                if name in os.environ:
                    env[name]=os.environ[name]
        else:
            env["LANG"]="C.UTF-8"
            env["PATH"]="/usr/bin:/bin"
        payload = json.dumps({"kind":kind,"body":base64.b64encode(body).decode("ascii")}).encode("ascii")
        try:
            result = run_worker([sys.executable,"-I",str(Path(__file__).resolve()),"--worker"],
                                input=payload,cwd=directory,env=env,timeout=timeout,stdout_limit=MAX_RESPONSE)
        except WorkerTimeout:
            raise ValueError("parser timed out") from None
        except WorkerTransportError:
            raise ValueError("parser transport rejected document") from None
        if result.returncode == 1 and not result.stdout:
            raise ParserRejected("parser rejected document or exceeded budget")
        check(result.returncode==0 and len(result.stdout)<=MAX_RESPONSE, "parser rejected document or exceeded budget")
        units=json.loads(result.stdout)
        check(type(units) is list and len(units)<=MAX_UNITS and
              all(type(u) is dict and set(u)=={"location","text"} and type(u["location"]) is dict
                  and type(u["text"]) is str and len(u["text"])<=MAX_UNIT for u in units)
              and sum(len(u["text"]) for u in units)<=MAX_TEXT,"invalid parser result")
        return units


def main():
    if sys.argv[1:] not in (["--worker"], ["--appcontainer-worker"]):
        raise SystemExit(2)
    try:
        # -I removes the source directory from sys.path. Load only our exact
        # sibling code, not cwd, private configuration or an inherited PYTHONPATH.
        from runpy import run_path
        run_path(str(Path(__file__).resolve().with_name("worker_limits.py")))["apply_worker_limits"]()
        if sys.argv[1:] == ["--appcontainer-worker"]:
            worker=Path(__file__).resolve()
            verify=run_path(str(worker.with_name("ocr_worker.py")))["_appcontainer_readonly"]
            verify([worker.parent,worker,worker.with_name("worker_limits.py"),worker.with_name("ocr_worker.py")])
        payload=json.loads(sys.stdin.buffer.read(2*MAX_BYTES))
        units=extract(payload["kind"],base64.b64decode(payload["body"],validate=True))
        sys.stdout.buffer.write(json.dumps(units,ensure_ascii=False).encode("utf-8"))
    except Exception:
        # No document text, raw exception, path or credentials in parser logs.
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
