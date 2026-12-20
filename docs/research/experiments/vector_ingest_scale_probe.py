"""Actual 10k source-bound CPU vectors with durable mid-scale hard process exit."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
from time import monotonic
from cognitive_os import file_cli,knowledge_index as lex,knowledge_vector as vec,vector_ingest as intake,file_semantic
from cognitive_os.vault_candidate import Vault,hashfile
from .source_vector_scale_probe import line,TOPICS


def child():
    request=json.load(sys.stdin)
    model=file_semantic.PublicEmbedding(Path(request["model"]))
    args=(Path(request["root"]),request["id"],request["anchor"])
    initial=intake.advance(*args,model,quantum=4)
    assert initial["completed_units"]==2048
    original=vec.add_many
    def after(*args,**kwargs):
        result=original(*args,**kwargs)
        assert result["added"]==512
        os._exit(90)
    vec.add_many=after
    intake.advance(*args,model)
    raise AssertionError("hard exit required")


def run(model_dir,documents=160):
    assert 40<=documents<=160 and documents%8==0
    start=monotonic()
    target=documents*64
    mode="int8_rerank"
    with tempfile.TemporaryDirectory(prefix="public-vector-ingest-scale-") as directory:
        temp=Path(directory)
        root=temp/"butler-files-lab-vector-scale"
        file_cli.create(root)
        lex.initialize(root)
        vec.initialize(root,precision=mode)
        sources=[]
        with closing(Vault(root/"vault")) as vault:
            for doc in range(documents):
                batch=f"d{doc:03d}"
                path=temp/(batch+".txt")
                path.write_text("\n".join(line(doc,i) for i in range(64))+"\n",encoding="utf8")
                vault.ingest(batch,"owner",path)
                sources.append((batch,vault.manifest(batch)[0]["entries"][0]["occurrence"]))
            for offset in range(0,len(sources),32):
                lex.add_many(root,sources[offset:offset+32])
            original=hashfile(root/"vault"/"vault.db")
            plan=intake.create(root,[[b,o,list(range(64))] for b,o in sources],precision=mode)
            assert plan["total_units"]==target and plan["batches"]==target//512
            args=(root,plan["id"],plan["plan_sha256"])
            t=monotonic()
            result=subprocess.run([sys.executable,"-m","docs.research.experiments.vector_ingest_scale_probe","--child"],
                input=json.dumps({"root":str(root),"model":str(model_dir),"id":plan["id"],"anchor":plan["plan_sha256"]}),
                capture_output=True,text=True,timeout=240)
            assert result.returncode==90,(result.returncode,result.stderr[-800:])
            assert intake.status(*args)["completed_units"]==2048
            with vec.opened(root,precision=mode) as (_,db,_):
                assert db.execute("SELECT COUNT(*) FROM refs").fetchone()==(2560,)
            print("actual cursor=2048, native refs=2560; restart",flush=True)
            model=file_semantic.PublicEmbedding(model_dir)
            real=model.encode
            encoded=[]
            def tracked(texts):
                encoded.append(len(texts))
                return real(texts)
            model.encode=tracked
            first=intake.advance(*args,model)
            assert first["completed_units"]==2560 and first["reused_this_pump"]==512 and not encoded
            pumps=[first["completed_units"]]
            while not intake.status(*args)["complete"]:
                result=intake.advance(*args,model,quantum=2)
                assert result["completed_units"]>pumps[-1] and result["reused_this_pump"]==0
                pumps.append(result["completed_units"])
                print("actual source vectors",pumps[-1],"/",target,flush=True)
            assert sum(encoded)==target-2560
            assert intake.advance(*args,model)["quanta"]==0
            assert hashfile(root/"vault"/"vault.db")==original and not (root/vec.DB_NAME).exists()
            with vec.opened(root,precision=mode) as (_,db,_):
                assert db.execute("SELECT COUNT(*) FROM refs").fetchone()==(target,)
                assert db.execute("SELECT COUNT(*) FROM vectors").fetchone()==(target,)
                assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            build=monotonic()-t
            query_ms=[]
            scoped_checks=0
            queries=[s[:65] for s in TOPICS]
            for phase in ("before","after"):
                if phase=="after":
                    vault.withdraw(sources[0][0])
                    assert not intake.status(*args)["catalog_current"]
                    try:
                        intake.advance(*args,model)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("stale plan not frozen")
                for query in queries:
                    t=monotonic()
                    answer=vec.rank(root,query,model,precision=mode)
                    query_ms.append((monotonic()-t)*1000)
                    hits=answer["candidates"]
                    assert len(hits)==5 and answer["authority"]=="none" and not answer["recall_complete"]
                    assert not answer["uses_float_vector_sidecar"] and len({(h["batch"],h["unit_index"]) for h in hits})==5
                    for h in hits:
                        assert h["text"]==line(int(h["batch"][1:]),h["unit_index"])
                        assert phase=="before" or h["batch"]!=sources[0][0]
                        scoped_checks+=1
            assert vec.prune(root,precision=mode)["removed_sources"]==1
            with vec.opened(root,precision=mode) as (_,db,_):
                assert db.execute("SELECT COUNT(*) FROM refs").fetchone()==(target-64,)
                assert db.execute("SELECT COUNT(*) FROM vectors").fetchone()==(target-64,)
                assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            return {"synthetic":True,"actual_cpu_model_vectors":target,"documents":documents,
                    "units_per_document":64,"plan_batches":plan["batches"],"hard_exit":90,
                    "durable_cursor_at_exit":2048,"native_vectors_at_exit":2560,"replayed_without_encode":512,
                    "new_actual_encodes_after_replay":target-2560,"completed_units":target,"duplicate_refs":0,
                    "pump_progress":pumps,"verified_returned_source_units":scoped_checks,"queries":len(query_ms),
                    "query_median_ms":round(statistics.median(query_ms),3),"query_max_ms":round(max(query_ms),3),
                    "withdrawn_source_filtered_and_pruned":True,"stale_plan_frozen":True,"physical_rows_after_prune":target-64,
                    "compact_database_bytes":(root/vec.COMPACT_DB_NAME).stat().st_size,"float_sidecar_exists":False,
                    "source_unchanged_before_withdrawal":True,"integrity":True,"build_seconds":round(build,3),
                    "elapsed_seconds":round(monotonic()-start,3),"exact_recall_claimed":False,"authority":"none"}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("embedding",nargs="?",type=Path)
    p.add_argument("--documents",type=int,default=160)
    p.add_argument("--output",type=Path)
    p.add_argument("--child",action="store_true")
    a=p.parse_args()
    if a.child:
        child()
    else:
        evidence=run(a.embedding.resolve(),a.documents)
        report=json.dumps(evidence,indent=2)
        if a.output:
            a.output.write_text(report+"\n",encoding="utf8")
        print(report,flush=True)
