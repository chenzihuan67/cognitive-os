"""Real CLI, MCP and SQLite, synthetic controller and meter. Never use an account."""

import os
import secrets
import sqlite3
import tempfile
import threading
from contextlib import closing
from http.server import HTTPServer
from pathlib import Path

from .agy_loopback import Reply
from .clients import binary
from .local import require
from .p5 import Personal, qualify
from .personal_smoke import Sample
from .personal_trials import ORDER
from .providers import environment


def smoke():
    with (
        tempfile.TemporaryDirectory() as directory,
        HTTPServer(("127.0.0.1", 0), Reply) as http,
    ):
        root = Path(directory).resolve()
        settings = root / ".gemini/antigravity-cli/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text('{"modelProvider":"gemini"}', encoding="utf8")
        http.prefix = "/" + secrets.token_hex(16)
        http.synthetic_usage = True

        class Local:
            exe = binary("agy")
            temp = root
            env = environment(root)
            index = 0
            limit = Personal.limit

            def snapshot(self):
                i = self.index
                self.index += 1
                if i < 8:
                    group = ORDER[i // 2]
                    if i % 2 == 0:
                        http.script = Sample(group)
                    else:
                        require(http.script.step == 1 + int(group == "B"))
                value = {
                    "5h": 90 - i / 4,
                    "weekly": 72 - i / 8,
                    "5h_reset": 2100000000,
                    "weekly_reset": 2100100000,
                }
                if i == 0:
                    self.first = value.copy()
                return value

        local = Local()
        require(local.exe)
        if os.name == "nt":
            local.env.update(APPDATA=str(root), LOCALAPPDATA=str(root))
        local.env.update(
            GEMINI_API_KEY="local-test-no-secret",
            GOOGLE_GEMINI_BASE_URL=f"http://127.0.0.1:{http.server_port}" + http.prefix,
            HTTPS_PROXY="http://127.0.0.1:1",
            HTTP_PROXY="http://127.0.0.1:1",
            NO_PROXY="127.0.0.1,localhost",
        )
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            with closing(sqlite3.connect(root / "test.sqlite")) as db:
                result = qualify(db, local, lambda _: None)
                print("Fixture only", result["outcome"], flush=True)
                require(result["outcome"]["state"] == "measured" and local.index == 9)
                require(result["summary"]["correct"] == {"A": 2, "B": 2})
                require(
                    db.execute("SELECT COUNT(DISTINCT sid) FROM turns").fetchone()
                    == (4,)
                )
                require(
                    [r["observed_local_calls"] for r in result["sessions"]]
                    == [0, 1, 1, 0]
                )
                require(result["summary"]["subscription_savings"] is None)
        finally:
            http.shutdown()
            worker.join(5)
    require(not root.exists())
    print(
        "P5 offline ABBA verified, four sessions, two independent MCP receipts, no commercial calls."
    )
