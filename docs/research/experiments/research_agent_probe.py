"""Actual 64-action LangGraph separate-process cold/restart and hard-exit proof."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sqlite3
import sys
import tempfile
from time import monotonic

from cognitive_os import file_cli,knowledge_index as index,research_agent as agent
from cognitive_os.vault_candidate import Vault,hashfile

CRASH='''import os,sys
from cognitive_os import research_agent as a
original=a.search
def crash(root,plan,g,t):
    result=original(root,plan,g,t)
    if (g,t)==(4,0):
        os._exit(77)
    return result
a.search=crash
a.wf.block_parent_network()
a.advance(*sys.argv[1:],quantum=8)
'''


PLANNER_CRASH="""import os,sys
from cognitive_os import research_agent as a
def planner(options):
    os._exit(78)
a.advance(*sys.argv[1:],quantum=1,planner=planner)
"""

RECORDED_CRASH="""import os,sys
from cognitive_os import research_agent as a
def search(*args):
    os._exit(79)
a.search=search
a.advance(*sys.argv[1:],quantum=1,planner=lambda choices:1)
"""


def run():
    with tempfile.TemporaryDirectory(prefix="public-agent-recovery-") as tmp:
        root=Path(tmp)/"butler-files-lab-long"
        file_cli.create(root)
        index.initialize(root)
        source=Path(tmp)/"source.txt"
        source.write_text("".join(f"PUBLIC-CASE-{i:02} synthetic receipt CANARY-NEVER-CHECKPOINTED\n"
                                  for i in range(32)),encoding="utf8")
        with closing(Vault(root/"vault")) as vault:
            vault.ingest("batch","owner",source)
            occurrence=vault.manifest("batch")[0]["entries"][0]["occurrence"]
        index.add(root,"batch",occurrence)
        agent.initialize(root)
        before=hashfile(root/"vault"/"vault.db")
        plan=agent.create(root,[[f"ABSENT-{i:02}",f"PUBLIC-CASE-{i:02}"] for i in range(32)],64)
        args=[str(root),plan["id"],plan["plan_sha256"]]
        cli=[sys.executable,"-m","cognitive_os.research_agent"]
        children=[]
        def call(cmd,code=0):
            result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
            assert result.returncode==code, f"unexpected child exit {result.returncode}"
            children.append(code)
            return json.loads(result.stdout) if code==0 else None
        start=monotonic()
        first=call(cli+["run",*args,"--quantum","8"])
        assert first["attempted"]==8
        call([sys.executable,"-c",CRASH,*args],77)
        status=call(cli+["status",*args])
        assert status["attempted"]==8 and status["attempts"]==first["attempts"]
        end=call(cli+["run",*args,"--drain"])
        assert end["attempted"]==64 and end["states"]==["candidate_found"]*32
        assert end["phase"]=="awaiting_owner" and end["stop_reason"]=="goals_explored"
        detail=call(cli+["evidence",*args])
        assert len(detail["evidence"])==64
        for i,receipt in enumerate(detail["evidence"]):
            assert bool(receipt["hits"])==bool(i%2)
        call(cli+["review",*args,"0"*64,"reviewed"],1)
        reviewed=call(cli+["review",*args,end["review_binding"],"reviewed"])
        assert reviewed["phase"]=="reviewed" and reviewed["authority"]=="none"
        assert hashfile(root/"vault"/"vault.db")==before
        cp=root/"research-runs"/plan["id"]/"checkpoint.sqlite3"
        data=cp.read_bytes()
        assert not any(token in data for token in (b"CANARY-NEVER-CHECKPOINTED",b"PUBLIC-CASE-",b"ABSENT-"))
        # A model consultation is claimed before inference; uncertain claims are
        # consumed rather than repeated. A saved choice survives a graph crash.
        planner_results=[]
        for script,exit_code,wanted,goal in ((PLANNER_CRASH,78,"rejected",0),(RECORDED_CRASH,79,"accepted",1)):
            p=agent.create(root,[["PUBLIC-CASE-00"],["PUBLIC-CASE-01"]],2,policy="fair",planner_budget=1)
            a=[str(root),p["id"],p["plan_sha256"]]
            call([sys.executable,"-c",script,*a],exit_code)
            # No planner supplied on resume. A recorded consultation is not repeated.
            resumed=call(cli+["run",*a,"--drain"])
            assert resumed["attempted"]==2 and resumed["attempts"][0]["goal"]==goal
            assert resumed["attempts"][0]["proposal"]==wanted
            journal=root/"research-runs"/p["id"]/"planner.sqlite3"
            with closing(sqlite3.connect(journal)) as db:
                assert db.execute("SELECT status FROM proposals").fetchall()==[(wanted,)]
            planner_results.append({"abrupt_exit":exit_code,"journal_status":wanted,
                                    "model_repeated":False,"recovered_goal":goal})
        elapsed=monotonic()-start
        return {"synthetic":True,"separate_child_invocations":len(children),"abrupt_exit_code":77,
                "recovery_cursor":status["attempted"],"actions_completed":end["attempted"],
                "goals_candidate_found":len(end["states"]),"owner_review":True,"wrong_binding_denied":True,"planner_claim_crash_recovery":planner_results,
                "checkpoint_bytes":len(data),"checkpoint_contains_plain_source":False,
                "vault_unchanged":True,"elapsed_seconds":round(elapsed,3),"authority":"none",
                "model_autonomy_claimed":False,"production_default":False}


if __name__=="__main__":
    print(json.dumps(run(),indent=2),flush=True)
