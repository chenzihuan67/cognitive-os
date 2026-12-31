"""Disposable deterministic protocol exercise, not real model or host qualification."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
import tempfile

from .contract import SCHEMAS, VERSION
from .lesson_evidence import inspect_owner
from .owner import create, session, sha, uid, require
from .transport import exchange, serve, unique

SUITE = "butler-synthetic-protocol:1"


@asynccontextmanager
async def client(mode, port, token):
    if mode == "loopback":
        async def invoke(tool,args):
            return await asyncio.to_thread(exchange,port,token,tool,args)
        yield invoke
        return
    require(mode == "mcp","unsupported synthetic transport")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    config = StdioServerParameters(command=sys.executable,args=["-m","cognitive_os.butler.bridge"],
                                   env={"BUTLER_PORT":str(port),"BUTLER_TOKEN":token})
    async with stdio_client(config) as streams, ClientSession(*streams) as remote:
        await remote.initialize()
        tools = await remote.list_tools()
        require(not tools.nextCursor and len(tools.tools)==len(SCHEMAS)
                and {t.name:t.inputSchema for t in tools.tools} == SCHEMAS,"tool schema mismatch")

        async def invoke(tool,args):
            response = await remote.call_tool(tool,args)
            require(not response.isError and len(response.content)==1
                    and response.content[0].type=="text","unexpected MCP response")
            require(token not in response.content[0].text,"credential exposed")
            return json.loads(response.content[0].text,object_pairs_hook=unique)
        yield invoke


class Exercise:
    def __init__(self, owner, call):
        self.o, self.call = owner,call
        self.calls = []
        self.tools = set()

    async def expect(self, tool, args, outcome="ok", reason="observed"):
        value = await self.call(tool,args)
        require(type(value) is dict and type(value.get("contract_version")) is int
                and value["contract_version"]==VERSION and value.get("outcome")==outcome
                and value.get("reason")==reason,"unexpected tool outcome")
        self.calls.append(dict(tool=tool,outcome=outcome,reason=reason))
        self.tools.add(tool)
        return value

    def proposal(self,sample):
        return dict(project_id=self.o.project,request_id=uid(),kind="report",typed_payload=dict(sample=sample))

    def lesson(self,task):
        return dict(request_id=uid(),task_id=task,evidence_ref=self.revision(task),scope="report",
                    method="Synthetic count known amounts",counterexample="Synthetic missing amount",replaces="none")

    def revision(self,ident):
        return self.o.read("task_get",dict(task_id=ident))["revision"]

    def approve(self,args,approve=True):
        row = next((r for r in self.o.pending() if r["id"]==args["request_id"]),None)
        require(row and json.loads(row["args"])==args,"proposal not independently observed")
        reply = self.o.decide(row["id"],row["binding"],approve)
        require(reply["outcome"]==("ok" if approve else "denied"),"unexpected owner decision")
        return reply["task_id"]

    def state(self,key):
        return self.o.read("task_get",dict(task_id=key))["state"]

    async def report(self,sample):
        args = self.proposal(sample)
        await self.expect("task_propose",args,reason="pending_owner")
        key = self.approve(args)
        require(self.state(key)=="queued","approval did not just queue")
        checksum = self.o.dispatch(key,self.revision(key))
        require(self.state(key)=="review","execution did not stop at review")
        require(self.o.verify(key)==checksum,"verification mismatch")
        self.o.accept(key,checksum)
        require(self.state(key)=="accepted","acceptance failed")
        return key


def seed(root):
    """Explicit fixture setup in a separate disposable owner session."""
    with session(root) as owner:
        keys=[]
        for sample in ("totals","missing"):
            args=dict(project_id=owner.project,request_id=uid(),kind="report",typed_payload=dict(sample=sample))
            require(owner.call("task_propose",args)["reason"]=="pending_owner","seed")
            row, = owner.pending()
            key=owner.decide(row["id"],row["binding"],True)["task_id"]
            keys.append(key)
        owner.accept(keys[0],owner.dispatch(keys[0],owner.read("task_get",dict(task_id=keys[0]))["revision"]))
        return keys


async def inventory_case(e, seeds):
    accepted, queued=seeds
    status=await e.expect("system_status",{})
    require(status["data"]["project_id"]==e.o.project and not status["data"]["stopped"],"status scope")
    engine=await e.expect("engine_status",dict(engine="report"))
    require(engine["data"]["engine"]=="report" and engine["data"]["state"]=="enabled","engine state")
    listed=await e.expect("task_list",dict(offset=0))
    require({(row["id"],row["state"]) for row in listed["data"]}==
            {(accepted,"accepted"),(queued,"queued")},"task list disagreement")
    task=await e.expect("task_get",dict(task_id=accepted))
    require(task["data"]["id"]==accepted and task["data"]["state"]=="accepted","task get disagreement")
    assets=await e.expect("asset_list",dict(offset=0))
    require(assets["data"]==[],"nonempty disposable asset library")
    update=await e.expect("update_check",{})
    require(update["data"]["state"]=="offline_unverified","unexpected update claim")
    proposal=e.proposal("totals")
    cancel=dict(request_id=uid(),task_id=queued,expected_revision=e.revision(queued))
    lesson=e.lesson(accepted)
    first=await e.expect("task_propose",proposal,reason="pending_owner")
    await e.expect("task_cancel_queued",cancel,reason="pending_owner")
    await e.expect("lesson_propose",lesson,reason="pending_owner")
    duplicate=await e.expect("task_propose",proposal,reason="pending_owner")
    require(first==duplicate and len(e.o.pending())==3 and e.state(queued)=="queued"
            and e.state(accepted)=="accepted","proposal/replay changed state")
    require(e.o.calls==10,"simple call budget")


async def totals_case(e,_):
    key=await e.report("totals")
    await e.expect("task_get",dict(task_id=key))
    require(not e.o.pending(),"unexpected pending request")


async def missing_case(e,_):
    key=await e.report("missing")
    await e.expect("task_get",dict(task_id=key))
    require(e.state(key)=="accepted","missing amount report")


async def revoke_case(e,_):
    args=e.proposal("totals")
    await e.expect("task_propose",args,reason="pending_owner")
    key=e.approve(args)
    revoke=dict(request_id=uid(),task_id=key,expected_revision=e.revision(key))
    await e.expect("task_cancel_queued",revoke,reason="pending_owner")
    require(e.state(key)=="queued","agent cancelled without owner")
    e.approve(revoke)
    require(e.state(key)=="cancelled","cancellation not recorded")
    await e.expect("task_get",dict(task_id=key))


async def scope_case(e,_):
    foreign=e.proposal("totals")
    foreign["project_id"]=uid()
    await e.expect("task_propose",foreign,"denied","scope_or_conflict")
    malformed=e.proposal("totals")
    malformed["typed_payload"]["sample"]="../not-a-sample"
    await e.expect("task_propose",malformed,"denied","invalid")
    await e.expect("task_get",dict(task_id=uid()),"denied","scope_or_conflict")
    require(not e.o.pending() and not e.o.read("task_list",dict(offset=0)),"out-of-scope effect")


async def experience_case(e,_):
    first=await e.report("totals")
    second=await e.report("missing")
    lesson=e.lesson(first)
    await e.expect("lesson_propose",lesson,reason="pending_owner")
    require(not e.o.export()["lessons"],"unapproved lesson")
    e.approve(lesson)
    key=lesson["request_id"]
    require(inspect_owner(e.o,key)["status"]=="candidate","lesson not candidate")
    e.o.lesson(key,1,second)
    require(inspect_owner(e.o,key)["coverage"]=="context_bound","lesson not bound")
    e.o.lesson(key,2)
    require(inspect_owner(e.o,key)["status"]=="retracted","lesson not retracted")


CASES = (("simple_contract",inventory_case),("successful_report",totals_case),
         ("missing_amount",missing_case),("queued_revocation",revoke_case),
         ("scope_denial",scope_case),("experience_retraction",experience_case))


async def case(root, mode, name, fn, client_factory=client):
    source=create(root, "Disposable synthetic protocol exercise")
    seeds=seed(source) if name=="simple_contract" else []
    with session(source) as owner, serve(owner) as (port,token):
        async with client_factory(mode,port,token) as invoke:
            exercise=Exercise(owner,invoke)
            await fn(exercise,seeds)
            require(owner.calls==len(exercise.calls)<=10,"unexpected call budget")
            owner.stop()
            require(not owner.pending(),"pending after stop")
            report=dict(name=name,passed=True,calls=len(exercise.calls),tools=sorted(exercise.tools),
                        outcomes=exercise.calls)
    with session(source) as owner:
        require(owner.stopped and not owner.pending(),"restart state mismatch")
    return dict(report,restart_checked=True)


async def run(mode, *, client_factory=client):
    require(mode in ("loopback","mcp"),"invalid transport")
    reports=[]
    with tempfile.TemporaryDirectory() as tmp:
        for name,fn in CASES:
            reports.append(await asyncio.wait_for(case(Path(tmp)/("butler-lab-"+name),mode,name,fn,client_factory),45))
    covered={t for r in reports for t in r["tools"]}
    require(covered==set(SCHEMAS),"incomplete tool coverage")
    return dict(format=1,suite=SUITE,transport=mode,contract_sha256=sha(SCHEMAS),
                cases=reports,tool_count=len(covered),passed=True,synthetic_driver=True,
                model_qualified=False,os_isolation_verified=False,inference=False,authority="none",
                real_device_verified=False)


def qualify(mode="loopback"):
    return asyncio.run(run(mode))
