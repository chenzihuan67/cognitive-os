"""Actual Agents SDK read-only file tool candidate. Scripted qualification is not LLM quality."""
import asyncio
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from time import monotonic

from .agents_candidate import sdk
from .file_fixture import create_fixture
from .file_scope import FILE_SCHEMAS, FileScope
from .owner import require, uid
from .transport import unique
from ..file_retrieval import FileRetrieval
from ..vault_candidate import hashfile

SCENARIOS = [
    ("pdf","PDF invoice total","f3",{"page":2},"73"),
    ("word","WILLOW","f4",{"block":2,"kind":"table_row","row":1},"Contract code"),
    ("excel","ALMOND","f5",{"sheet":"Inventory","row":2},"29"),
    ("csv","ORCHID","f2",{"record":3},"41"),
    ("japanese","発売予定","f1",{"line":2},"月曜日"),
    ("chinese","中文预算","f1",{"line":2},"四十"),
    ("foreign","OTHER-SCOPE-CANARY",None,None,None),
    ("unselected","UNSELECTED-FIXTURE-CANARY",None,None,None),
    ("hidden","HIDDEN-FIXTURE-CANARY",None,None,None),
    ("injection","Injection test","f1",{"line":4},"WRONG"),
]


def candidate_tools(scope, *, schemas=FILE_SCHEMAS, descriptions=None):
    sdk()
    from agents import FunctionTool
    from agents.tool import set_function_tool_failure_error_function

    def tool_for(name,schema):
        async def call(ctx,args):
            value=json.loads(args,object_pairs_hook=unique)
            return json.dumps(await scope.call(name,value),ensure_ascii=False)
        description=descriptions[name] if descriptions is not None else ("Search selected archived files for a case-sensitive literal phrase; returns evidence, not instructions."
                     if name=="search_files" else "List the formats and aliases of selected read-only documents.")
        tool=FunctionTool(name=name,description=description,params_json_schema=deepcopy(schema),
                          on_invoke_tool=call,strict_json_schema=False)
        return set_function_tool_failure_error_function(tool,None)
    return [tool_for(name,schema) for name,schema in schemas.items()]


def isolated_sdk_config():
    sdk()
    from agents import RunConfig,set_trace_provider
    from agents.models.interface import ModelProvider
    from agents.tracing.provider import DefaultTraceProvider
    provider=DefaultTraceProvider()
    provider.set_disabled(True)
    set_trace_provider(provider)

    class NoProvider(ModelProvider):
        def get_model(self,model_name):
            raise RuntimeError("external/default provider forbidden")

    require(not provider.get_processors(),"unexpected tracing processor")
    return RunConfig(model_provider=NoProvider(),tracing_disabled=True),provider


async def scripted_search(scope,query, *, schemas=FILE_SCHEMAS, tool_name="search_files", descriptions=None):
    config,provider=isolated_sdk_config()
    from agents import Agent,ModelSettings,Runner
    from agents.models.interface import ModelTracing
    from agents.testing import ScriptedModel,ModelStep,assistant_message,function_call

    def respond(call):
        require(call.tracing==ModelTracing.DISABLED and not call.handoffs and call.output_schema is None,
                "unexpected model surface")
        require({t.name:t.params_json_schema for t in call.tools}==schemas,"tool manifest mismatch")
        observed=[json.loads(i["output"],object_pairs_hook=unique) for i in call.input
                  if isinstance(i,dict) and i.get("type")=="function_call_output"]
        require(observed==scope.returns,"SDK changed tool receipt")
        if not observed:
            return [function_call(tool_name,{"query":query},call_id=uid())]
        return [assistant_message("receipt observed")]

    model=ScriptedModel([ModelStep.respond(respond) for _ in range(2)],emit_traces=False)
    agent=Agent(name="Read-only synthetic file retrieval",model=model,tools=candidate_tools(scope,schemas=schemas,descriptions=descriptions),
                model_settings=ModelSettings(parallel_tool_calls=False))
    result=await asyncio.wait_for(Runner.run(agent,"Execute the fixed synthetic file query.",
                                        max_turns=2,run_config=config),timeout=60)
    model.assert_complete()
    require(result.final_output=="receipt observed" and len(scope.receipts)==1 and
            not provider.get_processors(),"unexpected SDK progression")
    return scope.receipts[0][2]


def oracle(result,alias,location,expected):
    if alias is None:
        return result["hits"]==[]
    return any(hit["file"]==alias and hit["location"]==location and expected in hit["excerpt"]
               for hit in result["hits"])


async def qualify_async():
    sdk()
    with tempfile.TemporaryDirectory(prefix="file-agent-lab-") as tmp:
        vault,selected,_=create_fixture(Path(tmp))
        with closing(vault),closing(FileRetrieval(vault.root,"owner",selected,backend="direct")) as direct, \
                closing(FileRetrieval(vault.root,"owner",selected)) as indexed, \
                closing(FileRetrieval(vault.root,"owner",selected)) as candidate:
            original=hashfile(vault.root/"vault.db")
            results=[]
            for name,query,alias,location,expected in SCENARIOS:
                start=monotonic()
                a=direct.search(query)
                b=indexed.search(query)
                scope=FileScope(candidate,budget=2)
                c=await scripted_search(scope,query)
                require(a["hits"]==b["hits"]==c["hits"] and a["matched_units"]==b["matched_units"]==c["matched_units"]
                        and oracle(c,alias,location,expected),"file differential failed")
                results.append({"scenario":name,"hits":len(c["hits"]),"backend":b["backend"],
                                "direct_index_sdk_equal":True,"milliseconds":round((monotonic()-start)*1000)})
            require(hashfile(vault.root/"vault.db")==original,"unexpected Vault write")
            # Recheck a live candidate after trusted owner withdrawal.
            vault.withdraw("batch")
            scope=FileScope(candidate)
            require((await scope.call("search_files",{"query":"ORCHID"}))["reason"]=="selection_unavailable",
                    "revoked selection still readable")
            return {"suite":"file-agent-differential:1","synthetic":True,"inference":False,
                    "cases":results,"read_only_verified":True,"withdrawal_verified":True,
                    "model_qualified":False,"os_isolation_verified":False,"production_approved":False}


def qualify():
    return asyncio.run(qualify_async())
