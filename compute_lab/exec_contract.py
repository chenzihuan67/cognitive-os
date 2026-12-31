"""Offline Codex CLI compatibility check. Only a synthetic loopback Responses stream."""

import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .clients import binary
from .local import require
from .providers import PROMPTS, Codex, environment, invoke


class Fixture(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *_args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if (
            self.path != "/v1/responses"
            or not 0 < length <= 524288
            or self.headers.get("Authorization")
            or self.server.seen
        ):
            self.send_error(400)
            return
        data = self.rfile.read(length)
        if PROMPTS["check"].encode() not in data:
            self.send_error(400)
            return
        self.server.seen = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for event in [
            {"type": "response.created", "response": {"id": "rsp_1"}},
            {
                "type": "response.output_item.done",
                "item": {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "COS_READY"}],
                },
            },
            {
                "type": "response.completed",
                "response": {"id": "rsp_1", "status": "completed"},
            },
        ]:
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())


def verify():
    exe = binary("codex")
    if not exe:
        return {"status": "unavailable"}
    with (
        HTTPServer(("127.0.0.1", 0), Fixture) as server,
        tempfile.TemporaryDirectory() as folder,
    ):
        server.seen = False
        server.timeout = 1
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            args, body = Codex.args(PROMPTS["check"])
            options = [
                'model_provider="fixture"',
                'model_providers.fixture.name="fixture"',
                f'model_providers.fixture.base_url="http://127.0.0.1:{server.server_port}/v1"',
                'model_providers.fixture.wire_api="responses"',
                "model_providers.fixture.requires_openai_auth=false",
                "model_providers.fixture.request_max_retries=0",
                "model_providers.fixture.stream_max_retries=0",
                "analytics.enabled=false",
            ]
            flags = [arg for option in options for arg in ("-c", option)]
            home = Path(folder)
            work = home / "work"
            work.mkdir()
            (home / ".codex").mkdir()
            env = environment(work)
            env["CODEX_HOME"] = str(home / ".codex")
            state, out, err = invoke(
                [exe, *args[:-1], *flags, "-m", "gpt-5.5", "-"],
                body,
                work,
                env,
                40,
                lambda: False,
            )
            require(state == "ok" and not err.strip() and server.seen)
            answer, _ = Codex.parse(out)
            require(answer == "COS_READY")
        finally:
            server.shutdown()
            thread.join(3)
    return {
        "status": "ok",
        "client": "codex exec",
        "transport": "loopback fixture",
        "answer_verified": True,
        "model_inference": False,
        "subscription_change": None,
    }


if __name__ == "__main__":
    print(json.dumps(verify()))
