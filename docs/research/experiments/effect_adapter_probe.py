"""Actual hard exits across independent SQLite services and loopback RPC."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from time import monotonic

from cognitive_os import effect_adapter as effect, task_agent as task
from cognitive_os.butler import transport
from cognitive_os.vault_candidate import Vault, hashfile
from .task_agent_probe import setup


def child(mode):
    cfg=json.load(sys.stdin)
    root=Path(cfg["root"])
    original=transport.exchange
    def interrupted(*args):
        if mode=="before":
            os._exit(86)
        result=original(*args)
        if mode=="after_remote":
            assert result["outcome"] in ("applied","revoked")
            os._exit(87)
        return result
    transport.exchange=interrupted
    result=effect.dispatch(root,cfg["key"],bytes.fromhex(cfg["secret"]),cfg["port"],cfg["token"])
    if mode=="after_local":
        assert result["phase"]=="revoked"
        os._exit(88)
    raise AssertionError("hard exit not reached")


def probe():
    started=monotonic()
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory)/"butler-files-lab-remote-recovery"
        secret=secrets.token_bytes(32)
        receiver=effect.Receiver.create(Path(directory)/"butler-remote-lab-recovery",secret)
        occurrence=setup(root)
        (root/"owner.toml").write_text('subject="public fixture"\ngoal="effect recovery"\nhubs=[]\nexecutors=["'+
                                      effect.PUBLISH+'","'+effect.REVOKE+'"]\n',encoding="utf8")
        effect.initialize(root,secret,receiver.service)
        plan=task.create(root,[occurrence],[{"id":"s","kind":"table","depends":[],"args":{
            "tables":[{"file":"f1","sheet":None}],"key_column":"item","key":"ORCHID","value_column":"amount"}}])
        anchor=plan["plan_sha256"]
        task.advance(root,plan["id"],anchor)
        proposal=effect.prepare(root,plan["id"],anchor,receiver.service)
        key=proposal["key"]
        original_vault=hashfile(root/"vault"/"vault.db")
        exits=[]
        def kill(mode,code,k,port,token):
            result=subprocess.run([sys.executable,"-m","docs.research.experiments.effect_adapter_probe",mode],input=json.dumps({
                "root":str(root),"key":k,"secret":secret.hex(),"port":port,"token":token}),
                text=True,capture_output=True,timeout=60)
            assert result.returncode==code,(result.returncode,result.stderr[-1000:])
            exits.append(code)
        with transport.serve(receiver) as (port,token):
            effect.approve(root,key,proposal["binding"],secret)
            kill("before",86,key,port,token)
            assert effect.observe(root,key)["phase"]=="inflight"
            assert receiver.audit()["receipts"]==0
            assert effect.reconcile(root,key,secret,port,token)["phase"]=="absent"
            effect.approve(root,key,proposal["binding"],secret)
            kill("after_remote",87,key,port,token)
            assert effect.observe(root,key)["phase"]=="inflight"
            assert receiver.audit()=={"reports":1,"published":1,"revoked":0,"receipts":1}
        # Restart broker and reopen database, while preserving receiver identity.
        receiver=effect.Receiver(receiver.root,secret)
        with transport.serve(receiver) as (port,token):
            assert effect.reconcile(root,key,secret,port,token)["phase"]=="applied"
            assert effect.dispatch(root,key,secret,port,token)["attempts"]==2
            assert hashfile(root/"vault"/"vault.db")==original_vault
            with closing(Vault(root/"vault")) as vault:
                vault.withdraw("public")
            rev=effect.prepare_revoke(root,key,secret)
            effect.approve(root,rev["key"],rev["binding"],secret)
            kill("after_local",88,rev["key"],port,token)
            assert effect.dispatch(root,rev["key"],secret,port,token)["phase"]=="revoked"
            audit=receiver.audit()
            assert audit=={"reports":1,"published":0,"revoked":1,"receipts":2}
        return {"schema":"synthetic-effect-recovery:1","scope":"public synthetic loopback; no real provider",
                "hard_exit_codes":exits,"receiver_restart":True,"before_send_lookup":"absent",
                "lost_receipt_lookup":"applied","publication_transmissions":2,
                "duplicate_committed_publications":0,"separate_explicit_compensation":True,
                "original_vault_unchanged_before_withdrawal":True,"final_receiver":audit,
                "elapsed_seconds":round(monotonic()-started,3),"python":sys.version.split()[0]}

if __name__=="__main__":
    if len(sys.argv)==2:
        child(sys.argv[1])
    else:
        print(json.dumps(probe(),sort_keys=True))
