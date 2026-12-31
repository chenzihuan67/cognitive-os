"""16 actual durable task/effect jobs, crash and fair restart, no auto approval."""
import json
import os
from pathlib import Path
from contextlib import closing
import secrets
import subprocess
import sys
import tempfile
from time import monotonic

from cognitive_os import effect_adapter as effect, effect_supervisor as supervisor, task_agent as task
from cognitive_os.butler import transport
from cognitive_os.vault_candidate import hashfile, Vault
from .task_agent_probe import setup


def child():
    data=json.load(sys.stdin)
    original=transport.exchange
    def stop(*args):
        result=original(*args)
        assert result["outcome"]=="applied"
        os._exit(89)
    transport.exchange=stop
    supervisor.pump(Path(data["root"]),data["anchor"],bytes.fromhex(data["secret"]),data["port"],data["token"])
    raise AssertionError("missing actual remote commit crash")


def run():
    started=monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)/"butler-files-lab-effect-scheduler"
        secret=secrets.token_bytes(32)
        remote=effect.Receiver.create(Path(tmp)/"butler-remote-lab-effect-scheduler",secret)
        occ=setup(root)
        (root/"owner.toml").write_text('subject="public fixture"\ngoal="fairness"\nhubs=[]\nexecutors=["'+
                                      effect.PUBLISH+'","'+effect.REVOKE+'"]\n',encoding="utf8")
        effect.initialize(root,secret,remote.service)
        baseline=hashfile(root/"vault"/"vault.db")
        proposals=[]
        for _ in range(16):
            p=task.create(root,[occ],[{"id":"s","kind":"table","depends":[],"args":{
                "tables":[{"file":"f1","sheet":None}],"key_column":"item","key":"ORCHID","value_column":"amount"}}])
            task.advance(root,p["id"],p["plan_sha256"])
            proposals.append(effect.prepare(root,p["id"],p["plan_sha256"],remote.service))
        keys=[p["key"] for p in proposals]
        anchor=supervisor.initialize(root,keys,secret)["supervisor_sha256"]
        def approve(i):
            p=proposals[i]
            effect.approve(root,p["key"],p["binding"],secret)
        for i in range(0,16,2):
            approve(i)
        with transport.serve(remote) as (port,token):
            proc=subprocess.run([sys.executable,"-m","docs.research.experiments.effect_supervisor_probe","child"],
                input=json.dumps({"root":str(root),"anchor":anchor,"secret":secret.hex(),"port":port,"token":token}),
                capture_output=True,text=True,timeout=60)
            assert proc.returncode==89,(proc.returncode,proc.stderr[-1000:])
            assert remote.audit()["receipts"]==1
            assert effect.observe(root,keys[0])["phase"]=="inflight"
        remote=effect.Receiver(remote.root,secret)
        with transport.serve(remote) as (port,token):
            first=supervisor.pump(root,anchor,secret,port,token,ticks=16,seconds=120)
            assert first["ticks"]==16
            assert [r["key"] for r in first["outcomes"]]==keys[1:]+keys[:1]
            assert first["outcomes"][-1]["action"]=="reconcile" and first["outcomes"][-1]["outcome"]=="applied"
            assert remote.audit()=={"reports":8,"published":8,"revoked":0,"receipts":8}
            assert all(effect.observe(root,keys[i])["phase"]=="pending" for i in range(1,16,2))
            idle=supervisor.pump(root,anchor,secret,port,token,ticks=32)
            assert idle["ticks"]==16 and all(i["action"] is None for i in idle["outcomes"])
            for i in range(1,16,2):
                approve(i)
            second=supervisor.pump(root,anchor,secret,port,token,ticks=16,seconds=120)
            assert second["ticks"]==16 and sum(r["action"]=="dispatch" for r in second["outcomes"])==8
            audit=remote.audit()
            assert audit=={"reports":16,"published":16,"revoked":0,"receipts":16}
            assert hashfile(root/"vault"/"vault.db")==baseline
            with closing(Vault(root/"vault")) as vault:
                vault.withdraw("public")
            withdrawn=hashfile(root/"vault"/"vault.db")
            compensations=[effect.prepare_revoke(root,k,secret) for k in keys]
            revoke_anchor=supervisor.reconfigure(root,anchor,[v["key"] for v in compensations],secret)["supervisor_sha256"]
            for v in compensations:
                effect.approve(root,v["key"],v["binding"],secret)
            reversed_run=supervisor.pump(root,revoke_anchor,secret,port,token,ticks=16,seconds=120)
            assert reversed_run["ticks"]==16 and all(i["outcome"]=="revoked" for i in reversed_run["outcomes"])
            final=remote.audit()
            assert final=={"reports":16,"published":0,"revoked":16,"receipts":32}
            assert hashfile(root/"vault"/"vault.db")==withdrawn
        return {"schema":"effect-supervisor-crash:1","scope":"public synthetic loopback",
                "task_jobs":16,"hard_exit":89,"receiver_restart":True,"fair_restart_visits":first["ticks"],
                "uncertain_read_only_recovery":1,"first_approved_effects":8,"unapproved_effects_untouched":8,
                "idle_round_visits":idle["ticks"],"idle_round_remote_calls":0,"second_explicit_approvals":8,
                "publication_receiver":audit,"final_receiver":final,"duplicate_committed_publications":0,"vault_unchanged_except_explicit_withdrawal":True,
                "explicit_compensation_batch":16,"supervisor_reconfigured":True,
                "elapsed_seconds":round(monotonic()-started,3),"python":sys.version.split()[0]}

if __name__=="__main__":
    if len(sys.argv)==2 and sys.argv[1]=="child":
        child()
    else:
        print(json.dumps(run(),sort_keys=True))
