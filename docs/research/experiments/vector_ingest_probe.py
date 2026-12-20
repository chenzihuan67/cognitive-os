"""Hard-exit after actual native compact vector commit before durable cursor."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic

from cognitive_os import file_cli,knowledge_index as lex,knowledge_vector as vec,vector_ingest as intake,file_semantic
from cognitive_os.vault_candidate import Vault,hashfile
from .source_vector_scale_probe import line


def child():
    request=json.load(sys.stdin)
    model=file_semantic.PublicEmbedding(Path(request["model"]))
    original=vec.add_many
    def after(*args,**kwargs):
        result=original(*args,**kwargs)
        assert result["added"]==512
        os._exit(90)
    vec.add_many=after
    intake.advance(Path(request["root"]),request["id"],request["anchor"],model)
    raise AssertionError("expected actual child hard exit")


def probe(model_dir):
    start=monotonic()
    with tempfile.TemporaryDirectory(prefix="public-vector-ingest-crash-") as temp:
        root=Path(temp)/"butler-files-lab-vector-ingest"
        file_cli.create(root)
        lex.initialize(root)
        mode="int8_rerank"
        vec.initialize(root,precision=mode)
        sources=[]
        with closing(Vault(root/"vault")) as vault:
            for doc in range(16):
                batch=f"d{doc:03d}"
                path=Path(temp)/(batch+".txt")
                path.write_text("\n".join(line(doc,i) for i in range(64))+"\n",encoding="utf8")
                vault.ingest(batch,"owner",path)
                sources.append((batch,vault.manifest(batch)[0]["entries"][0]["occurrence"]))
        lex.add_many(root,sources)
        before=hashfile(root/"vault"/"vault.db")
        plan=intake.create(root,[[b,o,list(range(64))] for b,o in sources],precision=mode)
        assert plan["total_units"]==1024 and plan["batches"]==2
        args=(root,plan["id"],plan["plan_sha256"])
        result=subprocess.run([sys.executable,"-m","docs.research.experiments.vector_ingest_probe","--child"],
            input=json.dumps({"root":str(root),"model":str(model_dir),"id":plan["id"],"anchor":plan["plan_sha256"]}),
            capture_output=True,text=True,timeout=180)
        assert result.returncode==90,(result.returncode,result.stderr[-1000:])
        assert intake.status(*args)["completed_units"]==0
        with vec.opened(root,precision=mode) as (_,db,_):
            assert db.execute("SELECT COUNT(*) FROM refs").fetchone()==(512,)
        # Reopen model and cursor in caller; count actual encode inputs to prove
        # restart does not re-embed the already committed 512 units.
        model=file_semantic.PublicEmbedding(model_dir)
        real=model.encode
        encoded=[]
        def tracked(texts):
            encoded.append(len(texts))
            return real(texts)
        model.encode=tracked
        first=intake.advance(*args,model)
        assert first["completed_units"]==512 and first["reused_this_pump"]==512 and not encoded
        second=intake.advance(*args,model)
        assert second["complete"] and second["completed_units"]==1024 and second["added_this_pump"]==512
        assert sum(encoded)==512
        assert intake.advance(*args,model)["quanta"]==0
        with vec.opened(root,precision=mode) as (_,db,_):
            assert db.execute("SELECT COUNT(*) FROM refs").fetchone()==(1024,)
            assert db.execute("SELECT COUNT(*) FROM vectors").fetchone()==(1024,)
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert hashfile(root/"vault"/"vault.db")==before and not (root/vec.DB_NAME).exists()
        return {"schema":"durable-vector-ingest-crash:1","scope":"synthetic public actual CPU",
                "hard_exit":90,"actual_model_vectors":1024,"committed_before_cursor":512,
                "cursor_after_crash":0,"replayed_existing_vectors":512,"replay_actual_model_encodes":0,
                "new_vectors_second_batch":512,"completed_units":1024,"duplicate_refs":0,
                "completed_replay_no_work":True,"float_db_exists":False,"vault_unchanged":True,
                "integrity":True,"elapsed_seconds":round(monotonic()-start,3)}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("embedding",type=Path,nargs="?")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--child",action="store_true")
    a=parser.parse_args()
    if a.child:
        child()
    else:
        result=probe(a.embedding.resolve())
        a.output.write_text(json.dumps(result,indent=2),encoding="utf8")
        print(json.dumps(result),flush=True)
