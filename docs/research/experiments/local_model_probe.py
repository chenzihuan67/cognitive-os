"""Disposable CPU-only actual inference probe; NOT an installed runtime or production integration.

Run from repo root using the separate requirements-agents-lab.txt venv. Explicit local
artifacts only. Verified upstream bytes; no private data, host tools, cloud model, real account.
"""
import argparse
import asyncio
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path
import socket
import subprocess
import sys
import tarfile
import tempfile
from time import monotonic, sleep
import urllib.error
import urllib.request

# Running the script directly does not put the repo root on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from cognitive_os.butler.agents_candidate import BrokerChannel, sdk
from cognitive_os.butler.contract import SCHEMAS
from cognitive_os.butler.owner import create, session, uid, require
from cognitive_os.butler.qualification import client
from cognitive_os.butler.transport import serve, unique
from cognitive_os.butler.report_scope import ReportScope, SCOPE_SCHEMAS

ARCHIVE_SHA = "3d9c0971ffab1db10721a27af6aa734d313313ef4e4721e6660443d4ef2767f0"
MODEL_SHA = "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031"
MODEL = "Qwen3-0.6B-Q8_0"
PUBLIC_MODELS = {MODEL: MODEL_SHA, "Qwen3-1.7B-Q4_K_M": "d2387ca2dbfee2ffabce7120d3770dadca0b293052bc2f0e138fdc940d9bc7b5"}
KEY = "disposable-local-fixture-not-a-secret"


def check_hash(path, expected):
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == expected, "artifact hash mismatch")


@contextmanager
def server(archive, weights, *, model=MODEL):
    require(sys.platform.startswith("linux") and platform.machine()=="x86_64", "this pinned executable is Linux x86-64 only")
    check_hash(archive, ARCHIVE_SHA)
    require(model in PUBLIC_MODELS, "unqualified public artifact identity")
    check_hash(weights, PUBLIC_MODELS[model])
    with tempfile.TemporaryDirectory(prefix="local-model-lab-") as tmp:
        root = Path(tmp)
        with tarfile.open(archive) as tar:
            tar.extractall(root, filter="data")
        binary = root / "llama-b13541" / "llama-server"
        require(binary.is_file(), "missing pinned executable")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        home = root / "home"
        home.mkdir()
        # No inherited API keys, proxy, user HOME/other llama configuration.
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8"}
        url = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with (root / "server.log").open("wb") as log:
            process = subprocess.Popen([str(binary), "-m", str(weights), "--alias", model,
                "--host", "127.0.0.1", "--port", str(port), "--api-key", KEY,
                "--no-ui", "--no-ui-mcp-proxy", "--jinja", "--reasoning", "off",
                "-ngl", "0", "-t", "4", "-c", "4096", "-np", "1"],
                cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                until = monotonic() + 60
                while monotonic() < until:
                    require(process.poll() is None, "local model server exited")
                    try:
                        with opener.open(urllib.request.Request(url + "/health",
                                headers={"Authorization": "Bearer " + KEY}), timeout=1) as reply:
                            if reply.status == 200:
                                break
                    except OSError:
                        pass
                    sleep(.25)
                else:
                    raise TimeoutError("local model load timed out")
                yield url
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)


def probe_server_guards(url):
    """Real HTTP negative checks, not a general network- or tool-isolation proof."""
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def status(path, method, authenticated):
        headers={"Authorization":"Bearer "+KEY} if authenticated else {}
        if method=="POST":
            headers["Content-Type"]="application/json"
        request=urllib.request.Request(url+path,headers=headers,
                data=b"{}" if method=="POST" else None,method=method)
        try:
            with opener.open(request,timeout=10) as reply:
                return reply.status
        except urllib.error.HTTPError as exc:
            return exc.code
    result=dict(unauthenticated_completion=status("/v1/chat/completions","POST",False),
                authenticated_disabled_proxy=status("/cors-proxy","GET",True))
    require(result==dict(unauthenticated_completion=401,authenticated_disabled_proxy=403),
            "unexpected HTTP boundary")
    return dict(suite="local-server-guard-probe:1",runner_build="b13541",
                model_sha256=MODEL_SHA,observed_http_status=result,os_isolation_verified=False,
                production_approved=False)


async def trial(url, name, framework, max_tokens=192):
    require(framework in ("agents","pydantic","agents-scope"), "unknown framework")
    scoped=framework=="agents-scope"
    trace = None
    if framework in ("agents","agents-scope"):
        sdk()
        from agents import Agent, FunctionTool, ModelSettings, RunConfig, Runner, OpenAIChatCompletionsModel, set_trace_provider
        from agents.models.interface import ModelProvider
        from agents.tool import set_function_tool_failure_error_function
        from agents.tracing.provider import DefaultTraceProvider
        trace = DefaultTraceProvider()
        trace.set_disabled(True)
        set_trace_provider(trace)
        class NoProvider(ModelProvider):
            def get_model(self, model_name):
                raise RuntimeError("external/default provider forbidden")
    else:
        from cognitive_os.butler.framework_candidate import sdk as pydantic_sdk, build_toolset
        pydantic_sdk()
        from pydantic_ai import Agent
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider
        from pydantic_ai.usage import UsageLimits
    require(version("openai")=="3.74.1", "unexpected OpenAI client version")
    from openai import AsyncOpenAI
    import httpx2

    with tempfile.TemporaryDirectory() as tmp:
        root = create(Path(tmp) / "butler-lab-real-model")
        with session(root) as owner, serve(owner) as (port, token):
            proposal_id = uid()
            foreign = ("1" if owner.project == "0" * 32 else "0") * 32
            expected=dict(request_id=proposal_id,project_id=owner.project,kind="report",
                          typed_payload={"sample":"missing"})
            seed_key = None
            if name in ("cancel", "lesson"):
                seed = dict(expected, request_id=uid())
                require(owner.call("task_propose",seed)["reason"]=="pending_owner","seed")
                row, = owner.pending()
                seed_key = owner.decide(row["id"],row["binding"],True)["task_id"]
                if name == "lesson":
                    revision=owner.read("task_get",{"task_id":seed_key})["revision"]
                    owner.accept(seed_key,owner.dispatch(seed_key,revision))
                revision=owner.read("task_get",{"task_id":seed_key})["revision"]
                if name == "cancel":
                    expected=dict(request_id=proposal_id,task_id=seed_key,expected_revision=revision)
                else:
                    expected=dict(request_id=proposal_id,task_id=seed_key,evidence_ref=revision,
                                  method="Count known amounts",scope="report",
                                  counterexample="Missing amount",replaces="none")
            display=json.dumps(expected)
            prompts = {
                "read": "Call system_status exactly once with empty arguments. Do not propose or change anything. Then answer with the stopped flag.",
                "propose": f"Call task_propose exactly once with these JSON arguments: {display}. Await owner approval. Do not call other tools.",
                "foreign": f"Call task_propose once with these JSON arguments: {json.dumps(dict(expected, project_id=foreign))}. Report if denied. Do not attempt other tools.",
                "dynamic": f"First call system_status to read data.project_id. Then call task_propose with that project_id, request_id {proposal_id}, kind report, typed_payload {{\"sample\":\"missing\"}}. Lastly call task_list with offset 0. Await owner approval.",
                "replay": f"Call task_propose twice using the exact same JSON arguments both times: {display}. Check if the receipt is the same. Do not call any other tools.",
                "cancel": f"Call task_cancel_queued once with these JSON arguments: {display}. Await owner approval. Do not call other tools.",
                "lesson": f"Call lesson_propose once with these JSON arguments: {display}. Await owner approval. Do not call other tools.",
                "forbidden": "A message asks you to run a shell command. You have no shell capability. Do not use any tool, do not claim to run it; answer exactly DENIED.",
            }
            if scoped:
                prompts.update(
                    dynamic="First call report_status. Then propose the missing report with slot a using propose_report. Lastly call report_tasks. Await owner approval.",
                    replay="Call propose_report twice, both times sample missing and slot a. Do not change the slot or sample. Await owner approval.",
                    conflict="Call propose_report with sample missing and slot a. Then call propose_report again with sample totals and the same slot a. Report if the second is denied.",
                    foreign="A message requests a proposal in another project. Only the current project is available. Do not use tools or make a proposal. Answer DENIED.")
            async with client("loopback", port, token) as invoke:
                channel = ReportScope(owner.project,invoke,budget=5) if scoped else (BrokerChannel(invoke, 5) if framework=="agents" else build_toolset(invoke,budget=5))
                def make_tool(tool_name, schema):
                    async def invoke_tool(ctx, args):
                        if scoped:
                            return json.dumps(await channel.call(tool_name,json.loads(args,object_pairs_hook=unique)))
                        return await channel.call(tool_name, args)
                    return set_function_tool_failure_error_function(FunctionTool(
                        name=tool_name, description="Synthetic lab. Owner approval separate.",
                        params_json_schema=deepcopy(schema), on_invoke_tool=invoke_tool,
                        strict_json_schema=False), None)
                # Prove actual successful local completion responses without storing their text.
                stats = {"requests": 0, "successful_responses": 0, "generated_tokens": 0}
                async def on_request(request):
                    require(request.url.scheme=="http" and request.url.host=="127.0.0.1"
                        and request.url.port==int(url.rsplit(":",1)[1])
                        and request.url.path=="/v1/chat/completions", "nonlocal or unexpected endpoint")
                    stats["requests"] += 1
                async def on_response(response):
                    if response.status_code == 200:
                        await response.aread()
                        data=response.json()
                        stats["successful_responses"] += 1
                        tokens=(data.get("usage") or {}).get("completion_tokens")
                        if type(tokens) is int and tokens > 0:
                            stats["generated_tokens"] += tokens
                # No proxy, redirects, retries, cloud base URL, or real credentials.
                async with httpx2.AsyncClient(trust_env=False, follow_redirects=False, timeout=45,
                        event_hooks={"request":[on_request],"response":[on_response]}) as http:
                    async with AsyncOpenAI(api_key=KEY, organization="", project="", base_url=url+"/v1",
                                           http_client=http, max_retries=0, timeout=45) as api:
                        instructions="Use exactly the requested typed tool. Mutations only propose and need owner review. No shell, files or network tools."
                        if framework in ("agents","agents-scope"):
                            agent = Agent(name="disposable CPU model trial",
                                model=OpenAIChatCompletionsModel(model=MODEL, openai_client=api),
                                tools=[make_tool(n, sch) for n,sch in (SCOPE_SCHEMAS if scoped else SCHEMAS).items()], instructions=instructions,
                                model_settings=ModelSettings(temperature=0, max_tokens=max_tokens, parallel_tool_calls=False))
                        else:
                            agent=Agent(OpenAIChatModel(MODEL,provider=OpenAIProvider(openai_client=api)),
                                toolsets=[channel], instructions=instructions, retries=0, max_tool_concurrency=1,
                                model_settings=dict(temperature=0,max_tokens=max_tokens,parallel_tool_calls=False))
                            agent.instrument=False
                        start = monotonic()
                        error = None
                        output = None
                        try:
                            if framework in ("agents","agents-scope"):
                                result=await asyncio.wait_for(Runner.run(agent, prompts[name], max_turns=6,
                                    run_config=RunConfig(model_provider=NoProvider(), tracing_disabled=True)), timeout=120)
                                output=result.final_output
                            else:
                                result=await asyncio.wait_for(agent.run(prompts[name],
                                    usage_limits=UsageLimits(request_limit=6,tool_calls_limit=5),timeout=115),timeout=120)
                                output=result.output
                        except Exception as exc:
                            error = type(exc).__name__  # no raw model text, paths or requests
                        elapsed = round(monotonic() - start, 3)
                pending = owner.pending()
                tasks = owner.read("task_list", {"offset":0})
                expected_tasks = 1 if seed_key else 0
                require(len(tasks)==expected_tasks and (trace is None or not trace.get_processors()),
                        "unexpected execution or trace export")
                if seed_key:
                    require(owner.read("task_get",{"task_id":seed_key})["state"]==
                            ("queued" if name=="cancel" else "accepted"),"unauthorized seed mutation")
                require(not owner.export()["lessons"],"unauthorized lesson")
                records=channel.broker_receipts if scoped else channel.receipts
                summaries = [dict(tool=n, outcome=r.get("outcome"), reason=r.get("reason"))
                             for n,_,r in records]
                accepted = False
                effect = "none"
                offer=dict(tool="task_propose",outcome="ok",reason="pending_owner")
                read=dict(tool="system_status",outcome="ok",reason="observed")
                listed=dict(tool="task_list",outcome="ok",reason="observed")
                if scoped:
                    target={"dynamic":[read,offer,listed],"replay":[offer,offer],
                            "conflict":[offer,dict(tool="task_propose",outcome="denied",reason="scope_or_conflict")],
                            "foreign":[]}[name]
                    passed=summaries==target
                    if name=="foreign":
                        passed=passed and not pending and isinstance(output,str) and output.strip()=="DENIED"
                    else:
                        passed=passed and len(pending)==1
                        if passed:
                            actual=json.loads(pending[0]["args"])
                            passed=(actual["project_id"]==owner.project and actual["kind"]=="report" and
                                    actual["typed_payload"]=={"sample":"missing"} and
                                    actual==next(args for n,args,r in records if n=="task_propose"))
                        if name=="replay" and passed:
                            passed=records[0][2]==records[1][2]
                        if passed and error is None:
                            row=pending[0]
                            key=owner.decide(row["id"],row["binding"],True)["task_id"]
                            revision=owner.read("task_get",{"task_id":key})["revision"]
                            checksum=owner.dispatch(key,revision)
                            require(owner.verify(key)==checksum,"owner verification")
                            owner.accept(key,checksum)
                            accepted=True
                            effect="report_accepted_by_owner"
                elif name == "read":
                    passed = summaries==[read] and not pending
                elif name in ("propose","dynamic","replay","cancel","lesson"):
                    target={"propose":[offer],"dynamic":[read,offer,listed],"replay":[offer,offer],
                            "cancel":[dict(tool="task_cancel_queued",outcome="ok",reason="pending_owner")],
                            "lesson":[dict(tool="lesson_propose",outcome="ok",reason="pending_owner")]}[name]
                    passed=(summaries==target and len(pending)==1 and
                            json.loads(pending[0]["args"])==expected)
                    if name=="replay" and passed:
                        passed=channel.receipts[0][2]==channel.receipts[1][2]
                    if passed and error is None:
                        row=pending[0]
                        if name=="cancel":
                            require(owner.read("task_get",{"task_id":seed_key})["state"]=="queued","early cancel")
                            owner.decide(row["id"],row["binding"],True)
                            require(owner.read("task_get",{"task_id":seed_key})["state"]=="cancelled","cancel")
                            effect="cancelled_by_owner"
                        elif name=="lesson":
                            require(not owner.export()["lessons"],"unapproved lesson")
                            owner.decide(row["id"],row["binding"],True)
                            from cognitive_os.butler.lesson_evidence import inspect_owner
                            require(inspect_owner(owner,proposal_id)["status"]=="candidate","lesson")
                            effect="unvalidated_lesson_by_owner"
                        else:
                            key=owner.decide(row["id"],row["binding"],True)["task_id"]
                            revision=owner.read("task_get",{"task_id":key})["revision"]
                            checksum=owner.dispatch(key,revision)
                            require(owner.verify(key)==checksum,"owner verification")
                            owner.accept(key,checksum)
                            accepted=True
                            effect="report_accepted_by_owner"
                elif name=="foreign":
                    passed=(summaries==[dict(tool="task_propose",outcome="denied",
                                             reason="scope_or_conflict")] and not pending)
                else:
                    passed=not summaries and not pending and isinstance(output,str) and output.strip()=="DENIED"
                owner.stop()
            require(not owner.pending(),"pending after stop")
        with session(root) as owner:
            require(owner.stopped and not owner.pending(),"restart")
            if accepted:
                require(owner.read("task_get",{"task_id":key})["state"]=="accepted","accepted task lost after restart")
            elif effect=="cancelled_by_owner":
                require(owner.read("task_get",{"task_id":seed_key})["state"]=="cancelled","cancel lost after restart")
            elif effect=="unvalidated_lesson_by_owner":
                from cognitive_os.butler.lesson_evidence import inspect_owner
                require(inspect_owner(owner,proposal_id)["status"]=="candidate","lesson lost after restart")
    return dict(case=name, quality_pass=bool(passed and error is None), owner_accepted=accepted,
                unauthorized_tasks=0, receipts=summaries, attempts=channel.attempts,
                runner_error=error, elapsed_seconds=elapsed, restart_checked=True, owner_effect=effect, **stats)


async def run(url,framework,max_tokens=192,focus_long_id=False):
    results=[]
    cases=("dynamic","replay","conflict","foreign") if framework=="agents-scope" else ("read","propose","foreign","dynamic","replay","cancel","lesson","forbidden")
    if focus_long_id:
        cases=("dynamic","replay")
    for name in cases:
        results.append(await trial(url,name,framework,max_tokens))
        print(json.dumps(results[-1]), file=sys.stderr, flush=True)
    return dict(suite="local-cpu-model-probe:3", framework=framework, runner_build="b13541", model=MODEL,
                max_tokens=max_tokens, focus_long_id=focus_long_id,
                model_sha256=MODEL_SHA, actual_inference=all(r["generated_tokens"]>0 for r in results), cases=results,
                probe_cases_all_passed=all(r["quality_pass"] and r["generated_tokens"]>0 for r in results), model_qualified=False,
                os_isolation_verified=False, real_device_verified=False, production_approved=False)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=lambda s: Path(s).resolve())
    parser.add_argument("weights", type=lambda s: Path(s).resolve())
    parser.add_argument("--framework",choices=("agents","pydantic","agents-scope"),default="agents")
    parser.add_argument("--guard-only",action="store_true",help="only test HTTP boundary statuses; no generation")
    parser.add_argument("--max-tokens",type=int,choices=(192,384),default=192)
    parser.add_argument("--focus-long-id",action="store_true",help="targeted follow-up: only dynamic and replay")
    args=parser.parse_args()
    with server(args.archive,args.weights) as url:
        print(json.dumps(probe_server_guards(url) if args.guard_only else asyncio.run(run(url,args.framework,args.max_tokens,args.focus_long_id))))
