"""Actual process-restart and hard-exit qualification; disposable synthetic file lab only."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from cognitive_os import file_cli
from cognitive_os.vault_candidate import hashfile

CRASH="""import os,sys
from cognitive_os import file_workflow as wf
from cognitive_os.file_retrieval import FileRetrieval
wf.block_parent_network()
original=FileRetrieval.search
def crash(self,query):
    result=original(self,query)
    if query=='ALMOND':
        os._exit(77)
    return result
FileRetrieval.search=crash
wf.advance(sys.argv[1],sys.argv[2],sys.argv[3])
"""


def probe():
    with tempfile.TemporaryDirectory(prefix="workflow-qualification-") as tmp:
        root=Path(tmp)/"butler-files-lab-qualified"
        file_cli.create(root)
        (root/"inbox"/"note.txt").write_text("CANARY-NOT-CHECKPOINTED Cedar\nPine\n",encoding="utf8")
        (root/"inbox"/"table.csv").write_text("item,amount\nALMOND,29\n",encoding="utf8")
        rows=file_cli.ingest(root,"b")["files"]
        before=hashfile(root/"vault"/"vault.db")
        base=[sys.executable,"-m","cognitive_os.file_workflow"]
        children=[]

        def call(command,expected=0):
            process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                output,_=process.communicate(timeout=45)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
            children.append(process.pid)
            if process.returncode!=expected:
                raise RuntimeError(f"unexpected child exit: {process.returncode}")
            return json.loads(output) if expected==0 else None

        plan=call(base+["plan",str(root),"--select",rows[0]["occurrence"],"--select",rows[1]["occurrence"],
                        "--query","Cedar","--query","ALMOND","--query","Pine"])
        args=[str(root),plan["plan_id"],plan["plan_sha256"]]
        first=call(base+["run",*args,"--step"])
        assert first["completed_queries"]==1 and first["phase"]=="collecting"
        call([sys.executable,"-c",CRASH,*args],expected=77)
        recovered=call(base+["status",*args])
        assert recovered["completed_queries"]==1 and recovered["evidence_sha256"]==first["evidence_sha256"]
        pending=call(base+["run",*args])
        assert pending["phase"]=="awaiting_owner" and pending["completed_queries"]==3
        evidence=call(base+["evidence",*args])
        assert evidence["evidence"][1]["hits"][0]["excerpt"]=='["ALMOND", "29"]'
        call(base+["review",*args,"0"*64,"reviewed"],expected=1)
        terminal=call(base+["review",*args,pending["review_binding"],"reviewed"])
        assert terminal["phase"]=="reviewed" and terminal["authority"]=="none"
        call(base+["review",*args,pending["review_binding"],"reviewed"],expected=1)
        assert hashfile(root/"vault"/"vault.db")==before
        checkpoint=root/"workflows"/plan["plan_id"]/"checkpoint.sqlite3"
        data=checkpoint.read_bytes()
        privacy=not any(token in data for token in (b"CANARY-NOT-CHECKPOINTED",b"ALMOND",b"Cedar",b"Pine"))
        assert privacy
        other=call(base+["plan",str(root),"--select",rows[0]["occurrence"],"--query","Cedar"])
        other_args=[str(root),other["plan_id"],other["plan_sha256"]]
        awaiting=call(base+["run",*other_args])
        assert awaiting["phase"]=="awaiting_owner"
        file_cli.withdraw(root,"b")
        call(base+["run",*other_args],expected=1)
        call(base+["review",*other_args,awaiting["review_binding"],"reviewed"],expected=1)
        return {"suite":"file-workflow-process-probe:1","synthetic":True,"separate_child_invocations":len(children),
                "distinct_processes_observed":len(set(children)),"graph_nodes_before_crash":1,
                "abrupt_exit_code":77,"recovered_cursor":recovered["completed_queries"],
                "final_query_count":terminal["completed_queries"],"reviewed":True,
                "wrong_binding_denied":True,"repeat_review_denied":True,
                "withdrawn_resume_and_review_denied":True,"vault_unchanged_before_withdrawal":True,
                "checkpoint_source_canaries_absent":privacy,"authority":"none",
                "inference":False,"os_isolation_verified":False,"production_approved":False}


if __name__=="__main__":
    print(json.dumps(probe()))
