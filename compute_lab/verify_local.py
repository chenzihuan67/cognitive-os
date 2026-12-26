"""Explicit real-model acceptance. Never downloads a model or invokes a commercial turn."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from cognitive_os import ollama_adapter as api

from .clients import binary, codex_probe
from .jobs import Lab
from .local import ROOT, require
from .protocol import private_home


def local_spec(root, model, task):
    return {
        "command": sys.executable,
        "args": [
            "-I",
            "-B",
            "-c",
            "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('compute_lab.local_mcp',run_name='__main__')",
            str(ROOT),
            "--model",
            model,
            "--task",
            task,
            "--root",
            str(root),
        ],
    }


async def sdk(options):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async with (
        stdio_client(StdioServerParameters(**options)) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        require(
            set(tools) == {"cpu", "advice"}
            and not tools["advice"].inputSchema.get("properties")
        )
        reply = await session.call_tool("advice", {})
        require(not reply.isError)
        return reply.structuredContent


async def verify(model):
    path = binary("codex")
    require(path and model in {x["name"] for x in api.status()["installed"]})
    require("completion" in api.model_details(model))
    with private_home() as tmp:
        base = Path(tmp)
        home = base / "codex"
        home.mkdir()
        queue = base / "state"
        spec = local_spec(queue, model, "layout")
        result = await asyncio.wait_for(codex_probe(path, home, local_spec=spec), 180)
        answer = result["local_advice"]
        require(answer["task"] == "layout" and answer["eval_count"] > 0)
        require(await asyncio.wait_for(sdk(spec), 45) == answer)
        jobs = Lab(queue).queue.jobs()
        require(len(jobs) == 1 and jobs[0]["state"] == "succeeded")
    require(not base.exists())
    return {
        "codex_mcp": True,
        "commercial_turns": 0,
        "local_jobs": len(jobs),
        "sdk_replay_verified": True,
        "result": answer,
        "temporary_state_removed": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, help="exact local Ollama tag")
    print(
        json.dumps(
            asyncio.run(verify(parser.parse_args().model)), ensure_ascii=True, indent=2
        )
    )
