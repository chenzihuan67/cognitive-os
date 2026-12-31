"""OpenAI Agents SDK candidate in separate disposable dependency environment, never a cloud model."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from importlib.metadata import version
import json
import os

from .contract import SCHEMAS
from .framework_scenarios import differential
from .owner import require, sha, uid
from .qualification import client
from .transport import unique

PIN = "0.28.0"
MCP_PIN = "1.30.0"
SUITE = "butler-agents-sdk-differential:1"


def sdk():
    require(version("openai-agents") == PIN, "unqualified Agents SDK version")
    require(version("mcp") == MCP_PIN, "unqualified candidate MCP version")
    # SDK is a separate explicit lab, never a configured provider or trace exporter.
    os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"


class BrokerChannel:
    def __init__(self, invoke, budget):
        require(type(budget) is int and 1 <= budget <= 10, "invalid lab budget")
        self.invoke, self.budget = invoke, budget
        self.attempts = 0
        self.receipts = []
        self.lock = asyncio.Lock()

    async def call(self, name, args):
        async with self.lock:
            require(name in SCHEMAS, "unexpected tool")
            value = json.loads(args, object_pairs_hook=unique)
            require(type(value) is dict, "invalid JSON arguments")
            require(self.attempts < self.budget, "framework dispatch budget")
            self.attempts += 1
            try:
                receipt = await self.invoke(name, deepcopy(value))
            except Exception:
                raise RuntimeError("broker result unknown; inspect owner receipt before retry") from None
            require(type(receipt) is dict, "unexpected receipt")
            self.receipts.append((name, value, deepcopy(receipt)))
            return json.dumps(receipt)


async def execute(channel, plan, *, turns, final="fixture observed"):
    sdk()
    from agents import Agent, FunctionTool, ModelSettings, RunConfig, Runner, set_trace_provider
    from agents.models.interface import ModelProvider, ModelTracing
    from agents.testing import ScriptedModel, ModelStep, assistant_message, function_call
    from agents.tool import set_function_tool_failure_error_function
    from agents.tracing.provider import DefaultTraceProvider

    # RunConfig.tracing_disabled alone still initializes the SDK exporter on first
    # trace access. In this isolated lab process, supply the upstream empty provider
    # explicitly, before agent creation; do not construct the default exporter.
    trace_provider = DefaultTraceProvider()
    trace_provider.set_disabled(True)
    set_trace_provider(trace_provider)
    require(not trace_provider.get_processors(), "unexpected tracing processor")

    class NoProvider(ModelProvider):
        def get_model(self, model_name):
            raise RuntimeError("provider lookup forbidden in synthetic candidate")

    def respond(call):
        require(call.tracing == ModelTracing.DISABLED and not call.handoffs and call.output_schema is None,
                "unexpected model surface")
        require(len(call.tools) == len(SCHEMAS) and
                {t.name: t.params_json_schema for t in call.tools} == SCHEMAS,
                "framework changed tool manifest")
        observed = [json.loads(i["output"], object_pairs_hook=unique) for i in call.input
                    if isinstance(i, dict) and i.get("type") == "function_call_output"] if isinstance(call.input, list) else []
        require(observed == [r[2] for r in channel.receipts], "framework changed receipts")
        step = plan(observed)
        if step is None:
            return [assistant_message(final)]
        return [function_call(step[0], step[1], call_id=uid())]

    model = ScriptedModel([ModelStep.respond(respond) for _ in range(turns)], emit_traces=False)

    def tool_for(name, schema):
        async def invoke_tool(ctx, args):
            return await channel.call(name, args)
        t = FunctionTool(name=name, description="Synthetic lab; separate owner review for mutations.",
                         params_json_schema=deepcopy(schema), on_invoke_tool=invoke_tool,
                         strict_json_schema=False)
        return set_function_tool_failure_error_function(t, None)

    agent = Agent(name="Butler synthetic fixture", model=model,
        tools=[tool_for(name, schema) for name, schema in SCHEMAS.items()],
        model_settings=ModelSettings(parallel_tool_calls=False))
    config = RunConfig(model_provider=NoProvider(), tracing_disabled=True)
    result = await asyncio.wait_for(Runner.run(agent, "Execute the fixed synthetic scenario.",
                                               max_turns=turns, run_config=config), timeout=30)
    model.assert_complete()
    require(result.final_output == final and not trace_provider.get_processors(), "unexpected model result")
    return result


@asynccontextmanager
async def framework_client(mode, port, token):
    sdk()
    async with client(mode, port, token) as invoke:
        async def through_framework(name, args):
            channel = BrokerChannel(invoke, 1)
            def plan(observed):
                if not observed:
                    return name, args
                require(len(observed) == 1 and observed[0] == channel.receipts[0][2],
                        "changed receipt")
                return None
            await execute(channel, plan, turns=2)
            require(channel.attempts == 1 and len(channel.receipts) == 1, "unexpected calls")
            received_name, received_args, receipt = channel.receipts[0]
            require(received_name == name and sha(received_args) == sha(args), "changed request")
            return receipt
        yield through_framework


async def multistep_flow(invoke, plan):
    channel = BrokerChannel(invoke, 5)
    await execute(channel, plan, turns=6, final="pending owner")
    require(channel.attempts == 5, "unexpected multi-step calls")
    return channel.receipts


async def compare_async(mode):
    sdk()
    comparisons = await differential(mode, framework_client, multistep_flow)
    return dict(suite=SUITE, sdk="openai-agents", version=PIN, mcp_version=MCP_PIN,
                comparisons=comparisons, schema_sha256=sha(SCHEMAS), passed=True,
                synthetic_model=True, inference=False, model_qualified=False,
                os_isolation_verified=False, real_device_verified=False, authority="none")


def compare(mode="both"):
    return asyncio.run(compare_async(mode))
