"""Actual thousands of source-bound public CPU vectors; native int8 differential.

No random-vector substitute for the corpus. Float32 production-candidate path
remains the reference; an isolated quantized sidecar is a benchmark, not default.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import statistics
import tempfile
from time import monotonic

from cognitive_os import file_cli,file_semantic as semantic,knowledge_index as lex,knowledge_vector as vectors
from cognitive_os.vault_candidate import Vault,hashfile

TOPICS=[
    "Railway maintenance crews inspect a station platform and train schedule.",
    "A botanist measures photosynthesis and records the growth of orchids.",
    "The kitchen baker prepares dough and measures the oven temperature.",
    "Ocean researchers observe migrating whales and collect water samples.",
    "月曜日に図書館の資料を整理して目録を確認する。",
    "工厂记录机器人手臂的定期检查与维护结果。",
    "The accounting team reconciles an invoice with the monthly budget.",
    "気象観測所は台風の接近と降雨の記録を更新する。",
]


def line(doc,unit):
    return TOPICS[(doc+unit)%len(TOPICS)]+f" Fixture record {doc:03d}-{unit:03d}: revision {(doc*71+unit*13)%997:03d}."


def probe(model_dir,documents=64,units=64):
    import numpy as np
    assert 8<=documents<=128 and 8<=units<=64
    started=monotonic()
    embed=semantic.PublicEmbedding(model_dir)
    with tempfile.TemporaryDirectory(prefix="public-source-vectors-") as directory:
        temp=Path(directory)
        root=temp/"butler-files-lab-source-vectors"
        file_cli.create(root)
        lex.initialize(root)
        vectors.initialize(root)
        with closing(Vault(root/"vault")) as vault:
            sources=[]
            for doc in range(documents):
                batch=f"d{doc:03d}"
                path=temp/(batch+".txt")
                path.write_text("\n".join(line(doc,i) for i in range(units))+"\n",encoding="utf8")
                vault.ingest(batch,"owner",path)
                occ=vault.manifest(batch)[0]["entries"][0]["occurrence"]
                sources.append((batch,occ))
            for offset in range(0,documents,16):
                lex.add_many(root,sources[offset:offset+16])
            before=hashfile(root/"vault"/"vault.db")
            selections=[(b,o,list(range(units))) for b,o in sources]
            t=monotonic()
            group=min(16,512//units)
            for offset in range(0,documents,group):
                result=vectors.add_many(root,selections[offset:offset+group],embed)
                assert result["added"]==len(selections[offset:offset+group])*units
                print(f"actual source model vectors: {min(offset+group,documents)*units}/{documents*units}",flush=True)
            build=monotonic()-t
            assert vectors.add_many(root,selections[:group],embed)["reused"]==group*units
            assert hashfile(root/"vault"/"vault.db")==before
            # Independent numerical cosine across the actual model output bytes,
            # associated with the exact admitted source and unit digest.
            with vectors.opened(root) as (_,db,_):
                rows=db.execute("SELECT v.rowid,v.embedding,v.source,s.batch,r.ordinal FROM vectors v "
                                "JOIN refs r ON r.id=v.rowid JOIN sources s ON s.id=r.source ORDER BY v.rowid").fetchall()
            assert len(rows)==documents*units
            matrix=np.stack([np.frombuffer(r[1],dtype=np.float32) for r in rows])
            matrix=matrix/np.linalg.norm(matrix,axis=1,keepdims=True)
            lookup={(r[3],r[4]):r[0] for r in rows}
            ids=np.array([r[0] for r in rows])
            sid=np.array([r[2] for r in rows])
            # Identical detached native vec0 layouts; retain no text. Exact source
            # database itself stays unchanged and is independently revalidated.
            compact=temp/"detached-int8.sqlite3"
            exact=temp/"detached-float.sqlite3"
            for path,kind in ((exact,"float"),(compact,"int8")):
                with closing(sqlite3.connect(path)) as qdb,qdb:
                    ext=vectors.extension(qdb)
                    qdb.execute(f"CREATE VIRTUAL TABLE v USING vec0(embedding {kind}[384] distance_metric=cosine,source int)")
                    expr="?" if kind=="float" else "vec_quantize_int8(?,'unit')"
                    qdb.executemany(f"INSERT INTO v(rowid,embedding,source) VALUES(?,{expr},?)",
                                    ((r[0],r[1],r[2]) for r in rows))
            queries=[TOPICS[((i*7)%documents+(i*13)%units)%len(TOPICS)][:48]+
                     f" record {(i*7)%documents:03d}-{(i*13)%units:03d}" for i in range(12)]
            queries+=["train station platform schedule","orchid growth and light","bread oven temperature",
                      "where whales migrate","図書館の目録","机器人维护检查","invoice budget","台風と降雨"]
            results=[]
            def compare(query,phase,removed):
                values=embed.encode([query])[0]
                q=np.array(values,dtype=np.float32);q/=np.linalg.norm(q)
                candidates=np.array([i for i,s in enumerate(sid) if int(s) not in removed])
                distances=1-matrix[candidates]@q
                order=np.argsort(distances,kind="stable")[:5]
                oracle={int(ids[candidates[i]]) for i in order}
                start=monotonic()
                actual=vectors.rank(root,query,embed)["candidates"]
                verified_ms=(monotonic()-start)*1000
                retrieved={lookup[(h["batch"],h["unit_index"])] for h in actual}
                # Near ties at float32 boundary: do not claim arbitrary tie order.
                expected={int(ids[candidates[i]]):float(distances[i]) for i in range(len(candidates))}
                cutoff=max(expected[i] for i in oracle)
                assert len(retrieved)==5 and all(expected[i]<=cutoff+1e-5 for i in retrieved)
                with closing(sqlite3.connect(compact)) as qdb:
                    ext=vectors.extension(qdb)
                    blob=vectors.vector(ext,values)
                    live=sorted(set(map(int,sid))-set(removed))
                    sql="SELECT rowid,distance,source FROM v WHERE embedding MATCH vec_quantize_int8(?,'unit') AND k=5 AND source IN ("+",".join("?" for _ in live)+") ORDER BY distance"
                    t=monotonic()
                    quant=qdb.execute(sql,(blob,*live)).fetchall()
                    quant_ms=(monotonic()-t)*1000
                    shortlist=qdb.execute(sql.replace("k=5","k=20"),(blob,*live)).fetchall()
                assert all(s not in removed for _,_,s in quant+shortlist)
                # Offline comparison with true float values, not a production compact reranker.
                rescored=sorted((r[0] for r in shortlist),key=lambda i:(expected[i],i))[:5]
                overlap=len(oracle&{r[0] for r in quant})
                return {"phase":phase,"float_oracle_overlap":len(oracle&retrieved),"float_within_oracle_tie_tolerance":True,
                        "int8_top5_overlap":overlap,"int8_shortlist20_float_oracle_overlap":len(oracle&set(rescored)),"int8_ineligible":0,"verified_float_ms":round(verified_ms,3),
                        "detached_int8_sql_ms":round(quant_ms,3)}
            for query in queries:
                results.append(compare(query,"initial",set()))
            withdrawn_sid=rows[0][2]
            vault.withdraw(sources[0][0])
            for query in queries[:4]:
                results.append(compare(query,"withdrawn",{withdrawn_sid}))
            assert vectors.prune(root)["removed_sources"]==1
            with vectors.opened(root) as (_,db,_):
                assert db.execute("SELECT COUNT(*) FROM refs").fetchone()==((documents-1)*units,)
                assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            peak=None
            try:
                import resource
                peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            except ImportError:
                pass
            return {"schema":"source-vector-scale:1","synthetic_documents":documents,"units_per_document":units,
                    "actual_model_vectors":documents*units,"dimensions":384,"actual_public_embedding_revision":semantic.REVISION,
                    "build_seconds":round(build,3),"batch_units_limit":vectors.MAX_BATCH_VECTORS,"source_vector_db_bytes":(root/vectors.DB_NAME).stat().st_size,
                    "detached_float_db_bytes":exact.stat().st_size,"detached_int8_db_bytes":compact.stat().st_size,
                    "query_count":len(results),"float_oracle_top5_overlap":sum(r["float_oracle_overlap"] for r in results),
                    "float_tie_tolerance_all":all(r["float_within_oracle_tie_tolerance"] for r in results),
                    "int8_top5_overlap":sum(r["int8_top5_overlap"] for r in results),
                    "int8_shortlist20_float_oracle_overlap":sum(r["int8_shortlist20_float_oracle_overlap"] for r in results),
                    "int8_ineligible_results":0,"withdrawn_units_pruned":units,
                    "idempotent_batch":True,"vault_unchanged_before_withdrawal":True,"integrity":True,
                    "verified_float_median_ms":round(statistics.median(r["verified_float_ms"] for r in results),3),
                    "detached_int8_sql_median_ms":round(statistics.median(r["detached_int8_sql_ms"] for r in results),3),
                    "peak_process_rss_platform_units":peak,"authority":"none","semantic_truth_verified":False,
                    "quantization_is_detached_benchmark_not_default":True,"elapsed_seconds":round(monotonic()-started,3),
                    "queries":results}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("embedding",type=Path)
    p.add_argument("--documents",type=int,default=64)
    p.add_argument("--units",type=int,default=64)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    r=probe(a.embedding.resolve(),a.documents,a.units)
    a.output.write_text(json.dumps(r,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in r.items() if k!="queries"}),flush=True)
