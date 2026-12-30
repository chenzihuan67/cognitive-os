"""Drive a real agy CLI over its documented custom Gemini endpoint. No account.
Only two fixed MCP calls are accepted. No public HTTP listener or remote prompts.
"""

import json
import os
import secrets
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .agy_output import tool_output
from .clients import NAME, binary
from .local import require
from .providers import environment, invoke
from .relay import relay_config


class Exchange:
    def __init__(self, status):
        self.calls = [
            ("cpu", {"op": "difference", "data": {"values": [37, 9]}}, {"result": 28}),
            ("test_status", {}, status),
        ]
        self.step = 0

    def answer(self, contents):
        i = self.step
        require(i <= len(self.calls) and type(contents) is list and contents)
        if i:
            parts = contents[-1]["parts"]
            require(len(parts) == 1)
            result = parts[0]["functionResponse"]
            require(result["name"] == "call_mcp_tool")
            tool_output(result["response"]["output"], expected=self.calls[i - 1][2])
        else:
            require(len(contents) == 1)
        self.step += 1
        if i == len(self.calls):
            return {"text": "COS_READY"}
        tool, data, _ = self.calls[i]
        return {
            "functionCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": NAME, "ToolName": tool, "Arguments": data},
            }
        }


class Reply(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *_args):
        pass

    def do_POST(self):
        try:
            path = self.path.split("?", 1)[0]
            require(
                path.startswith(self.server.prefix + "/v1beta/models/")
                and path.endswith(":streamGenerateContent")
            )
            size = int(self.headers["Content-Length"])
            require(0 < size <= 524288)
            request = json.loads(self.rfile.read(size))
            part = self.server.script.answer(request["contents"])
            response = {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [part]},
                        "finishReason": "STOP",
                        "index": 0,
                    }
                ]
            }
            if getattr(self.server, "synthetic_usage", False):
                response["usageMetadata"] = {
                    "promptTokenCount": 20,
                    "candidatesTokenCount": 3,
                    "totalTokenCount": 23,
                }
        except (ValueError, TypeError, KeyError, IndexError, OSError, RecursionError):
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(b"data: " + json.dumps(response).encode() + b"\n\n")


def run(base, expected, exe=None):
    exe = exe or binary("agy")
    if not exe:
        return "unavailable"
    with (
        tempfile.TemporaryDirectory() as tmp,
        HTTPServer(("127.0.0.1", 0), Reply) as server,
    ):
        home = Path(tmp)
        work = home / "workspace"
        config = work / ".agents" / "mcp_config.json"
        config.parent.mkdir(parents=True)
        config.write_text(relay_config(base), encoding="utf8")
        settings = home / ".gemini" / "antigravity-cli" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps(
                {
                    "modelProvider": "gemini",
                    "permissions": {
                        "allow": [f"mcp({NAME}/cpu)", f"mcp({NAME}/test_status)"]
                    },
                }
            ),
            encoding="utf8",
        )
        server.prefix = "/" + secrets.token_hex(16)
        server.script = Exchange(expected)
        env = environment(home)
        if os.name == "nt":
            env.update(APPDATA=tmp, LOCALAPPDATA=tmp)
        env.update(
            GEMINI_API_KEY="local-test-no-secret",
            GOOGLE_GEMINI_BASE_URL=f"http://127.0.0.1:{server.server_port}"
            + server.prefix,
            HTTPS_PROXY="http://127.0.0.1:1",
            HTTP_PROXY="http://127.0.0.1:1",
            NO_PROXY="127.0.0.1,localhost",
        )
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            args = [
                exe,
                "--no-server",
                "--disable-slash-commands",
                "--print-timeout",
                "50s",
                "--output-format",
                "json",
                "-p",
                "Use only cos_cpu/cpu for 37 minus 9 and cos_cpu/test_status to verify the local test receipt.",
            ]
            state, out, _ = invoke(args, b"", work, env, 65, lambda: False)
            if state != "ok" or server.script.step != 3:
                return "fail"
            result = json.loads(out)
            require(
                result["status"] == "SUCCESS"
                and result["response"].strip() == "COS_READY"
                and not result.get("denied_actions")
                and not result.get("error")
            )
            return "pass"
        finally:
            server.shutdown()
            worker.join(5)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        outcome = run(Path(tmp), {"status": "empty"})
        print(
            "Antigravity CLI / local fixture / real MCP cpu and test_status:", outcome
        )
        raise SystemExit(int(outcome != "pass"))
