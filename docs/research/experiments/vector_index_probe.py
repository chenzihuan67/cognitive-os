"""Actual pinned public CPU embeddings + persistent SQLite-vec, and independent 100k KNN oracle."""
import argparse
from contextlib import closing
import heapq
import json
from pathlib import Path
import sqlite3
import tempfile
from time import monotonic

from cognitive_os import file_cli,file_semantic as semantic,knowledge_index as lexical,knowledge_vector as vector,knowledge_hybrid
from cognitive_os.vault_candidate import Vault,hashfile

DOCS=[
    ("travel","The express train departs from the railway station on Monday."),
    ("plant","Solar energy helps leaves produce sugar through photosynthesis."),
    ("medical","The physician examines a patient at the hospital."),
    ("cooking","The baker kneads dough before placing bread in the oven."),
    ("finance","The monthly company expense report lists the budget and payments."),
    ("ocean","Whales inhabit the ocean and breathe air."),
    ("robot","The robot arm assembles mechanical components in the factory."),
    ("weather","A typhoon will bring heavy rain and strong winds."),
    ("jp","電車は月曜日に駅から出発します。"),
    ("zh","鲸鱼生活在海洋中，需要呼吸空气。"),
    ("conflict","The railway station timetable claims Tuesday instead of Monday."),
    ("distractor","The train station closes after midnight on holidays.")
]
QUERIES=[("railway departure date","travel"),("植物が光で糖を作る","plant"),("bake a loaf","cooking"),
         ("鲸鱼在哪里生活","zh"),("medical appointment","medical"),("typhoon weather","weather")]


def corpus(model_dir):
    embedder=semantic.PublicEmbedding(model_dir)
    with tempfile.TemporaryDirectory(prefix="public-vector-corpus-") as tmp:
        root=Path(tmp)/"butler-files-lab-vector"
        file_cli.create(root)
        lexical.initialize(root)
        vector.initialize(root)
        with closing(Vault(root/"vault")) as vault:
            for label,text in DOCS:
                f=Path(tmp)/(label+".txt")
                f.write_text(text,encoding="utf8")
                vault.ingest(label,"owner",f)
                occurrence=vault.manifest(label)[0]["entries"][0]["occurrence"]
                lexical.add(root,label,occurrence)
                assert vector.add(root,label,occurrence,[0],embedder)["added"]==1
                assert vector.add(root,label,occurrence,[0],embedder)["reused"]==1
            before=hashfile(root/"vault"/"vault.db")
            results=[]
            for question,expected in QUERIES:
                response=vector.rank(root,question,embedder)
                names=[h["batch"] for h in response["candidates"]]
                assert len(names)==5 and not response["claim_truth_verified"]
                results.append({"query":question,"expected_topic":expected,"top1":names[0],
                                "top5":names,"target_top5":expected in names})
            hybrid=knowledge_hybrid.search(root,"railway station",embedder)
            assert hybrid["literal_hits"] and any(c["also_literal_candidate"] for c in hybrid["semantic_candidates"])
            assert not hybrid["semantic_rank_is_truth"]
            assert hashfile(root/"vault"/"vault.db")==before
            vault.withdraw("travel")
            assert "travel" not in [h["batch"] for h in vector.rank(root,"railway departure date",embedder)["candidates"]]
            assert vector.prune(root)["removed_sources"]==1
            return {"synthetic":True,"actual_cpu_embedding":True,"actual_vec0":True,"indexed_units":len(DOCS),
                    "top1":sum(r["top1"]==r["expected_topic"] for r in results),
                    "top5":sum(r["target_top5"] for r in results),"queries":results,
                    "hybrid_provenance_join_verified":True,"withdrawn_filtered_before_knn":True,"vault_read_only":True,"semantic_truth_verified":False}


def scale(count):
    import numpy as np
    # Synthetic random vectors, NOT claims about real embedding quality or private data.
    rng=np.random.default_rng(42)
    query=rng.normal(size=semantic.DIM).astype(np.float32)
    query/=np.linalg.norm(query)
    expected=[]
    with tempfile.TemporaryDirectory(prefix="public-vec-scale-") as tmp:
        path=Path(tmp)/"synthetic.sqlite3"
        with closing(sqlite3.connect(path)) as db,db:
            vector.extension(db)
            db.execute(f"CREATE VIRTUAL TABLE v USING vec0(embedding float[{semantic.DIM}] distance_metric=cosine,source int)")
            start=monotonic()
            for start_id in range(0,count,1000):
                n=min(1000,count-start_id)
                batch=rng.normal(size=(n,semantic.DIM)).astype(np.float32)
                batch/=np.linalg.norm(batch,axis=1)[:,None]
                distances=1-(batch@query)
                for j,d in enumerate(distances):
                    # Independently calculate oracle on eligible sources only.
                    if (start_id+j)%3!=0:
                        item=(-float(d),start_id+j+1)
                        if len(expected)<5:
                            heapq.heappush(expected,item)
                        else:
                            heapq.heappushpop(expected,item)
                db.executemany("INSERT INTO v(rowid,embedding,source) VALUES(?,?,?)",
                               ((start_id+j+1,batch[j].tobytes(),(start_id+j)%3) for j in range(n)))
            build=monotonic()-start
            query_blob=query.tobytes()
            t=monotonic()
            hits=db.execute("SELECT rowid,distance,source FROM v WHERE embedding MATCH ? AND k=5 AND source IN (1,2) ORDER BY distance",
                            (query_blob,)).fetchall()
            latency=monotonic()-t
            exp={i:-d for d,i in expected}
            assert {row[0] for row in hits}==set(exp)
            assert all(abs(distance-exp[i])<1e-5 and s!=0 for i,distance,s in hits)
        return {"synthetic":True,"vectors":count,"dimensions":semantic.DIM,"sqlite_database_bytes":path.stat().st_size,
                "insert_seconds":round(build,3),"knn_ms":round(latency*1000,3),"independent_cosine_top5_identical":True,
                "metadata_pre_filter_verified":True,"actual_model_vectors":False}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("public_model",type=Path)
    p.add_argument("--count",type=int,default=100000)
    a=p.parse_args()
    assert 1000<=a.count<=100000
    result={"actual_corpus":corpus(a.public_model.absolute()),"synthetic_scale":scale(a.count)}
    print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
