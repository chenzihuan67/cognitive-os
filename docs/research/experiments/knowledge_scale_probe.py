"""Actual Vault + persistent FTS5 synthetic scale probe; no private input."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import statistics
import tempfile
from time import monotonic

from cognitive_os import file_cli,knowledge_index as index
from cognitive_os.vault_candidate import Vault


def run(documents,lines):
    assert documents%10==0 and 10<=documents<=2000 and 1<=lines<=500 and documents*lines<=index.MAX_UNITS
    with tempfile.TemporaryDirectory(prefix="public-index-scale-") as tmp:
        base=Path(tmp)
        root=base/"butler-files-lab-scale"
        file_cli.create(root)
        index.initialize(root)
        start=monotonic()
        with closing(Vault(root/"vault")) as vault:
            for offset in range(0,documents,10):
                batch=f"batch{offset//10:03}"
                source=base/batch
                source.mkdir()
                for i in range(offset,offset+10):
                    (source/f"doc{i:04}.txt").write_text("".join(
                        f"KEY-{i:04}-{j:04} synthesized document record {i} value {i*lines+j} multilingual 月曜日\n"
                        for j in range(lines)),encoding="utf8")
                vault.ingest(batch,"owner",source)
                selections=[(batch,e["occurrence"]) for e in vault.manifest(batch)[0]["entries"] if e["kind"]=="file"]
                additions=index.add_many(root,selections)
                assert len(additions)==10 and all(r["added"] for r in additions)
                if offset in (0,documents//2):
                    assert all(not r["added"] for r in index.add_many(root,selections))
                if (offset+10)%250==0:
                    print(f"indexed {offset+10} / {documents} sources",file=__import__("sys").stderr,flush=True)
            build=monotonic()-start
            stats=index.stats(root)
            assert stats["sources"]==documents and stats["units"]==documents*lines
            samples=[(n*(documents-1)//11,n*(lines-1)//11) for n in range(12)]
            times=[]
            fts_times=[]
            scan_times=[]
            with closing(sqlite3.connect(root/index.DB_NAME)) as db:
                for i,j in samples:
                    query=f"KEY-{i:04}-{j:04}"
                    t=monotonic()
                    result=index.search(root,query)
                    times.append(monotonic()-t)
                    assert len(result["hits"])==1 and f"value {i*lines+j} " in result["hits"][0]["excerpt"]
                    t=monotonic()
                    fts=db.execute('SELECT rowid FROM parts WHERE parts MATCH ?',('"'+query+'"',)).fetchall()
                    fts_times.append(monotonic()-t)
                    t=monotonic()
                    direct=db.execute('SELECT rowid FROM parts WHERE instr(text,?)>0',(query,)).fetchall()
                    scan_times.append(monotonic()-t)
                    assert fts==direct and len(fts)==1
            assert index.integrity(root)["integrity_check"]
            vault.withdraw("batch000")
            assert index.search(root,"KEY-0000-0000")["hits"]==[]
            assert index.prune(root)["removed_sources"]==10
            assert index.stats(root)["units"]==(documents-10)*lines
            return {"synthetic":True,"sources":documents,"units":documents*lines,
                    "sqlite_version":sqlite3.sqlite_version,"database_bytes":stats["database_bytes"],
                    "build_seconds":round(build,3),"verified_search_median_ms":round(statistics.median(times)*1000,3),
                    "fts_sql_median_ms":round(statistics.median(fts_times)*1000,3),
                    "full_fts_content_scan_median_ms":round(statistics.median(scan_times)*1000,3),
                    "exact_query_differentials":len(samples),"withdrawn_filtered_before_prune":True,
                    "pruned_derived_sources":10,"complete_search_claimed":False,"production_default":False}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--documents",type=int,default=250)
    p.add_argument("--lines",type=int,default=400)
    a=p.parse_args()
    print(json.dumps(run(a.documents,a.lines),indent=2),flush=True)
