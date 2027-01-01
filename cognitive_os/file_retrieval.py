"""Read-only, explicitly selected Vault document retrieval candidate.

The owner pins occurrence IDs, not arbitrary paths or a broad directory grant.
A disposable in-memory index is rebuilt from checked archived bytes; no implicit
permissions, memory persistence, execution or model authority.
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from .file_parsers import COVERAGE, FORMATS, MAX_BYTES, MAX_TEXT, worker_extract
from .vault_candidate import Vault, key, plain
from .vault_history import verify as verify_history

MAX_FILES = 8
MAX_QUERY = 80
MAX_HITS = 5
EXCERPT_CONTEXT = 48


@dataclass(frozen=True)
class Selection:
    alias: str
    batch: str
    occurrence: str
    manifest: str
    sha256: str
    size: int
    kind: str


def require(ok, message):
    if not ok:
        raise ValueError(message)


@contextmanager
def snapshot(root):
    # A fresh transaction per request sees committed withdrawals. No migration or
    # activation: use the existing v2 vault manifest/projection/history validators.
    root = plain(Path(root).absolute())
    require(root.is_dir() and not (root/"manifest.json").exists() and
            not (root/"INCOMPLETE").exists(),"active disposable Vault required")
    db_path = plain(root/"vault.db")
    require(db_path.is_file() and db_path.stat().st_nlink==1, "invalid Vault database")
    with closing(sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        require(db.execute("PRAGMA user_version").fetchone()==(2,), "unsupported Vault schema")
        _, anchor = verify_history(db)
        yield Vault.readonly_view(root,db), anchor


def resolve(vault, scope, batch, occurrence, alias, *, max_bytes=MAX_BYTES, formats=FORMATS):
    manifest, checksum = vault.manifest(key(batch))
    require(manifest["scope"]==scope,"outside selected scope")
    matches = [e for e in manifest["entries"] if e["occurrence"]==occurrence]
    require(len(matches)==1 and matches[0]["kind"]=="file","not a selected file occurrence")
    entry = matches[0]
    sha, size = entry["sha"], entry["size"]
    require(type(sha) is str and re.fullmatch("[0-9a-f]{64}",sha) is not None and
            type(size) is int and 0<size<=max_bytes,"unsupported object size or hash")
    # Vault single-file batches use "." as the relative path. Use the stored
    # source name only to identify format, never as a read path.
    name=manifest["source"] if entry["path"]=="." else entry["path"]
    kind = Path(name).suffix.lower().lstrip(".")
    require(kind in formats,"unsupported file kind")
    return Selection(alias,batch,occurrence,checksum,sha,size,kind)


def checked_bytes(vault, scope, selection, *, max_bytes=MAX_BYTES):
    require(selection.size<=max_bytes,"object byte budget")
    path=plain(vault.root/"objects"/scope/selection.sha256)
    before=path.stat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and before.st_size==selection.size,
            "invalid object")
    # Same trusted-local-path assumptions as Vault. O_NOFOLLOW if the OS provides it;
    # parent directories are checked by plain(). This is not hostile-host race isolation.
    fd=os.open(path,os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0))
    with os.fdopen(fd,"rb") as stream:
        opened=os.fstat(stream.fileno())
        require(os.path.samestat(before,opened) and opened.st_nlink==1,"object replaced")
        data=stream.read(max_bytes+1)
        after=os.fstat(stream.fileno())
        require(after.st_size==opened.st_size and after.st_mtime_ns==opened.st_mtime_ns,"object changed")
    current=plain(path).stat()
    require(os.path.samestat(opened,current) and current.st_nlink==1 and
            len(data)==selection.size and hashlib.sha256(data).hexdigest()==selection.sha256,
            "object integrity failure")
    return data


def pin(root, scope, occurrences):
    """Trusted ownership-side selection. No model-callable root, path, or permission API."""
    scope=key(scope)
    require(type(occurrences) in (tuple,list) and 1<=len(occurrences)<=MAX_FILES,"selection budget")
    require(all(type(item) in (tuple,list) and len(item)==2 and
                type(item[0]) is str and type(item[1]) is str and len(item[1])<=100
                for item in occurrences),"invalid selection")
    require(len({tuple(item) for item in occurrences})==len(occurrences),"duplicate selection")
    with snapshot(root) as (vault,_):
        records=tuple(resolve(vault,scope,batch,occurrence,f"f{i+1}")
                      for i,(batch,occurrence) in enumerate(occurrences))
        for selection in records:
            checked_bytes(vault,scope,selection)
    return records


def query_text(value):
    require(type(value) is str and 0<len(value)<=MAX_QUERY and value.strip() and value.isprintable(),
            "invalid literal query")
    return value


def matches(units, query, backend="auto"):
    """Literal, case-sensitive semantics. Use FTS5 trigram then independently verify substring."""
    require(backend in ("auto","direct","fts5"),"invalid backend")
    if len(query)<3 or backend=="direct":
        return [i for i,u in enumerate(units) if query in u["text"]],"direct"
    with closing(sqlite3.connect(":memory:")) as db:
        try:
            db.execute("CREATE VIRTUAL TABLE parts USING fts5(text, tokenize='trigram case_sensitive 1')")
        except sqlite3.OperationalError:
            if backend=="fts5":
                raise
            return [i for i,u in enumerate(units) if query in u["text"]],"direct_unavailable"
        db.executemany("INSERT INTO parts(rowid,text) VALUES(?,?)",((i+1,u["text"]) for i,u in enumerate(units)))
        # No raw FTS query language from the caller. Quoted exact phrase and SQL bind.
        phrase='"'+query.replace('"','""')+'"'
        found=[rowid-1 for rowid, in db.execute("SELECT rowid FROM parts WHERE parts MATCH ? ORDER BY rowid",(phrase,))]
        return [i for i in found if query in units[i]["text"]],"fts5_trigram"


class FileRetrieval:
    def __init__(self, root, scope, occurrences, *, backend="auto", extractor=None):
        self.extractor=worker_extract if extractor is None else extractor
        self.root=Path(root).absolute()
        self.scope=key(scope)
        self.selection=pin(self.root,self.scope,occurrences)
        self.backend=backend
        self.cache={}
        self.closed=False

    def close(self):
        self.closed=True
        self.cache.clear()

    def _load(self):
        require(not self.closed,"selection closed")
        units=[]
        with snapshot(self.root) as (vault,anchor):
            for selected in self.selection:
                current=resolve(vault,self.scope,selected.batch,selected.occurrence,selected.alias)
                require(current==selected,"selection changed")
                data=checked_bytes(vault,self.scope,selected)
                cache_key=(selected.kind,selected.sha256)
                if cache_key not in self.cache:
                    self.cache[cache_key]=self.extractor(selected.kind,data)
                for unit in self.cache[cache_key]:
                    units.append({"file":selected.alias,**unit})
            require(sum(len(u["text"]) for u in units)<=2*MAX_TEXT,"total corpus budget")
        return units,anchor

    def list_files(self):
        # Recheck withdrawal and byte integrity; don't parse on a metadata-only request.
        require(not self.closed,"selection closed")
        try:
            with snapshot(self.root) as (vault,_):
                for selected in self.selection:
                    require(resolve(vault,self.scope,selected.batch,selected.occurrence,selected.alias)==selected,
                            "selection changed")
                    checked_bytes(vault,self.scope,selected)
        except Exception:
            self.close()
            raise
        return [{"file":s.alias,"format":s.kind,"coverage":COVERAGE[s.kind]} for s in self.selection]

    def search(self, query):
        """Return exact excerpt positions and owner-held provenance. No generated answer."""
        query=query_text(query)
        try:
            units,anchor=self._load()
            indexes,backend=matches(units,query,self.backend)
            sources={s.alias:s for s in self.selection}
            hits=[]
            for i in indexes[:MAX_HITS]:
                unit=units[i]
                start=unit["text"].index(query)
                end=start+len(query)
                left=max(0,start-EXCERPT_CONTEXT)
                right=min(len(unit["text"]),end+EXCERPT_CONTEXT)
                s=sources[unit["file"]]
                hits.append({"file":s.alias,"location":unit["location"],
                             "excerpt":unit["text"][left:right],"excerpt_start":left,"match_start":start,
                             "match_end":end,"source_sha256":s.sha256,"manifest_sha256":s.manifest,
                             "batch":s.batch,"occurrence":s.occurrence})
            return {"query":query,"hits":hits,"matched_units":len(indexes),
                    "truncated":len(indexes)>MAX_HITS,"backend":backend,
                    "history_head":list(anchor),"authority":"owner_selected_read_only",
                    "generated_answer":False}
        except Exception:
            # A broken/withdrawn source invalidates this entire selection, not just one result.
            self.close()
            raise

    def lookup_table(self, alias, key_column, key_value, value_column, *, sheet=None):
        """Exact owner-selected table lookup: unique header, unique row, literal cell.
        No model interpretation, formula evaluation, arbitrary path or column guessing.
        """
        for text in (key_column,key_value,value_column):
            query_text(text)
        selected=next((s for s in self.selection if s.alias==alias),None)
        require(selected and selected.kind in ("csv","xlsx"),"selected table required")
        require((selected.kind=="csv" and sheet is None) or
                (selected.kind=="xlsx" and type(sheet) is str and 0<len(sheet)<=31 and sheet.isprintable()),
                "explicit Excel sheet required; no CSV sheet")
        try:
            units,anchor=self._load()
            rows=[u for u in units if u["file"]==alias and
                  (selected.kind=="csv" or u["location"].get("sheet")==sheet)]
            number="record" if selected.kind=="csv" else "row"
            value = lookup_rows(rows, number, key_column, key_value, value_column)
            return dict(value, file=alias, history_head=list(anchor), source_sha256=selected.sha256,
                        manifest_sha256=selected.manifest, batch=selected.batch, occurrence=selected.occurrence)
        except Exception:
            self.close()
            raise


def lookup_rows(rows, number, key_column, key_value, value_column):
    """Shared literal lookup. Callers must independently bind the selected source."""
    for text in (key_column, key_value, value_column):
        query_text(text)
    require(number in ("record", "row") and rows and rows[0]["location"][number] == 1,
            "missing explicit header row")
    header = json.loads(rows[0]["text"])
    require(type(header) is list and header.count(key_column) == 1 and header.count(value_column) == 1,
            "missing or ambiguous table heading")
    k, v = header.index(key_column), header.index(value_column)
    found = []
    for row in rows[1:]:
        values = json.loads(row["text"])
        require(type(values) is list and len(values) <= len(header), "malformed table row")
        if len(values) > k and values[k] == key_value:
            found.append((row, values))
    result = dict(key_column=key_column, key=key_value, value_column=value_column,
                  matches=len(found), generated_answer=False, formula_evaluated=False)
    if len(found) != 1:
        return dict(result, status="not_found" if not found else "ambiguous")
    row, values = found[0]
    result.update(location=row["location"], column=v+1)
    if len(values) <= v or values[v] == "":
        return dict(result, status="empty_cell")
    return dict(result, status="found", value=values[v])
