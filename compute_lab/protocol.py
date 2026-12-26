"""Bounded protocol checks without credentials, model turns or real project folders."""

import asyncio
import json
import sys
import tempfile
import time
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path

from .clients import agy_probe, binary, codex_probe, sdk_check
from .local import ROOT, require
from .providers import environment, invoke

CLIENTS = ("antigravity", "codex", "sdk")


def handshake(path, home):
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": 1,
            "clientCapabilities": {},
            "clientInfo": {"name": "compute_lab", "version": "1"},
        },
    }
    state, raw, _ = invoke(
        [path, "acp"],
        (json.dumps(message) + "\n").encode(),
        home,
        environment(home),
        15,
        lambda: False,
    )
    require(state == "ok")
    replies = [json.loads(line) for line in raw.splitlines() if line.strip()]
    require(
        len(replies) == 1 and replies[0]["id"] == 1 and replies[0]["jsonrpc"] == "2.0"
    )
    result = replies[0]["result"]
    require(
        result["protocolVersion"] == 1 and isinstance(result["agentCapabilities"], dict)
    )
    return {
        "acp": 1,
        "personal_auth_advertised": any(
            a.get("id") == "oauth-personal" for a in result.get("authMethods", [])
        ),
    }


def verify(name, path, home):
    if name == "antigravity":
        evidence = handshake(path, home)
        probe = agy_probe(path, home)
        require(probe["config_listed"])
        return evidence | probe
    if name == "sdk":
        return asyncio.run(asyncio.wait_for(sdk_check(), 45))
    require(name == "codex")
    return asyncio.run(asyncio.wait_for(codex_probe(path, home), 60))


@contextmanager
def private_home():
    folder = tempfile.TemporaryDirectory()
    try:
        yield folder.name
    finally:
        for delay in (0, 0.1, 0.3, 1, 2, 4):
            if delay:
                time.sleep(delay)
            try:
                folder.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32) or delay == 4:
                    raise


def client(name, cancelled):
    require(name in CLIENTS)
    if find_spec("mcp") is None:
        return {"status": "unavailable"}
    path = "" if name == "sdk" else binary("agy" if name == "antigravity" else name)
    if path is None:
        return {"status": "unavailable"}
    with private_home() as home:
        script = "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('compute_lab.protocol',run_name='__main__')"
        state, out, _ = invoke(
            [sys.executable, "-I", "-B", "-c", script, str(ROOT), name, path],
            b"",
            home,
            environment(home),
            80,
            cancelled,
        )
    if state != "ok":
        return {"status": state}
    return {"status": "ok", "evidence": json.loads(out), "model_turns": 0}


if __name__ == "__main__":
    with private_home() as temp:
        print(json.dumps(verify(sys.argv[1], sys.argv[2], Path(temp))))
