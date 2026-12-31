"""Spawn fresh processes and hard-exit during DAG and actual SQLite effect commits."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from time import monotonic

from cognitive_os import file_cli, knowledge_index as index, task_agent as agent
from cognitive_os.vault_candidate import Vault, hashfile


def setup(root):
    file_cli.create(root)
    index.initialize(root)
    path=root/"inbox"/"public.csv"
    path.write_text("item,amount\nORCHID,41\nMAPLE,41\n",encoding="utf8")
    with closing(Vault(root/"vault")) as v:
        v.ingest("public","owner",path)
        occ=v.manifest("public")[0]["entries"][0]["occurrence"]
    index.add(root,"public",occ)
    agent.initialize(root)
    return occ


def child(mode, root, ident, anchor):
    p=(root,ident,anchor)
    if mode=="crash_collect":
        real=agent.execute
        def execute(*a, **k):
            result=real(*a,**k)
            if a[2]["id"]=="s08":
                os._exit(81)
            return result
        agent.execute=execute
        agent.advance(*p)
        raise AssertionError("missing collect crash")
    if mode.startswith("crash_effect"):
        real=agent.ledger
        @contextmanager
        def ledger(*a, **k):
            with real(*a,**k) as t:
                yield t
                if mode=="crash_effect_before" and t[1]=="approved":
                    os._exit(82)
            if mode=="crash_effect_after" and t[1]=="approved":
                os._exit(83)
        agent.ledger=ledger
        agent.publish(*p)
        raise AssertionError("missing effect crash")
    if mode=="run":
        r=agent.advance(*p)
    elif mode=="status":
        r=agent.status(*p)
    elif mode=="publish":
        r=agent.publish(*p)
    elif mode=="published":
        r=agent.published(*p)
    else:
        raise ValueError(mode)
    print(json.dumps(r))


def run():
    started=monotonic()
    invocations=0
    with tempfile.TemporaryDirectory(prefix="public-effect-probe-") as tmp:
        root=Path(tmp)/"butler-files-lab-task"
        occ=setup(root)
        before=hashfile(root/"vault"/"vault.db")
        # 29 dependent search nodes, two table nodes, one comparison. Real source
        # reparsing each step; a bounded task chain may resume across processes.
        tasks=[]
        for i in range(29):
            tasks.append({"id":f"s{i:02}","kind":"search","depends":[f"s{i-1:02}"] if i else [],
                          "args":{"literal":"ORCHID"}})
        for label,key in (("left","ORCHID"),("right","MAPLE")):
            tasks.append({"id":label,"kind":"table","depends":["s28"],"args":{
                "tables":[{"file":"f1","sheet":None}],"key_column":"item","key":key,"value_column":"amount"}})
        tasks.append({"id":"equal","kind":"compare","depends":["left","right"],"args":{"left":"left","right":"right"}})
        p=agent.create(root,[occ],tasks)
        args=(root,p["id"],p["plan_sha256"])
        def invoke(mode, code=0):
            nonlocal invocations
            invocations+=1
            result=subprocess.run([sys.executable,"-m",__spec__.name,"--child",mode,*map(str,args)],
                                  capture_output=True,text=True,timeout=120)
            assert result.returncode==code,(mode,result.returncode,result.stderr)
            return json.loads(result.stdout) if code==0 else None
        assert invoke("run")["completed"]==8
        invoke("crash_collect",81)
        assert invoke("status")["completed"]==8
        end=invoke("run")
        while end["phase"]=="collecting":
            end=invoke("run")
        assert end["completed"]==32 and all(r["status"] in agent.OK for r in end["results"])
        preview=agent.preview(*args)
        assert preview["evidence"][-1]["equal"]
        agent.approve(*args,preview["approval_binding"])
        invoke("crash_effect_before",82)
        assert invoke("status")["effect_phase"]=="approved"
        invoke("crash_effect_after",83)
        assert invoke("status")["effect_phase"]=="published"
        assert not invoke("publish")["changed"]
        assert invoke("published")==preview
        directory=root/agent.PARENT/p["id"]
        with closing(sqlite3.connect(directory/"effect.sqlite3")) as db:
            assert db.execute("SELECT COUNT(*) FROM effect").fetchone()==(1,)
        assert agent.withdraw(*args)["phase"]=="revoked"
        assert hashfile(root/"vault"/"vault.db")==before
        return {"synthetic":True,"actual_langgraph":True,"actual_sqlite_effect":True,"tasks":32,
                "independent_subprocess_invocations":invocations,"exit81_checkpoint_resume":8,
                "exit82_precommit_rolled_back":True,"exit83_postcommit_reused":True,
                "one_effect_row":True,"local_report_reversible":True,"vault_unchanged":True,
                "checkpoint_bytes":(directory/"checkpoint.sqlite3").stat().st_size,
                "effect_bytes":(directory/"effect.sqlite3").stat().st_size,
                "elapsed_seconds":round(monotonic()-started,3),"external_execution":False}


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--child":
        child(sys.argv[2],Path(sys.argv[3]),sys.argv[4],sys.argv[5])
    else:
        print(json.dumps(run(),indent=2))
