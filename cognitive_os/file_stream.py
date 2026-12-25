"""Bounded owner-selected UTF-8 text retrieval; no index or model side effects.

Read all selected bytes, even after the result limit, and publish evidence only
after every object's digest and the Vault snapshot validate. The ordinary
parser/agent contract is unchanged; this is an explicit local read-only lane.
"""
import hashlib
import os
from pathlib import Path
import stat

from .file_parsers import MAX_UNIT
from .file_retrieval import (EXCERPT_CONTEXT, MAX_HITS, MAX_FILES, query_text,
                             require, resolve, snapshot)
from .vault_candidate import key, plain

MAX_FILE_BYTES = 64 << 20
MAX_BATCH_BYTES = 128 << 20
MAX_PHYSICAL_LINE_BYTES = 64 << 10
MAX_LINES = 1_000_000


def identity(s):
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_nlink


def scan(vault, scope, selected, query, hits):
    path=plain(vault.root/"objects"/scope/selected.sha256)
    before=path.stat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and
            before.st_size==selected.size,"invalid object")
    fd=os.open(path,os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0))
    digest=hashlib.sha256()
    total=number=matched=0
    with os.fdopen(fd,"rb") as stream:
        opened=os.fstat(stream.fileno())
        require(os.path.samestat(before,opened) and opened.st_nlink==1 and
                opened.st_size==selected.size,"object replaced")
        while raw:=stream.readline(MAX_PHYSICAL_LINE_BYTES+1):
            require(len(raw)<=MAX_PHYSICAL_LINE_BYTES,"physical line budget")
            first=total==0
            total+=len(raw)
            require(total<=selected.size,"object size changed")
            digest.update(raw)
            # A complete physical LF-delimited line cannot split a UTF-8
            # codepoint. splitlines preserves the normal parser's Unicode
            # and CR/CRLF line numbering within that bounded physical line.
            text=raw.decode("utf-8-sig" if first else "utf-8")
            require("\x00" not in text,"binary text rejected")
            for line in text.splitlines():
                number+=1
                require(number<=MAX_LINES and len(line)<=MAX_UNIT,"logical line budget")
                if query is None:
                    continue
                start=line.find(query)
                if start<0:
                    continue
                matched+=1
                if len(hits)<MAX_HITS:
                    end=start+len(query)
                    left=max(0,start-EXCERPT_CONTEXT)
                    right=min(len(line),end+EXCERPT_CONTEXT)
                    hits.append({"file":selected.alias,"location":{"line":number},
                                 "excerpt":line[left:right],"excerpt_start":left,
                                 "match_start":start,"match_end":end,
                                 "source_sha256":selected.sha256,"manifest_sha256":selected.manifest,
                                 "batch":selected.batch,"occurrence":selected.occurrence})
        require(identity(os.fstat(stream.fileno()))==identity(opened),"object changed")
    current=plain(path).stat()
    require(identity(current)==identity(before) and total==selected.size and
            digest.hexdigest()==selected.sha256,"object integrity failure")
    return matched,number


def records_for(vault, scope, occurrences):
    records=tuple(resolve(vault,scope,batch,occurrence,f"f{i+1}",max_bytes=MAX_FILE_BYTES)
                  for i,(batch,occurrence) in enumerate(occurrences))
    require(all(s.kind=="txt" for s in records),"streaming supports UTF-8 txt only")
    require(sum(s.size for s in records)<=MAX_BATCH_BYTES,"total streaming byte budget")
    return records


def pairs(occurrences):
    require(type(occurrences) in (list,tuple) and 1<=len(occurrences)<=MAX_FILES,
            "explicit selection budget")
    require(all(type(x) in (tuple,list) and len(x)==2 and
                all(type(v) is str and 0<len(v)<=100 for v in x) for x in occurrences),
            "invalid selection")
    result=tuple(tuple(x) for x in occurrences)
    require(len(set(result))==len(result),"duplicate selection")
    return result


def run_search(vault, anchor, scope, records, query):
    hits=[]
    matched=lines=0
    for selected in records:
        m,n=scan(vault,scope,selected,query,hits)
        matched+=m
        lines+=n
    return {"query":query,"hits":hits,"matched_units":matched,
            "truncated":matched>MAX_HITS,"backend":"stream_utf8_literal",
            "history_head":list(anchor),"authority":"owner_selected_read_only",
            "generated_answer":False,"verified_bytes":sum(s.size for s in records),
            "scanned_lines":lines}


def search(root, scope, occurrences, query):
    """Ordered explicit occurrence pairs; entire request fails on any bad source."""
    scope=key(scope)
    query=query_text(query)
    selected=pairs(occurrences)
    with snapshot(root) as (vault,anchor):
        return run_search(vault,anchor,scope,records_for(vault,scope,selected),query)


class StreamRetrieval:
    """Explicit owner-pinned session for the existing read-only tool adapter.

    No model-callable constructor or switch; no cached text or reusable write
    capability. All source records are re-resolved and all bytes verified
    on every operation, even list. Invalid selection closes the session.
    """
    def __init__(self,root,scope,occurrences):
        self.root=Path(root).absolute()
        self.scope=key(scope)
        self.pairs=pairs(occurrences)
        self.closed=False
        with snapshot(self.root) as (vault,_):
            self.selection=records_for(vault,self.scope,self.pairs)
            for selected in self.selection:
                scan(vault,self.scope,selected,None,[])

    def close(self):
        self.closed=True

    def _records(self,vault):
        require(not self.closed,"selection closed")
        current=records_for(vault,self.scope,self.pairs)
        require(current==self.selection,"selection changed")
        return current

    def search(self,query):
        query=query_text(query)
        try:
            with snapshot(self.root) as (vault,anchor):
                return run_search(vault,anchor,self.scope,self._records(vault),query)
        except Exception:
            self.close()
            raise

    def list_files(self):
        try:
            with snapshot(self.root) as (vault,_):
                records=self._records(vault)
                for selected in records:
                    scan(vault,self.scope,selected,None,[])
            return [{"file":s.alias,"format":"txt","coverage":"bounded full UTF-8 text line scan"}
                    for s in records]
        except Exception:
            self.close()
            raise
