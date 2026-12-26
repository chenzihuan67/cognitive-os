"""Client-side qualification. Never send a model turn, read account files or edit global settings."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .local import ROOT, SIZES, require
from .pair import expected
from .providers import environment

NAME = "cos_cpu"


def spec():
    return {
        "command": sys.executable,
        "args": [
            "-I",
            "-B",
            "-c",
            (
                "import os,runpy,sys;os.environ['COS_TRUSTED_TESTS']='0';"
                "sys.path.insert(0,sys.argv[1]);runpy.run_module('compute_lab.mcp_server',run_name='__main__')"
            ),
            str(ROOT),
        ],
    }


def config():
    return json.dumps({"mcpServers": {NAME: spec()}}, ensure_ascii=False, indent=2)


def export_workspace(target):
    target = Path(target)
    target.mkdir(mode=0o700)
    folder = target / ".agents"
    folder.mkdir()
    (folder / "mcp_config.json").write_text(config(), encoding="utf8")


def binary(name):
    path = shutil.which(name)
    if not path or (os.name == "nt" and Path(path).suffix.lower() != ".exe"):
        return None
    return str(Path(path).absolute())


def agy_probe(path, home, configuration=None):
    folder = home / ".gemini" / "config"
    folder.mkdir(parents=True)
    (folder / "mcp_config.json").write_text(configuration or config(), encoding="utf8")
    env = environment(home)
    p = subprocess.run(
        [path, "mcp", "list"],
        cwd=home,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=45,
        check=False,
    )
    rows = (p.stdout + b"\n" + p.stderr).decode(errors="replace").splitlines()
    return {
        "config_listed": p.returncode == 0
        and any(line.split()[:3] == [NAME, "stdio", "enabled"] for line in rows)
    }


async def sdk_check():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # Verify the exact launcher that the workspace will use.
    options = StdioServerParameters(**json.loads(config())["mcpServers"][NAME])
    async with stdio_client(options) as streams, ClientSession(*streams) as session:
        await session.initialize()
        require([t.name for t in (await session.list_tools()).tools] == ["cpu"])
        result = await session.call_tool(
            "cpu", {"op": "difference", "data": {"values": [37, 9]}}
        )
        require(not result.isError and result.structuredContent == {"result": 28})
        sample = await session.call_tool("cpu", {"op": "layout_report", "data": {}})
        summary = sample.structuredContent["result"]
        require(summary["counts"] == {"test_file_layout": 4, "test_merged_layout": 7})
        sizes = {}
        for rows in SIZES[1:]:
            response = await session.call_tool(
                "cpu", {"op": "layout_report", "data": {"rows": rows}}
            )
            result = response.structuredContent["result"]
            require(
                not response.isError
                and result["counts"] == expected(rows)
                and result["total"] == rows
            )
            sizes[str(rows)] = result["total"]
        return {"tools": ["cpu"], "value": 28, "layout": summary, "expanded": sizes}


async def codex_probe(path, home, *, local_spec=None):
    env = environment(home)
    env["CODEX_HOME"] = str(home)
    # No auth, only a local placeholder for app-server prewarm. Never call turn/start.
    options = spec() if local_spec is None else local_spec
    tools = ["cpu"] if local_spec is None else ["cpu", "advice"]
    (home / "config.toml").write_text(
        f"""check_for_update_on_startup = false
model_provider = "offline"
[features]
plugins = false
remote_plugin = false
apps = false
skill_mcp_dependency_install = false
[model_providers.offline]
name = "Offline check"
base_url = "http://127.0.0.1:1/v1"
wire_api = "responses"
requires_openai_auth = false
[analytics]
enabled = false
[mcp_servers.cos_cpu]
command = {json.dumps(options["command"], ensure_ascii=False)}
args = {json.dumps(options["args"], ensure_ascii=False)}
enabled_tools = {json.dumps(tools)}
""",
        encoding="utf8",
    )
    process = await asyncio.create_subprocess_exec(
        path,
        "app-server",
        env=env,
        cwd=home,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=2**20,
    )

    async def rpc(method, params, number=None):
        message = {"method": method, "params": params}
        if number is not None:
            message["id"] = number
        process.stdin.write(json.dumps(message).encode() + b"\n")
        await process.stdin.drain()
        if number is None:
            return None
        while data := await process.stdout.readline():
            response = json.loads(data)
            if response.get("id") == number and "method" not in response:
                require("result" in response)
                return response["result"]
            require("id" not in response)
        raise RuntimeError("client ended early")

    try:
        await rpc(
            "initialize",
            {
                "clientInfo": {"name": "coscheck", "version": "1.0"},
                "capabilities": {"experimentalApi": True},
            },
            1,
        )
        await rpc("initialized", {})
        thread = await rpc(
            "thread/start",
            {
                "ephemeral": True,
                "approvalPolicy": "never",
                "sandbox": "read-only",
                "cwd": str(home),
            },
            2,
        )
        tid = thread["thread"]["id"]
        listing = await rpc("mcpServerStatus/list", {"threadId": tid}, 3)
        require(
            any(
                s["name"] == NAME and set(s["tools"]) == set(tools)
                for s in listing["data"]
            )
        )

        async def call(op, data, index):
            reply = await rpc(
                "mcpServer/tool/call",
                {
                    "threadId": tid,
                    "server": NAME,
                    "tool": "cpu",
                    "arguments": {"op": op, "data": data},
                },
                index,
            )
            require(not reply.get("isError"))
            return reply["structuredContent"]["result"]

        single_start = time.perf_counter()
        value = await call("difference", {"values": [37, 9]}, 4)
        require(value == 28)
        hits = await call("search", {"query": "def work_once"}, 5)
        require(hits["count"] == 1 and hits["hits"][0][0] == "queue")
        start = time.perf_counter()
        summary = await call("layout_report", {}, 6)
        seconds = time.perf_counter() - start
        require(summary["counts"] == {"test_file_layout": 4, "test_merged_layout": 7})
        expanded = []
        for index, rows in enumerate(SIZES[1:], 7):
            before = time.perf_counter()
            result = await call("layout_report", {"rows": rows}, index)
            elapsed = time.perf_counter() - before
            require(result["counts"] == expected(rows) and result["total"] == rows)
            expanded.append(
                {"rows": rows, "seconds": round(elapsed, 6), "result": result}
            )
        individual = time.perf_counter() - single_start
        tasks = [
            {"op": "difference", "data": {"values": [37, 9]}},
            {"op": "search", "data": {"query": "def work_once"}},
            {"op": "layout_report", "data": {}},
            *({"op": "layout_report", "data": {"rows": r}} for r in SIZES[1:]),
        ]
        measurements = [value, hits, summary, *(item["result"] for item in expanded)]
        before = time.perf_counter()
        grouped = await call("bundle", {"tasks": tasks}, 10)
        bundled = time.perf_counter() - before
        require(
            grouped
            == {
                "failed": 0,
                "results": [
                    {"op": item["op"], "value": answer, "status": "ok"}
                    for item, answer in zip(tasks, measurements, strict=True)
                ],
            }
        )
        local = {}
        if local_spec is not None:

            async def consult(number):
                reply = await rpc(
                    "mcpServer/tool/call",
                    {
                        "threadId": tid,
                        "server": NAME,
                        "tool": "advice",
                        "arguments": {},
                    },
                    number,
                )
                require(not reply.get("isError"))
                return reply["structuredContent"]

            answer = await consult(15)
            require(answer["status"] == "ok" and answer == await consult(16))
            local = {"local_advice": answer}
        return {
            **local,
            "bundle": {
                "identical": True,
                "individual_calls": len(tasks),
                "bundled_calls": 1,
                "individual_seconds": round(individual, 6),
                "bundled_seconds": round(bundled, 6),
                "order": "individual_then_bundled",
                "subscription_delta": None,
            },
            "expanded": expanded,
            "tool_called": True,
            "value": value,
            "work_once_hits": hits["count"],
            "classification": {
                "seconds": round(seconds, 5),
                "result": summary,
                "source_bytes": len(
                    (ROOT / "compute_lab/layout-errors.txt")
                    .read_text(encoding="utf8")
                    .encode()
                ),
                "summary_bytes": len(json.dumps(summary).encode()),
                "subscription_delta": None,
                "tokens": None,
            },
        }
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 8)
        except TimeoutError:
            if process.returncode is None:
                process.kill()
            await process.wait()


def qualify():
    report = {"sdk": asyncio.run(asyncio.wait_for(sdk_check(), 45))}
    for name in ("agy", "codex"):
        path = binary(name)
        if not path:
            report[name] = {"status": "unavailable"}
            continue
        with tempfile.TemporaryDirectory() as tmp:
            try:
                report[name] = (
                    agy_probe(path, Path(tmp))
                    if name == "agy"
                    else asyncio.run(asyncio.wait_for(codex_probe(path, Path(tmp)), 60))
                )
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                RuntimeError,
                subprocess.SubprocessError,
            ) as exc:
                report[name] = {"status": "unconfirmed", "reason": type(exc).__name__}
    return report


if __name__ == "__main__":
    print(json.dumps(qualify()))
