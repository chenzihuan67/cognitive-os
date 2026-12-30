"""Trusted host adapters. No commands, URLs, profiles or prompts from MCP."""

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .local import ROOT, require
from .pair import unique

PROMPTS = {
    "layout": "In one sentence, suggest a safe first diagnostic for these two failing unittest modules. Do not assume a cause. No tools or commands.",
    "review": "Without tools, explain why a queue must not retry an unknown outcome. One sentence.",
    "check": "Without tools, reply with exactly COS_READY",
}
LIMIT = 256 * 1024


def codex_answer(raw):
    events = [
        json.loads(line, object_pairs_hook=unique)
        for line in raw.splitlines()
        if line.strip()
    ]
    require(events and events[-1]["type"] == "turn.completed")
    for kind in ("thread.started", "turn.started", "turn.completed"):
        require(sum(event["type"] == kind for event in events) <= 1)
    messages = []
    for event in events:
        require(not event.get("error"))
        require(
            event["type"]
            in (
                "thread.started",
                "turn.started",
                "item.started",
                "item.completed",
                "turn.completed",
            )
        )
        if event["type"].startswith("item."):
            require("item" in event)
        if "item" in event:
            item = event["item"]
            require(item["type"] in ("agent_message", "reasoning"))
            if event["type"] == "item.completed" and item["type"] == "agent_message":
                messages.append(item["text"])
    require(messages)
    return messages[-1], events[-1].get("usage")


def agy_answer(raw):
    data = json.loads(raw, object_pairs_hook=unique)
    require(
        data["status"] == "SUCCESS"
        and not data.get("error")
        and not data.get("denied_actions")
        and not data.get("tool_calls")
    )
    return data["response"], data.get("usage")


class Codex:
    binary = "codex"
    parse = staticmethod(codex_answer)

    @staticmethod
    def args(prompt):
        return (
            [
                "exec",
                "--ignore-user-config",
                "--disable",
                "plugins",
                "--disable",
                "apps",
                "--disable",
                "remote_plugin",
                "--sandbox",
                "read-only",
                "--skip-git-repo-check",
                "--ephemeral",
                "--json",
                "-",
            ],
            prompt.encode(),
        )


DENY = [
    f"{k}(*)"
    for k in (
        "command",
        "read_file",
        "write_file",
        "read_url",
        "execute_url",
        "download_url",
    )
]


def agy_settings(*, layout_tool=False):
    """Only an explicit B arm may use the one fixed MCP tool."""
    return json.dumps(
        {
            "useG1Credits": False,
            "permissions": {
                "allow": ["mcp(cos_cpu/cpu)"] if layout_tool else [],
                "deny": DENY + ([] if layout_tool else ["mcp(*)"]),
            },
        },
        separators=(",", ":"),
    )


class Antigravity:
    binary = "agy"
    parse = staticmethod(agy_answer)

    @staticmethod
    def args(prompt):
        return (
            [
                "-p",
                prompt,
                "--no-server",
                "--disable-slash-commands",
                "--settings",
                agy_settings(),
                "--output-format",
                "json",
                "--sandbox",
                "--print-timeout",
                "60s",
            ],
            b"",
        )


ADAPTERS = {"codex": Codex, "antigravity": Antigravity}


def environment(home):
    env = {
        k: os.environ[k]
        for k in ("SystemRoot", "WINDIR", "SYSTEMDRIVE", "LANG")
        if k in os.environ
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        TMPDIR=str(home),
        TEMP=str(home),
        TMP=str(home),
        COS_COMPUTE_CHILD="1",
        PYTHONIOENCODING="utf-8",
        PATH=os.defpath,
        NO_COLOR="1",
    )
    return env


def stop_windows(proc):
    if proc.poll() is not None:
        return
    killer = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
    result = subprocess.run(
        [str(killer), "/PID", str(proc.pid), "/T", "/F"],
        check=False,
        timeout=10,
        capture_output=True,
    )
    # The writer can exit on a broken pipe between poll() and taskkill.
    # Only accept "process not found" when our process handle confirms exit.
    if result.returncode != 128 or proc.poll() is None:
        result.check_returncode()


def stop(proc):
    if os.name == "nt":
        stop_windows(proc)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait(timeout=10)


def invoke(argv, payload, cwd, env, seconds, cancelled, *, binary=False):
    """Bound stdin and both output pipes under one cancellation deadline."""
    require(type(payload) is bytes and len(payload) <= LIMIT and seconds > 0)
    if cancelled():
        return ("cancelled", b"", b"") if binary else ("cancelled", "", "")
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        shell=False,
        start_new_session=os.name != "nt",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    buffers = [bytearray(), bytearray()]
    overflow = threading.Event()
    stopped = threading.Event()

    def read(stream, target):
        with stream:
            while block := stream.read1(8192):
                if len(target) + len(block) > LIMIT:
                    overflow.set()
                    # Keep the pipe open but stop reading. Closing here would
                    # race Windows taskkill against a broken-pipe exit.
                    stopped.wait()
                    break
                target.extend(block)

    readers = [
        threading.Thread(target=read, args=pair, daemon=True)
        for pair in zip((proc.stdout, proc.stderr), buffers)
    ]
    rejected = threading.Event()

    def write():
        try:
            with proc.stdin:
                proc.stdin.write(payload)
        except OSError:
            rejected.set()

    workers = [*readers, threading.Thread(target=write, daemon=True)]
    end = time.monotonic() + seconds
    try:
        for worker in workers:
            worker.start()
        state = None
        while proc.poll() is None:
            if overflow.is_set():
                state = "output_limit"
            elif cancelled():
                state = "cancelled"
            elif time.monotonic() >= end:
                state = "timeout"
            if state:
                break
            time.sleep(0.05)
    finally:
        try:
            if proc.poll() is None:
                stop(proc)
        finally:
            stopped.set()
    for worker in workers:
        worker.join(2)
        if worker.is_alive():
            raise RuntimeError("unconfirmed worker")
    if overflow.is_set():
        state = "output_limit"
    elif rejected.is_set() and not state and not proc.returncode:
        state = "input_rejected"
    return (
        state or ("failed" if proc.returncode else "ok"),
        *(bytes(b) if binary else bytes(b).decode("utf8", "replace") for b in buffers),
    )


def run_suite(cancelled):
    with tempfile.TemporaryDirectory() as home:
        import sys

        args = [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            (
                "import sys,unittest; sys.path[:0]=[sys.argv[1],sys.argv[1]+'/tests'];"
                "unittest.main(module=None,argv=['tests','test_queue','test_runtime'],verbosity=2)"
            ),
            str(ROOT),
        ]
        state, out, err = invoke(args, b"", home, environment(home), 60, cancelled)
        from .local import compute

        summary = compute(
            "classify", {"text": (out + err).encode()[:LIMIT].decode("utf8", "ignore")}
        )
        # A zero exit alone does not establish that the ten baseline
        # queue/runtime cases actually ran. Never copy arbitrary stderr.
        lines = []
        try:
            counts = compute("triage", {"text": out + "\n" + err})
            require(counts["format"] == "unittest")
            lines = [
                f"Ran {counts['total']} tests",
                f"passed={counts['passed']} skipped={counts['skipped']}",
                f"failed={counts['failed']}",
            ]
            require(counts["passed"] == counts["total"] >= 10)
        except ValueError:
            if state == "ok":
                state = "invalid_evidence"
        return {"status": state, "errors": summary, "summary": lines}


def quota_failure(text):
    """Use error diagnostics, never the contents of a valid model answer."""
    return bool(
        re.search(
            r"\b(?:quota(?:[ _-]+(?:is[ _-]+)?(?:exhausted|exceeded|reached|depleted))"
            r"|(?:insufficient|exceeded)[ _-]+quota|(?:usage|rate)[ _-]+limit(?:ed|[ _-]+(?:reached|exceeded))?"
            r"|resource[ _-]+exhausted|insufficient[ _-]+credits)\b",
            text,
            re.IGNORECASE,
        )
    )


def external(provider, task, cancelled, profile=None, probe=False):
    adapter = ADAPTERS[provider]
    path = shutil.which(adapter.binary)
    if not path or (os.name == "nt" and Path(path).suffix.lower() != ".exe"):
        return {"status": "unavailable"}
    path = str(Path(path).resolve())
    with tempfile.TemporaryDirectory() as home:
        env = environment(home)
        if probe:
            args = ["exec", "--help"] if provider == "codex" else ["--help"]
            payload = b""
        else:
            require(profile is not None and profile.is_dir())
            env["HOME"] = env["USERPROFILE"] = str(profile)
            env["CODEX_HOME"] = str(profile / ".codex")
            args, payload = adapter.args(PROMPTS[task])
        state, out, err = invoke(
            [path, *args],
            payload,
            home,
            env,
            15 if probe else 75,
            cancelled,
            binary=probe,
        )
    if probe:
        return {
            "status": state,
            "help_bytes": len(out) + len(err),
            "stdout_bytes": len(out),
            "stderr_bytes": len(err),
        }
    if state not in ("ok", "failed"):
        return {"status": state}
    if quota_failure(err) or (state == "failed" and quota_failure(out)):
        return {"status": "quota_exhausted"}
    if state != "ok":
        return {"status": state}
    if err.strip():
        return {"status": "needs_review"}
    try:
        answer, usage = adapter.parse(out)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        if quota_failure(out):
            return {"status": "quota_exhausted"}
        return {"status": "needs_review"}
    try:
        require(type(answer) is str and 0 < len(answer.strip()) <= 8192)
        if task == "check":
            require(answer.strip() == "COS_READY")
        require(usage is None or type(usage) is dict)
        metrics = {
            k: v
            for k, v in (usage or {}).items()
            if k in ("input_tokens", "output_tokens", "cached_input_tokens")
        }
        require(all(type(v) is int and v >= 0 for v in metrics.values()))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {"status": "needs_review"}
    return {"status": "ok", "text": answer, "usage": metrics}


def infer(task, model, cancelled):
    import sys

    if not model:
        return {"status": "unavailable"}
    with tempfile.TemporaryDirectory() as home:
        argv = [sys.executable, "-B", "-S", "-m", "compute_lab.inference", task, model]
        state, out, _ = invoke(argv, b"", ROOT, environment(home), 120, cancelled)
    if state != "ok":
        return {"status": state}
    return json.loads(out)
