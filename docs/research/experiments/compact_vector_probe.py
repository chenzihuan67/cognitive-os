"""Actual persistent opt-in INT8 index + fresh source-revalidated float rerank.

No float vector DB exists in this disposable compact lab. Independent exact
oracle built by actual public CPU encoding of synthetic corpus in probe memory.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import statistics
import tempfile
from time import monotonic

from cognitive_os import file_cli,file_semantic as semantic,knowledge_index as lex,knowledge_vector as vectors
from cognitive_os.vault_candidate import Vault,hashfile
from .source_vector_scale_probe import line,TOPICS


def run(model_dir,documents=16,units=64):
    import numpy as np
    assert 8<=documents<=32 and 8<=units<=64
    start=monotonic()
    model=semantic.PublicEmbedding(model_dir)
    mode="int8_rerank"
    with tempfile.TemporaryDirectory(prefix="public-compact-proof-") as directory:
        temp=Path(directory)
        root=temp/"butler-files-lab-compact"
        file_cli.create(root)
        lex.initialize(root)
        vectors.initialize(root,precision=mode)
        sources=[]
        texts=[]
        with closing(Vault(root/"vault")) as vault:
            for d in range(documents):
                batch=f"d{d:03d}"
                path=temp/(batch+".txt")
                lines=[line(d,i) for i in range(units)]
                texts.extend(lines)
                path.write_text("\n".join(lines)+"\n",encoding="utf8")
                vault.ingest(batch,"owner",path)
                sources.append((batch,vault.manifest(batch)[0]["entries"][0]["occurrence"]))
            for i in range(0,documents,16):
                lex.add_many(root,sources[i:i+16])
            original=hashfile(root/"vault"/"vault.db")
            selections=[(b,o,list(range(units))) for b,o in sources]
            group=min(16,vectors.MAX_BATCH_VECTORS//units)
            t=monotonic()
            for i in range(0,documents,group):
                assert vectors.add_many(root,selections[i:i+group],model,precision=mode)["added"]==len(selections[i:i+group])*units
            build=monotonic()-t
            assert vectors.add_many(root,selections[:group],model,precision=mode)["reused"]==group*units
            assert not (root/vectors.DB_NAME).exists()
            # Re-encode independently, not read hidden float sidecar.
            raw=[]
            for i in range(0,len(texts),4):
                raw.extend(model.encode(texts[i:i+4]))
            matrix=np.array(raw,dtype=np.float32)
            matrix/=np.linalg.norm(matrix,axis=1,keepdims=True)
            queries=[TOPICS[(i*3)%len(TOPICS)][:48]+f" record {(i*3)%documents:03d}-{(i*11)%units:03d}" for i in range(8)]
            queries+=["train station platform schedule","植物与兰花","台風の降雨","invoice budget"]
            results=[]
            def compare(q,withdrawn):
                query=np.array(model.encode([q])[0],dtype=np.float32)
                query/=np.linalg.norm(query)
                live=np.arange(units if withdrawn else 0,len(texts))
                dist=1-matrix[live]@query
                oracle=set(map(int,live[np.argsort(dist,kind="stable")[:5]]))
                t=monotonic()
                answer=vectors.rank(root,q,model,precision=mode)
                elapsed=(monotonic()-t)*1000
                assert answer["authority"]=="none" and answer["shortlist_size"]<=20
                assert not answer["recall_complete"] and not answer["uses_float_vector_sidecar"]
                actual={int(h["batch"][1:])*units+h["unit_index"] for h in answer["candidates"]}
                assert len(actual)==5 and all(i in live for i in actual)
                lookup={int(i):float(d) for i,d in zip(live,dist)}
                assert all(abs(lookup[int(h["batch"][1:])*units+h["unit_index"]]-h["cosine_distance"])<1e-5
                           for h in answer["candidates"])
                return {"withdrawn":withdrawn,"top5_overlap":len(actual&oracle),"rerank_source_score_verified":True,
                        "verified_query_ms":round(elapsed,3),"shortlist_size":answer["shortlist_size"]}
            for q in queries:
                results.append(compare(q,False))
            assert hashfile(root/"vault"/"vault.db")==original
            vault.withdraw(sources[0][0])
            for q in queries[:4]:
                results.append(compare(q,True))
            assert vectors.prune(root,precision=mode)["removed_sources"]==1
            with vectors.opened(root,precision=mode) as (_,db,_):
                assert db.execute("SELECT COUNT(*) FROM refs").fetchone()==((documents-1)*units,)
                assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
                assert all(len(blob)==384 for (blob,) in db.execute("SELECT embedding FROM vectors"))
            assert not (root/vectors.DB_NAME).exists()
            return {"schema":"compact-source-rerank:1","actual_model_vectors":len(texts),"documents":documents,
                    "units_per_document":units,"independent_oracle_model_vectors":len(texts),"actual_cpu_embedding":True,
                    "actual_native_sqlite_vec_int8":True,"model_revision":semantic.REVISION,
                    "compact_database_bytes":(root/vectors.COMPACT_DB_NAME).stat().st_size,
                    "float_sidecar_exists":False,"queries":len(results),"top5_overlap":sum(r["top5_overlap"] for r in results),
                    "top5_possible":5*len(results),"all_returned_float_scores_verified":True,
                    "withdrawn_source_filtered_and_pruned":True,"vault_unchanged_before_withdrawal":True,
                    "idempotent_batch":True,"build_seconds":round(build,3),
                    "verified_query_median_ms":round(statistics.median(r["verified_query_ms"] for r in results),3),
                    "elapsed_seconds":round(monotonic()-start,3),"authority":"none","recall_complete":False,
                    "semantic_truth_verified":False,"details":results}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("embedding",type=Path)
    p.add_argument("--documents",type=int,default=16)
    p.add_argument("--units",type=int,default=64)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    result=run(a.embedding.resolve(),a.documents,a.units)
    a.output.write_text(json.dumps(result,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in result.items() if k!="details"}),flush=True)
