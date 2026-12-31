"""Offline contract for the exact Windows launcher. No home receipt writer."""

import json
import os
import secrets
import tempfile
import threading
from http.server import HTTPServer
from pathlib import Path

from .agy_loopback import Exchange, Reply
from .clients import binary
from .local import compute, require
from .pair import expected
from .personal_trials import ARGS, ROWS, echo, invoke_arm
from .providers import environment


class Sample(Exchange):
    def __init__(self, arm):
        self.calls = (
            []
            if arm == "A"
            else [("cpu", ARGS, {"result": compute("layout_report", ARGS["data"])})]
        )
        self.step = 0

    def answer(self, contents):
        result = super().answer(contents)
        if "text" in result:
            return {"text": json.dumps(expected(ROWS))}
        return result


def smoke(*, direct=None):
    from . import personal

    require(personal.CATALOG == "cos-personal-1")
    exe = binary("agy")
    require(exe)
    with (
        tempfile.TemporaryDirectory() as tmp,
        HTTPServer(("127.0.0.1", 0), Reply) as http,
    ):
        home = Path(tmp)
        settings = home / ".gemini/antigravity-cli/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text('{"modelProvider":"gemini"}', encoding="utf8")
        http.prefix = "/" + secrets.token_hex(16)
        env = environment(home)
        if os.name == "nt":
            env.update(APPDATA=tmp, LOCALAPPDATA=tmp)
        env.update(
            GEMINI_API_KEY="local-test-no-secret",
            GOOGLE_GEMINI_BASE_URL=f"http://127.0.0.1:{http.server_port}" + http.prefix,
            HTTPS_PROXY="http://127.0.0.1:1",
            HTTP_PROXY="http://127.0.0.1:1",
            NO_PROXY="127.0.0.1,localhost",
        )
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        seen = set()
        try:
            http.script = Exchange({})
            http.script.calls = []
            (direct or echo)(exe, env, home / "echo")
            require(http.script.step == 1 and not (home / "echo/.agents").exists())
            print(
                "Local model fixture, real agy, direct COS_READY, no tool calls",
                flush=True,
            )
            if direct is not None:
                return
            for arm in "AB":
                http.script = Sample(arm)
                sid, row = invoke_arm(exe, env, home / arm, arm)
                require(
                    sid not in seen
                    and row["correct"]
                    and http.script.step == 1 + int(arm == "B")
                )
                seen.add(sid)
                print(
                    "Local model fixture, real agy",
                    arm,
                    "verified MCP calls",
                    row["tool_calls"],
                    flush=True,
                )
        finally:
            http.shutdown()
            worker.join(5)


if __name__ == "__main__":
    smoke()
