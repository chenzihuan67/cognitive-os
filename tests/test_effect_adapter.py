import asyncio
from contextlib import closing
from importlib.util import find_spec
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cognitive_os import effect_adapter as e, task_agent as task
from cognitive_os.butler import transport
from cognitive_os.vault_candidate import Vault
from test_task_agent import HAS_GRAPH, setup, table


def policy(root, executors=(e.PUBLISH,e.REVOKE)):
    (root/"owner.toml").write_text('subject="synthetic"\ngoal="test"\nhubs=[]\nexecutors='+json.dumps(executors)+'\n',encoding="utf8")


def sample(service):
    return {"service":service,"report":"a"*64,"manifest":"b"*64,"task":"1"*32,
            "anchor":"c"*64,"lab":"d"*64,"policy":"e"*64,"operation":e.PUBLISH}


def grant(secret, body, expires=None):
    data={"body":body,"key":e.effect_key(body),"expires":expires if expires is not None else int(time.time())+120}
    return data|{"signature":e.sign(secret,"grant",data)}


class ReceiverTest(unittest.TestCase):
    def test_actual_separate_receiver_deduplicates_and_refuses_invalid_authority(self):
        with tempfile.TemporaryDirectory() as directory:
            key=secrets.token_bytes(32)
            receiver=e.Receiver.create(Path(directory)/"butler-remote-lab-test",key)
            body=sample(receiver.service)
            with transport.serve(receiver) as (port,token):
                def rpc(tool,args): return transport.exchange(port,token,tool,args)
                self.assertEqual(rpc("effect_apply",grant(secrets.token_bytes(32),body))["outcome"],"denied")
                self.assertEqual(rpc("effect_apply",grant(key,body,1))["outcome"],"not_permitted")
                self.assertEqual(rpc("effect_lookup",{"body":body,"key":e.effect_key(body)})["outcome"],"absent")
                self.assertEqual(rpc("effect_apply",grant(key,body|{"service":"0"*32}))["outcome"],"denied")
                self.assertEqual(receiver.audit()["reports"],0)
                answer=rpc("effect_apply",grant(key,body))
                self.assertEqual(e.verify_receipt(key,body,answer),"applied")
                self.assertEqual(rpc("effect_apply",grant(key,body,1)),answer)
                with self.assertRaises(ValueError): e.verify_receipt(key,body,answer|{"outcome":"revoked"})
                self.assertEqual(rpc("effect_apply",grant(key,body|{"policy":"f"*64}))["outcome"],"conflict")
                revoke=body|{"operation":e.REVOKE}
                self.assertEqual(rpc("effect_apply",grant(key,revoke))["outcome"],"revoked")
                self.assertEqual(rpc("effect_apply",grant(key,body)),answer)
            self.assertEqual(e.Receiver(receiver.root,key).audit(),{"reports":1,"published":0,"revoked":1,"receipts":3})
            with self.assertRaises(ValueError): e.Receiver(receiver.root,secrets.token_bytes(32))


@unittest.skipUnless(HAS_GRAPH,"optional actual LangGraph checkpoint")
class IntegratedEffectTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"butler-files-lab-effects"
        self.secret=secrets.token_bytes(32)
        self.receiver=e.Receiver.create(Path(tmp.name)/"butler-remote-lab-effects",self.secret)
        occ=setup(self.root)
        policy(self.root)
        e.initialize(self.root,self.secret,self.receiver.service)
        run=task.create(self.root,occ,[table("a","ORCHID")])
        self.handle=(run["id"],run["plan_sha256"])
        task.advance(self.root,*self.handle)
        self.broker=e.ModelBroker(self.root,[self.handle],self.receiver.service)
        self.p=e.prepare(self.root,*self.handle,self.receiver.service)
        self.key=self.p["key"]

    def approve(self,p=None,**kwargs):
        p=p or self.p
        return e.approve(self.root,p["key"],p["binding"],self.secret,**kwargs)

    def test_owner_gate_model_scope_and_compensation(self):
        self.assertEqual(self.broker.call("report_propose",{"handle":1})["phase"],"pending")
        for name,args in (("effect_apply",{}),("approve",{}),("report_propose",{"handle":2}),
                          ("report_propose",{"handle":1,"secret":"ignored"}),("report_effect_status",{"key":"0"*64})):
            self.assertEqual(self.broker.call(name,args)["outcome"],"denied")
        with self.assertRaises(ValueError): e.prepare(self.root,*self.handle,"wrong")
        with self.assertRaises(ValueError): e.approve(self.root,self.key,self.p["binding"],secrets.token_bytes(32))
        with transport.serve(self.receiver) as (port,token):
            with self.assertRaises(ValueError): e.dispatch(self.root,self.key,self.secret,port,token)
            self.approve()
            self.assertEqual(e.dispatch(self.root,self.key,self.secret,port,token)["phase"],"applied")
            self.assertEqual(e.dispatch(self.root,self.key,self.secret,port,token)["attempts"],1)
            with closing(Vault(self.root/"vault")) as vault: vault.withdraw("a")
            with self.assertRaises(ValueError): task.preview(self.root,*self.handle)
            revoke=e.prepare_revoke(self.root,self.key,self.secret)
            self.approve(revoke)
            self.assertEqual(e.dispatch(self.root,revoke["key"],self.secret,port,token)["phase"],"revoked")
        self.assertEqual(self.receiver.audit(),{"reports":1,"published":0,"revoked":1,"receipts":2})
        self.assertTrue(e.observe(self.root,self.key)["receipt_is_historical"])

    def test_expired_untransmitted_approval_has_explicit_refresh(self):
        now=int(time.time())
        with patch.object(e.time,"time",return_value=now-10):
            self.approve(ttl=1)
        with transport.serve(self.receiver) as (port,token):
            with self.assertRaises(ValueError): e.dispatch(self.root,self.key,self.secret,port,token)
            self.assertEqual(e.observe(self.root,self.key)["attempts"],0)
            self.approve()
            with self.assertRaises(ValueError): self.approve()
            self.assertEqual(e.dispatch(self.root,self.key,self.secret,port,token)["phase"],"applied")

    def test_changed_policy_prevents_approved_dispatch(self):
        self.approve()
        policy(self.root,(e.REVOKE,))
        with transport.serve(self.receiver) as (port,token):
            with self.assertRaises(ValueError): e.dispatch(self.root,self.key,self.secret,port,token)
        self.assertEqual(self.receiver.audit()["reports"],0)

    def test_before_send_failure_read_only_reconcile_and_reapproval(self):
        self.approve()
        with transport.serve(self.receiver) as (port,token):
            with patch.object(transport,"exchange",side_effect=OSError("not sent")):
                self.assertEqual(e.dispatch(self.root,self.key,self.secret,port,token)["phase"],"unknown")
            with self.assertRaises(ValueError): e.dispatch(self.root,self.key,self.secret,port,token)
            self.assertEqual(e.reconcile(self.root,self.key,self.secret,port,token)["phase"],"absent")
            with self.assertRaises(ValueError): e.dispatch(self.root,self.key,self.secret,port,token)
            self.approve()
            with patch.object(transport,"exchange",side_effect=OSError("not sent")):
                self.assertEqual(e.dispatch(self.root,self.key,self.secret,port,token)["phase"],"unknown")
            self.assertEqual(e.reconcile(self.root,self.key,self.secret,port,token)["phase"],"absent")
            with self.assertRaises(ValueError): self.approve()
        self.assertEqual(self.receiver.audit()["receipts"],0)

    def test_lost_receipt_wrong_identity_and_withdrawn_source(self):
        self.approve()
        actual=transport.exchange
        def lost(*args):
            answer=actual(*args)
            self.assertEqual(answer["outcome"],"applied")
            return answer|{"signature":"0"*64}
        with transport.serve(self.receiver) as (port,token):
            with patch.object(transport,"exchange",side_effect=lost):
                self.assertEqual(e.dispatch(self.root,self.key,self.secret,port,token)["phase"],"unknown")
            with self.assertRaises(ValueError): e.reconcile(self.root,self.key,secrets.token_bytes(32),port,token)
            with closing(Vault(self.root/"vault")) as vault: vault.withdraw("a")
            policy(self.root,(e.REVOKE,))
            self.assertEqual(e.reconcile(self.root,self.key,self.secret,port,token)["phase"],"applied")
        self.assertEqual(self.receiver.audit()["receipts"],1)

    @unittest.skipUnless(find_spec("mcp"),"optional MCP SDK")
    def test_real_mcp_subprocess_exposes_only_two_tools(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        async def go(port,token):
            params=StdioServerParameters(command=sys.executable,args=["-m","cognitive_os.butler.effect_bridge"],
                                         env=os.environ|{"BUTLER_PORT":str(port),"BUTLER_TOKEN":token})
            async with stdio_client(params) as (reader,writer),ClientSession(reader,writer) as session:
                await session.initialize()
                tools=await session.list_tools()
                self.assertEqual({tool.name for tool in tools.tools},set(e.MODEL_SCHEMAS))
                reply=await session.call_tool("report_propose",{"handle":1})
                self.assertEqual(json.loads(reply.content[0].text)["phase"],"pending")
                reply=await session.call_tool("effect_apply",{})
                self.assertTrue(reply.isError)
        with transport.serve(self.broker) as (port,token):
            asyncio.run(go(port,token))
        self.assertEqual(self.receiver.audit()["reports"],0)
