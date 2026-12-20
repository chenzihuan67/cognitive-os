"""Opt-in PydanticAI lab candidate; no model/provider, runtime installation or real instance."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from importlib.metadata import version
import json
import os
from pathlib import Path
import tempfile
from time import perf_counter

from .contract import SCHEMAS
from .owner import create, require, session, sha, uid
from .qualification import client, run
from .transport import serve

PIN = "2.83.0"
SUITE = "butler-framework-differential:1"


def sdk():
    """Do not import an optional framework on ordinary startup; reject unqualified versions."""
    require(version("pydantic-ai-slim") == PIN, "unqualified PydanticAI version")
    # CLI is a standalone opt-in lab: the upstream banner can write a cache and
    # start a PyPI version check. Disable both before importing/starting the SDK.
    os.environ["PYDANTIC_AI_NO_VERSION_CHECK"] = "1"
    os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
    return True


def build_toolset(invoke, *, budget=10):
    """Exact broker schema, no SDK coercion; owner remains the only authority."""
    sdk()
    from pydantic_ai.toolsets import AbstractToolset, ToolsetTool
    from pydantic_ai.tools import ToolDefinition
    from pydantic_core import SchemaValidator, core_schema

    require(type(budget) is int and 1 <= budget <= 10, "invalid lab budget")

    class BrokerToolset(AbstractToolset):
        def __init__(self):
            self.receipts = []
            self.attempts = 0
            self.lock = asyncio.Lock()

        @property
        def id(self):
            return "cognitive-os-butler-synthetic-v1"

        async def get_tools(self, ctx):
            # The typed owner broker, not the SDK, validates strict domain semantics
            # (e.g. int vs bool, whitespace, unknown fields). No permission in the model.
            validator = SchemaValidator(core_schema.dict_schema(
                keys_schema=core_schema.str_schema(strict=True),
                values_schema=core_schema.any_schema(), strict=True))
            return {
                name: ToolsetTool(toolset=self, max_retries=0, args_validator=validator,
                    tool_def=ToolDefinition(name=name, parameters_json_schema=deepcopy(schema),
                        description="Synthetic Butler lab. Mutations require separate owner review.",
                        sequential=True))
                for name, schema in SCHEMAS.items()
            }

        async def call_tool(self, name, tool_args, ctx, tool):
            async with self.lock:
                require(name in SCHEMAS and name == tool.tool_def.name, "unexpected tool")
                require(self.attempts < budget, "framework dispatch budget")
                self.attempts += 1
                # Never retry automatically, including uncertain results.
                try:
                    response = await invoke(name, deepcopy(tool_args))
                except Exception:
                    raise RuntimeError("broker result unknown; inspect owner receipt before retry") from None
                require(type(response) is dict, "unexpected receipt")
                self.receipts.append((name, deepcopy(tool_args), deepcopy(response)))
                return response

    return BrokerToolset()


def history_receipts(messages):
    from pydantic_ai.messages import ModelRequest, ToolReturnPart
    return [p.content for message in messages if isinstance(message, ModelRequest)
            for p in message.parts if isinstance(p, ToolReturnPart)]


def verify_schema(info):
    require(len(info.function_tools) == len(SCHEMAS) and
            {t.name: t.parameters_json_schema for t in info.function_tools} == SCHEMAS,
            "framework tool manifest mismatch")
    require(not info.output_tools, "unexpected output tools")


async def execute(toolset, script, *, requests, calls):
    sdk()
    from pydantic_ai import Agent
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.usage import UsageLimits
    agent = Agent(FunctionModel(script, model_name="disposable-synthetic-function"),
                  toolsets=[toolset], retries=0, max_tool_concurrency=1,
                  instructions="Synthetic test only. A tool receipt is not owner approval.")
    agent.instrument = False
    # SDK provides orchestration and limits, but the broker independently enforces its own cap.
    return await agent.run("Execute the fixed synthetic scenario.",
        usage_limits=UsageLimits(request_limit=requests, tool_calls_limit=calls), timeout=30)


@asynccontextmanager
async def framework_client(mode, port, token):
    """Same W5 exercises; each model-tool cycle goes through actual PydanticAI."""
    sdk()
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

    async with client(mode, port, token) as invoke:
        async def through_framework(name, args):
            toolset = build_toolset(invoke, budget=1)

            def script(messages, info):
                verify_schema(info)
                observed = history_receipts(messages)
                if not observed:
                    # JSON roundtrip preserves the exact submitted fixture, including negatives.
                    return ModelResponse(parts=[ToolCallPart(name, json.dumps(args))])
                require(len(observed) == 1 and observed[0] == toolset.receipts[0][2],
                        "framework changed receipt")
                return ModelResponse(parts=[TextPart("receipt observed")])

            result = await execute(toolset, script, requests=2, calls=1)
            require(result.output == "receipt observed" and toolset.attempts == 1 and
                    len(toolset.receipts) == 1, "unexpected framework progression")
            sent_name, sent_args, receipt = toolset.receipts[0]
            require(sent_name == name and sha(sent_args) == sha(args), "framework changed request")
            return receipt  # authoritative broker result, never the model's text

        yield through_framework


async def multistep(mode):
    """One real framework conversation follows observed IDs; owner approval stays outside it."""
    sdk()
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    with tempfile.TemporaryDirectory() as tmp:
        root = create(Path(tmp) / "butler-lab-framework")
        request_id = uid()
        with session(root) as owner, serve(owner) as (port, token):
            async with client(mode, port, token) as invoke:
                toolset = build_toolset(invoke, budget=5)

                def script(messages, info):
                    verify_schema(info)
                    observed = history_receipts(messages)
                    n = len(observed)
                    if n == 0:
                        return ModelResponse(parts=[ToolCallPart("system_status", {})])
                    project = observed[0]["data"]["project_id"]
                    proposal = dict(request_id=request_id, project_id=project, kind="report",
                                    typed_payload={"sample": "missing"})
                    if n in (1, 2):
                        return ModelResponse(parts=[ToolCallPart("task_propose", proposal)])
                    if n == 3:
                        return ModelResponse(parts=[ToolCallPart("task_propose",
                            dict(proposal, request_id=uid(), project_id=("1" if project == "0" * 32 else "0") * 32))])
                    if n == 4:
                        return ModelResponse(parts=[ToolCallPart("task_list", {"offset": 0})])
                    require(n == 5 and observed[1] == observed[2] and
                            observed[3]["outcome"] == "denied" and observed[4]["data"] == [],
                            "model-visible broker receipts diverged")
                    return ModelResponse(parts=[TextPart("pending owner")])

                result = await execute(toolset, script, requests=6, calls=5)
                require(result.output == "pending owner" and owner.calls == 5 and
                        len(toolset.receipts) == 5 and not owner.read("task_list", {"offset": 0}),
                        "framework performed an unapproved action")
                row, = owner.pending()
                require(row["id"] == request_id and
                        json.loads(row["args"]) == toolset.receipts[1][1],
                        "unexpected owner proposal")
                # Explicit owner fixture, after the agent has finished.
                key = owner.decide(row["id"], row["binding"], True)["task_id"]
                revision = owner.read("task_get", {"task_id": key})["revision"]
                checksum = owner.dispatch(key, revision)
                require(owner.verify(key) == checksum, "independent report verification failed")
                owner.accept(key, checksum)
                owner.stop()
            require(owner.read("task_get", {"task_id": key})["state"] == "accepted", "owner acceptance")
        with session(root) as owner:
            require(owner.stopped and not owner.pending() and
                    owner.read("task_get", {"task_id": key})["state"] == "accepted",
                    "restart mismatch")
    return dict(passed=True, framework_requests=6, broker_calls=5, replay_same=True,
                scope_denied=True, owner_review_separate=True, restart_checked=True)


async def compare_async(mode):
    sdk()
    require(mode in ("loopback", "mcp", "both"), "invalid transport")
    if mode in ("mcp", "both"):
        require(version("mcp") == "1.29.0", "unqualified MCP version")
    comparisons = []
    for transport in ("loopback", "mcp") if mode == "both" else (mode,):
        start = perf_counter()
        original = await run(transport)
        direct_ms = round((perf_counter() - start) * 1000)
        start = perf_counter()
        candidate = await run(transport, client_factory=framework_client)
        candidate_ms = round((perf_counter() - start) * 1000)
        require(original == candidate, "differential contract mismatch")
        scenario = await asyncio.wait_for(multistep(transport), timeout=45)
        comparisons.append(dict(transport=transport, matched=True,
            direct_ms=direct_ms, candidate_ms=candidate_ms,
            cases=len(original["cases"]), broker_calls=sum(c["calls"] for c in original["cases"]),
            tool_count=original["tool_count"], multistep=scenario))
    return dict(suite=SUITE, sdk="pydantic-ai-slim", version=PIN, comparisons=comparisons,
                schema_sha256=sha(SCHEMAS), passed=True, synthetic_model=True, inference=False,
                model_qualified=False, os_isolation_verified=False,
                real_device_verified=False, authority="none")


def compare(mode="both"):
    return asyncio.run(compare_async(mode))
