"""End-to-end local HTTP. The synthetic engine is never enabled by a browser."""
from contextlib import closing, contextmanager, ExitStack
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch

from cognitive_os import ship
from cognitive_os.task_core import Core, dialogue, digest, installation
from cognitive_os.task_core.ollama_bridge import OllamaBridge
from init_instance import initialize
from types import SimpleNamespace


MODEL = "synthetic_qwen_tiny"


@contextmanager
def lab():
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        config = initialize(root / "isolated")
        core = Core(config, "owner")
        for domain in (installation, dialogue):
            core.workflow("owner", domain.FLOW, domain.PROJECT, domain.GOAL)
        until = int(time.time()) + 1200
        env = SimpleNamespace(root=root, core=core, config=config, until=until, calls=[], fault="")
        source = root / "local-source"
        source.mkdir()
        (source / "manifest.bin").write_bytes(f"synthetic-catalog-v1:{MODEL}".encode())
        item = installation.submit_catalog(core, "83"*16, MODEL, until)
        task = item["task"]
        installation.authorize(core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                               until=until, confirmed=True)
        ready = installation.execute(core, task, source)
        installed = installation.review(core, task, attempt=ready["attempt"],
                                        receipt_digest=ready["receipt_digest"], accept=True, confirmed=True)
        installation.set_permission(core, task, model=MODEL, receipt_digest=installed["receipt_digest"],
                                    allowed=True, confirmed=True)
        env.pin = installed["manifest_hash"]
        env.tags = {MODEL + ":latest": env.pin}

        def regrant():
            for allowed in (False, True):
                installation.set_permission(core, task, model=MODEL, receipt_digest=installed["receipt_digest"],
                                            allowed=allowed, confirmed=True)
        env.regrant = regrant

        class Engine(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_json(self, obj):
                data = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/ps":
                    if env.fault == "during_ps":
                        env.fault = "before"
                    if env.fault == "runner" and env.calls:
                        return self.send_json({"models": [{"name": "alias", "size_vram": 0,
                                                           "digest": env.tags[env.calls[-1]["model"]]}]})
                    return self.send_json({"models": []})
                assert self.path == "/api/tags"
                wrong = env.fault == "before" or (env.fault == "after" and env.calls)
                self.send_json({"models": [{"name": tag, "digest": "0"*64 if wrong else pin}
                                           for tag, pin in env.tags.items()]})

            def do_POST(self):
                assert self.path == "/api/chat"
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                env.calls.append(data)
                answer = "回执 " + " / ".join(m["content"] for m in data["messages"] if m["role"] == "user")
                if data["model"] != MODEL + ":latest":
                    answer = "另一份" + answer
                answer = getattr(env, "replies_by_model", {}).get(data["model"], answer)
                self.send_json({**getattr(env, "metrics", {}), "model": data["model"], "done": env.fault != "partial",
                                "message": {"role": "assistant", "content": answer}})

        http, env.url, _, _ = stack.enter_context(ship.workspaces(
            config.parent, root, remote_port=0, observe_performance=False))
        engine = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Engine))
        env.app = http.remote_access.app
        env.engine = OllamaBridge(port=engine.server_port)
        for server in (engine, http):
            thread = Thread(target=server.serve_forever, args=(0.02,))
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)

        def post(operation, status=200, **args):
            origin, key = env.url.split("/#")
            with closing(HTTPConnection(*http.server_address, timeout=5)) as conn:
                conn.request("POST", "/api", json.dumps({"action": "dialogueTask",
                             "args": dict(operation=operation, **args)}),
                             {"Content-Type": "application/json", "Origin": origin, "X-Session": key})
                resp = conn.getresponse()
                body = json.loads(resp.read())
                if resp.status != status:
                    raise AssertionError((resp.status, body))
                return body

        env.post = post
        env.close_http = stack.close
        yield env


class DialogueHTTP(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(lab())
        self.post = self.env.post

    def ready(self, i=1, parent=None):
        info = self.post("submit", request=str(i)*32, thread_id="alpha", prompt="问题"+str(i),
                         deadline=self.env.until, mode="manual", model=MODEL, parent_task=parent)
        auth = self.post("authorize", task=info["task"], pin=info["pin"], fingerprint=info["fingerprint"],
                         until=self.env.until, confirmed=True)
        return dict(task=auth["task"], fingerprint=auth["fingerprint"], revision=auth["revision"], confirmed=True)

    def test_handoff_rechecks_model_generation_without_inference(self):
        from cognitive_os.task_core import handoff
        path = self.env.core.path
        first = self.ready()["task"]
        package = handoff.build_package(path, revision_ref="a"*40)
        self.assertEqual(handoff.verify_package(path, package)["resumable_tasks"], [first])
        self.env.regrant()
        with self.assertRaises(ValueError):
            handoff.verify_package(path, package)
        second = self.ready(2)["task"]
        before = path.read_bytes()
        current = handoff.build_package(path, revision_ref="a"*40)
        result = handoff.verify_package(path, current)
        self.assertEqual(result["needs_authorization"], [first])
        self.assertEqual(result["resumable_tasks"], [second])
        self.assertNotIn(MODEL, str(current))
        self.assertNotIn("问题", str(current))
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(self.env.calls)

    def test_reconcile_lost_registration_by_request_not_repeated_text(self):
        args = dict(prompt="相同文字", thread_id="alpha", deadline=self.env.until)
        first = self.post("submit", request="1"*32, **args)
        second = self.post("submit", request="2"*32, **args)
        self.assertNotEqual(first["task"], second["task"])
        original = self.post("history")["turns"]
        self.assertEqual(original, self.post("history", locate="3"*32)["turns"])
        self.assertEqual(self.post("history", locate="2"*32)["turns"], [first, dict(second, matched_request=True)])
        self.assertEqual(self.post("history", locate="2"*32, thread_id="other")["turns"], [])
        self.assertEqual(self.post("history")["turns"], original)
        for bad in (1, "dlg_" + "1"*32, "z"*32):
            self.post("history", 400, locate=bad)
        self.assertFalse(self.env.calls)

    def test_previously_displayed_permission_cannot_bind_to_new_task(self):
        selection = dict(model=MODEL, generation=self.post("models")["generations"][MODEL])
        self.env.regrant()
        args = dict(request="1"*32, thread_id="alpha", prompt="public", deadline=self.env.until)
        current = dict(model=MODEL, generation=self.post("models")["generations"][MODEL])
        for mode in (dict(mode="auto"), dict(mode="manual", model=MODEL)):
            for bad in (None, selection, dict(current, model="other"), dict(current, extra=True)):
                self.post("submit", 400, **args, **mode, selection=bad)
        self.assertEqual(self.post("history")["turns"], [])
        item = self.post("submit", **args, selection=current)
        self.assertEqual(item, self.post("submit", **args, selection=current))
        self.assertEqual(item["generation"], current["generation"])
        self.assertFalse(self.env.calls)

    def test_host_only_engine_and_two_round_receipts(self):
        execute = self.ready()
        self.post("execute", 400, **execute)
        self.env.app.dialogue_engine = self.env.engine
        for override in (dict(url="http://invalid"), dict(role="owner"), dict(argv=[]), dict(revision=True),
                         dict(fingerprint="b"*64), dict(confirmed=1), dict(messages=[])):
            self.post("execute", 400, **{**execute, **override})
        self.assertFalse(self.env.calls)
        rev = self.post("execute", **execute)
        self.assertEqual((rev["reply"], rev["state"]), ("回执 问题1", "review"))
        self.post("execute", 400, **execute)
        self.post("review", task=rev["task"], attempt=rev["attempt"], artifact_digest=rev["artifact_digest"],
                  confirmed=True, accept=True)
        step = self.ready(2, rev["task"])
        preview = self.post("preview", **{k:v for k,v in step.items() if k != "confirmed"})
        self.assertFalse(preview["omitted"])
        self.assertIsNone(preview["cutoff"])
        self.assertEqual(preview["ancestors"], [rev["task"]])
        self.post("execute", 400, context_digest="0"*64, **step)
        self.assertEqual(len(self.env.calls), 1)
        second = self.post("execute", context_digest=preview["context_digest"], **step)
        self.assertEqual(second["context_digest"], preview["context_digest"])
        self.assertEqual(self.env.calls[-1]["messages"], preview["messages"])
        self.assertEqual(len(self.env.calls), 2)
        payload = self.env.calls[-1]
        self.assertEqual([m["content"] for m in payload["messages"]], ["问题1", "回执 问题1", "问题2"])
        self.assertEqual(second["context_digest"], digest(json.dumps(payload["messages"], sort_keys=True).encode()))
        self.assertFalse(self.env.core.resources("owner"))
        again = Core(self.env.config, "owner")
        self.assertEqual(dialogue.history(again.path, "alpha")[-1], second)

    def test_preview_counts_only_included_utf8_and_reports_cutoff(self):
        base = dict(task="t", state="accepted", model=MODEL, generation=1, thread_id="a", model_receipt="receipt",
                    prompt="问", reply="答", parent_task="1")
        prior = [dict(base, task=str(i), parent_task=str(i+1)) for i in range(1, 10)]
        for size, count, expected in [(1, 17, 51), (12000, 3, 36006)]:
            summary = {}
            with patch.object(dialogue, "inspect_turn", side_effect=[dict(t, reply="答"*size) for t in prior]):
                messages = dialogue.context_messages(None, base, summary=summary)
            self.assertEqual(len(messages), count)
            self.assertEqual(summary, dict(omitted=True, content_bytes=expected,
                             ancestors=[str(i) for i in range(count//2, 0, -1)],
                             cutoff="turns" if count == 17 else "bytes"))

    def test_permission_read_failure_does_not_consume_or_cancel_the_turn(self):
        self.env.app.dialogue_engine = self.env.engine
        task = self.ready()["task"]
        core = self.env.core
        before = core.events(dialogue.OWNER, task)
        with patch.object(dialogue, "require_permission", side_effect=[{}, OSError("read failed")]):
            with self.assertRaises(OSError):
                dialogue.execute_turn(core, task, runner=self.fail, engine=self.env.engine)
        self.assertEqual(core.events(dialogue.OWNER, task), before)
        self.assertEqual(self.post("inspect", task=task)["state"], "queued")
        self.assertFalse(core.resources(dialogue.OWNER))
        self.assertFalse(self.env.calls)

    def test_revision_replaced_before_claim(self):
        self.env.app.dialogue_engine = self.env.engine
        step = self.ready()
        data = self.post("inspect", task=step["task"])
        claim = Core.claim_dispatch

        def renew(core, task, *args, **kwargs):
            core.authorize(dialogue.OWNER, task, dialogue.NODE, data["pin"], self.env.until)
            return claim(core, task, *args, **kwargs)

        with patch.object(Core, "claim_dispatch", renew):
            self.post("execute", 400, **step)
        self.assertEqual(self.post("inspect", task=step["task"])["revision"], 2)
        self.assertFalse(self.env.calls)
        self.assertFalse(self.env.core.resources(dialogue.OWNER))

    def test_history_reads_every_turn_in_one_authority_snapshot(self):
        from unittest.mock import patch
        ids = [self.ready(i)["task"] for i in range(1, 5)]
        import sqlite3
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opened:
            turns = dialogue.history(self.env.core.path, "alpha")
        self.assertEqual([t["task"] for t in turns], ids)
        self.assertEqual(opened.call_count, 1)  # workflow gate and all turns together
        self.assertFalse(self.env.calls)

    def test_regrant_keeps_history_but_refuses_stale_reference_before_storage(self):
        self.env.app.dialogue_engine = self.env.engine
        first = self.post("execute", **self.ready())
        self.post("review", task=first["task"], attempt=first["attempt"], artifact_digest=first["artifact_digest"],
                  confirmed=True, accept=True)
        self.env.regrant()
        path = dialogue._obj_path(self.env.core.path, "prompts", "0"*64).parent
        before = set(path.iterdir())
        self.post("submit", 400, request="2"*32, thread_id="alpha", prompt="stale",
                  deadline=self.env.until, mode="manual", model=MODEL, parent_task=first["task"])
        self.assertEqual(set(path.iterdir()), before)
        self.assertEqual(len(self.post("history")["turns"]), 1)
        self.post("execute", **self.ready(2))
        self.assertEqual(self.env.calls[-1]["messages"], [{"role": "user", "content": "问题2"}])

    def check_fault(self, fault):
        self.env.app.dialogue_engine = self.env.engine
        self.env.fault = fault
        execute = self.ready()
        self.post("execute", 400, **execute)
        self.post("execute", 400, **execute)
        self.assertEqual(len(self.env.calls), int(fault not in ("before", "during_ps")))
        self.assertEqual(self.post("inspect", task=execute["task"])["state"], "unknown")
        self.assertEqual(len(self.env.core.resources("owner")), 2)

    def test_wrong_pin_before_prompt(self):
        self.check_fault("before")

    def test_replaced_before_residency_check_returns(self):
        self.check_fault("during_ps")

    def test_replaced_while_running(self):
        self.check_fault("after")

    def test_chat_residency_uncertain_keeps_leases_without_resending(self):
        with patch("cognitive_os.task_core.ollama_bridge.sleep"):
            self.check_fault("runner")
        self.assertEqual(self.env.calls[0]["keep_alive"], 0)

    def test_incomplete(self):
        self.check_fault("partial")

    def test_engine_measurements_belong_to_one_reply_only(self):
        self.env.app.dialogue_engine = self.env.engine
        self.env.metrics = dict(eval_count=9, eval_duration=500000000, prompt_eval_count=0,
                                load_duration=True, total_duration=-1, prompt_eval_duration=2**53,
                                unrelated="excluded")
        first = self.post("execute", **self.ready())
        self.assertEqual(first["engine_metrics"], {"task.tokens.output": 9, "task.tokens.input": 0,
            "task.decode.duration": 500000000, "task.decode.throughput": 18.0})
        raw = dialogue._obj_path(self.env.core.path, "replies", first["attempt"]).read_bytes()
        self.assertEqual(digest(raw), first["artifact_digest"])
        self.assertNotIn(b"excluded", raw)
        self.env.metrics = dict(eval_count=10, eval_duration=0)
        second = self.post("execute", **self.ready(2))
        self.assertEqual(second["engine_metrics"], {"task.tokens.output": 10, "task.decode.duration": 0})
        self.env.metrics = {}
        self.assertNotIn("engine_metrics", self.post("execute", **self.ready(3)))

    def test_cold_round_trip_then_missing_reply_or_changed_prompt(self):
        from cognitive_os import instance_archive
        self.env.app.dialogue_engine = self.env.engine
        self.env.metrics = dict(eval_count=6, eval_duration=300000000)
        first = self.post("execute", **self.ready())
        self.post("review", task=first["task"], attempt=first["attempt"], artifact_digest=first["artifact_digest"],
                  confirmed=True, accept=True)
        second = self.post("execute", **self.ready(2, first["task"]))
        self.env.close_http()
        root = self.env.root
        source = self.env.config.parent
        anchor = instance_archive.build(source, root / "backup")
        instance_archive.build(root / "backup", root / "restored", anchor)
        import shutil
        path = self.env.core.path
        shutil.copytree(root / "restored/data", root / "live")
        reopened = root / "live" / path.relative_to(source)
        self.assertEqual(dialogue.history(reopened)[0]["engine_metrics"]["task.decode.throughput"], 20)
        with self.env.core._transaction(False) as db:
            spec = json.loads(db.execute("SELECT spec FROM tasks WHERE id=?", (second["task"],)).fetchone()[0])
        prompt = dialogue._obj_path(path, "prompts", spec["input_ref"])
        original = prompt.read_bytes()
        prompt.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            instance_archive.build(source, root / "bad")
        prompt.write_bytes(original)
        dialogue._obj_path(path, "replies", first["attempt"]).unlink()
        with self.assertRaises(ValueError):
            instance_archive.build(source, root / "bad")
        self.assertFalse((root / "bad").exists())
