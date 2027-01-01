"""A3 deterministic local HTTP server verification for OllamaBridge.

Uses a local loopback test HTTP server mimicking Ollama's /api/pull, /api/tags,
/api/generate, and /api/delete endpoints. Explicitly E1/E2 protocol verification;
does not claim real Ollama binary download or 3090 GPU acceptance.
"""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest

from cognitive_os.ollama_adapter import IncompleteText, UnconfirmedModel, UnconfirmedVersion
from cognitive_os.task_core import Core, Request, digest, inspection
from cognitive_os.task_core.ollama_bridge import (
    INFER_NODE, PULL_NODE, OllamaBridge, engine_busy, infer_pin, inspect_pull_selection, pull_pin,
)
from init_instance import initialize


class _FakeOllamaState:
    def __init__(self, expected_digest):
        self.expected_digest = expected_digest
        self.pull_mode = "ok"
        self.raw = {}
        self.tag_digest = expected_digest
        self.infer_mode = "ok"
        self.deleted = []
        self.requests = []
        self.snapshots = []
        self.on_tags = None
        self.inventory = None
        self.pulled = []
        self.interrupt_model = None
        self.residents = []
        self.chat_models = []


def _make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _json(self):
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length)) if length else {}

        def _send_json(self, code, obj):
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def override(self):
            if self.path not in state.raw:
                return False
            raw, missing = state.raw[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw) + missing))
            self.end_headers()
            self.wfile.write(raw)
            return True

        def do_GET(self):
            state.requests.append(self.path)
            if self.override():
                return
            if self.path == "/api/ps":
                return self._send_json(200, state.residents.pop(0) if state.residents else {"models": []})
            if self.path != "/api/tags":
                return self._send_json(404, {})
            if state.on_tags:
                state.on_tags()
            if state.snapshots:
                return self._send_json(200, state.snapshots.pop(0))
            if state.inventory is not None:
                return self._send_json(200, {"models": [
                    dict(name=k, model=k, digest=v) for k, v in state.inventory.items()]})
            return self._send_json(200, {"models": [{"name": state.model, "model": state.model,
                                                      "digest": "sha256:" + state.tag_digest}]})

        def do_POST(self):
            state.requests.append(self.path)
            req = self._json()
            if self.override():
                return
            if self.path == "/api/pull":
                if state.inventory is not None:
                    state.pulled.append(req["model"])
                elif req.get("model") != state.model or state.pull_mode == "http500":
                    return self._send_json(500, {"error": "engine failure"})
                self.send_response(200)
                if state.pull_mode == "chunked":
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for chunk in state.chunks:
                        self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                    return
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                if state.pull_mode == "fragment":
                    state.revoke()
                    self.wfile.write(b'{"status":"pulling')
                    self.wfile.flush()
                    state.release.wait(8)
                    return
                lines = [
                    {"status": "pulling manifest"},
                    {"status": "pulling layer", "completed": 40, "total": 100},
                    {"status": "pulling layer", "completed": 100, "total": 100},
                ]
                if state.pull_mode == "layers":
                    lines = state.lines
                elif state.pull_mode == "stream_error":
                    lines.append({"error": "connection reset"})
                elif state.pull_mode == "truncated" or req["model"] == state.interrupt_model:
                    pass
                else:
                    if state.inventory is not None:
                        state.inventory[req["model"]] = state.expected_digest
                    lines.extend([
                        {"status": "verifying sha256 digest"},
                        {"status": "success"},
                    ])
                for item in lines:
                    self.wfile.write((json.dumps(item) + "\n").encode())
                    self.wfile.flush()
                return
            if self.path == "/api/chat":
                state.chat_models.append(req["model"])
                return self._send_json(200, {"model": req["model"], "done": True,
                                             "message": {"role": "assistant", "content": "synthetic reply"}})
            if self.path == "/api/generate":
                state.keep_alive = req.get("keep_alive")
                if state.infer_mode == "wrong_model":
                    return self._send_json(200, {"model": "other:1b", "response": "hi", "done": True})
                if state.infer_mode == "incomplete":
                    return self._send_json(200, {"model": req["model"], "response": "partial", "done": False})
                return self._send_json(200, {
                    "model": req["model"], "response": "deterministic-ok", "done": True, "eval_count": 7,
                })
            self._send_json(404, {"error": "not found"})

        def do_DELETE(self):
            req = self._json()
            if self.path == "/api/delete":
                state.deleted.append(req.get("name", req.get("model")))
                if self.override():
                    return
                return self._send_json(200, {})
            self._send_json(404, {"error": "not found"})

    return Handler


class A3OllamaBridgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "a3_instance")
        self.core = Core(self.config, "owner", slots=1)
        self.core.workflow("owner", "ollama_install_v1", "models", "pull")
        self.core.workflow("owner", "ollama_infer_v1", "chat", "generate")
        self.until = int(time.time()) + 1200
        self.model = "qwen3.5:9b"
        self.digest = digest(b"pinned-ollama-manifest-v1")
        self.state = _FakeOllamaState(self.digest)
        self.state.model = self.model
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.thread = Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.bridge = OllamaBridge("127.0.0.1", self.server.server_address[1])

    def _ready_pull(self, req_id, *, max_attempts=1):
        spec = json.dumps({"model": self.model, "digest": self.digest}, sort_keys=True).encode()
        task = self.core.submit("owner", req_id, Request(
            "ollama_install_v1", "model.install.v1", "pull_" + req_id, digest(spec), self.until, max_attempts=max_attempts))
        self.core.authorize("owner", task, PULL_NODE, pull_pin(self.model, self.digest), self.until)
        return task, spec

    def _ready_infer(self, req_id, prompt=b"hello"):
        task = self.core.submit("owner", req_id, Request(
            "ollama_infer_v1", "gpu.text.v1", "inf_" + req_id, digest(prompt), self.until))
        self.core.authorize("owner", task, INFER_NODE, infer_pin(self.model, self.digest), self.until)
        return task, prompt

    def _batch(self):
        self.state.inventory = {}
        selected = []
        for i in range(5):
            self.model = f"synthetic{i}:1b"
            task, _ = self._ready_pull(f"batch{i}")
            with inspection.readonly(self.core.path) as db:
                fp, rev = db.execute("SELECT fingerprint,revision FROM tasks WHERE id=?", (task,)).fetchone()
            selected.append(dict(task=task, model=self.model, digest=self.digest, revision=rev, fingerprint=fp))
        return selected

    def test_batch_disconnect_and_explicit_resume_untouched_only(self):
        items = self._batch()
        models = [i["model"] for i in items]
        tasks = [i["task"] for i in items]
        self.state.interrupt_model = models[1]
        run = dict(confirmed=True, stop=lambda: False)
        with self.assertRaisesRegex(ValueError, "without success"):
            self.bridge.pull_selected(self.core, items, **run)
        self.assertEqual(self.state.pulled, models[:2])
        reopened = Core(self.config, "owner")
        self.assertEqual([reopened.status("owner", t)["state"] for t in tasks],
                         ["review", "unknown", "queued", "queued", "queued"])
        before = list(self.state.requests)
        frozen = reopened.path.read_bytes()
        check = inspect_pull_selection(reopened, items)
        self.assertTrue(check["read_only"] and check["engine_busy"])
        self.assertEqual(check["candidate_tail"], [])
        self.assertEqual([r["reason"] for r in check["items"]], ["attempted"]*2 + ["untouched"]*3)
        self.assertEqual([r["state"] for r in check["items"]], ["review", "unknown"] + ["queued"]*3)
        self.assertEqual(reopened.path.read_bytes(), frozen)
        self.assertEqual(self.bridge.pull_selected(reopened, items[2:], **run)["reason"], "engine_busy")
        self.assertEqual(self.state.requests, before)
        attempt = reopened.status("owner", tasks[1])["current_attempt"]
        record = reopened.attempt_record("owner", tasks[1], attempt)
        reopened.confirm_stopped("owner", tasks[1], attempt, session=record["session_ref"],
                                 evidence_hash=digest(b"fixture stopped"), verified_stopped=True)
        self.assertEqual(inspect_pull_selection(reopened, items)["candidate_tail"], tasks[2:])
        self.assertEqual(self.state.requests, before)
        with self.assertRaises(PermissionError):
            self.bridge.pull_selected(reopened, items, **run)
        self.assertEqual(self.bridge.pull_selected(reopened, items[2:], **run),
                         dict(reason="complete", review=tasks[2:], remaining=[]))
        self.assertEqual(self.state.pulled, models)

    def test_reopen_selection_never_skips_changed_expired_or_out_of_order_rows(self):
        from unittest.mock import patch
        items = self._batch()
        self.assertEqual(inspect_pull_selection(self.core, items)["candidate_tail"], [i["task"] for i in items])
        with patch("time.time", return_value=self.until):
            report = inspect_pull_selection(self.core, items)
            self.assertFalse(report["candidate_tail"])
            self.assertTrue(all(r["reason"] == "blocked" for r in report["items"]))
        for bad in ([], items[::-1], [items[1]]*2, [dict(items[0], revision=True)],
                    [dict(items[0], model="different:1b")], [dict(items[0], revision=2)],
                    [dict(items[0], fingerprint="0"*64)]):
            with self.assertRaises((ValueError, PermissionError)):
                inspect_pull_selection(self.core, bad)
        mid = items[2]
        self.core.authorize("owner", mid["task"], PULL_NODE, pull_pin(mid["model"], self.digest), self.until)
        report = inspect_pull_selection(self.core, items)
        self.assertFalse(report["candidate_tail"])
        self.assertEqual(report["items"][2]["reason"], "changed")
        self.assertEqual(report["items"][2]["selected_revision"], 1)
        self.assertEqual(report["items"][2]["revision"], 2)
        self.assertFalse(self.state.requests)
        items[2] = dict(mid, revision=2)
        self.bridge.pull_selected(self.core, [items[1]], confirmed=True, stop=lambda: False)
        self.assertFalse(inspect_pull_selection(self.core, items)["candidate_tail"])
        self.assertEqual(self.state.pulled, [items[1]["model"]])
        with self.core._transaction() as db:
            db.execute("UPDATE tasks SET current_attempt=NULL WHERE id=?", (items[1]["task"],))
        with self.assertRaises(ValueError):
            inspect_pull_selection(self.core, items)

    def test_only_host_can_bind_selection_to_single_workspace_snapshot(self):
        from unittest.mock import patch
        from cognitive_os.task_core.workspace import CoreWorkspace, MixedAuthority
        items = self._batch()
        app = CoreWorkspace(self.core.path)
        for action in ("snapshot", "bind_pull_selection"):
            with self.assertRaises(MixedAuthority):
                app.local_request(action, dict(selected=items))
        self.assertNotIn("pull_selection", app.snapshot()["workbench"])
        app.bind_pull_selection(items)
        with patch.object(inspection, "readonly", wraps=inspection.readonly) as read:
            view = app.snapshot()["workbench"]["pull_selection"]
            self.assertEqual(read.call_count, 1)
        self.assertEqual(view, inspect_pull_selection(self.core, items))
        self.assertNotIn(items[0]["digest"], str(view))
        self.assertNotIn(items[0]["fingerprint"], str(view))
        with self.core._transaction() as db:
            db.execute("UPDATE grants SET pin=? WHERE task=?", ("0"*64, items[-1]["task"]))
        snapshot = app.snapshot()
        self.assertEqual(snapshot["workbench"]["pull_selection"], {"unavailable": True})
        self.assertEqual(len(snapshot["tasks"]), 5)
        app.bind_pull_selection(None)
        self.assertNotIn("pull_selection", app.snapshot()["workbench"])
        self.assertFalse(self.state.requests)

    def test_batch_preflight_and_stop(self):
        items = self._batch()
        for selection, consent in [(items, False), (items[::-1], True), (items + items, True),
                                   (items[:4]+[items[0]], True),
                                   ([dict(items[0], model="external.invalid/model:1b")], True),
                                   ([dict(items[0], model="model:1b-cloud")], True),
                                   (items[:4]+[dict(items[4], fingerprint="0"*64)], True)]:
            with self.assertRaises((ValueError, PermissionError)):
                self.bridge.pull_selected(self.core, selection, confirmed=consent, stop=lambda: False)
        self.assertFalse(self.state.requests)
        self.state.inventory[items[0]["model"]] = self.digest
        self.assertEqual(self.bridge.pull_selected(self.core, items, confirmed=True,
                                                   stop=lambda: False)["reason"], "already_present")
        self.state.inventory.clear()
        result = self.bridge.pull_selected(self.core, items, confirmed=True, stop=lambda: bool(self.state.pulled))
        self.assertEqual(result, dict(reason="stopped", review=[items[0]["task"]],
                                      remaining=[i["task"] for i in items[1:]]))
        self.assertEqual(self.state.pulled, [items[0]["model"]])

    def test_batch_stop_during_either_inventory_never_posts(self):
        items = self._batch()
        for index in (1, 2):
            self.state.requests.clear()
            result = lambda: self.bridge.pull_selected(
                self.core, items, confirmed=True, stop=lambda: len(self.state.requests) >= index)
            if index == 1:
                self.assertEqual(result()["reason"], "stopped")
                self.assertFalse(engine_busy(self.core.path))
            else:
                with self.assertRaises(InterruptedError):
                    result()
                self.assertTrue(engine_busy(self.core.path))
            self.assertEqual(self.state.requests, ["/api/tags"] * index)
            self.assertFalse(self.state.pulled)
            states = [self.core.status("owner", item["task"])["state"] for item in items]
            self.assertEqual(states, ["queued" if index == 1 else "unknown"] + ["queued"]*4)

    def test_batch_manifest_errors_before_network_and_disconnect_during_throttle(self):
        layer = {"digest": "sha256:" + "2"*64, "size": 180,
                 "mediaType": "application/vnd.ollama.image.model"}
        raw = json.dumps({"config": {"digest": "sha256:" + "1"*64, "size": 20}, "layers": [layer]}).encode()
        self.digest = digest(raw)
        items = self._batch()
        first, last = items[0]["task"], items[-1]["task"]
        def run(manifests):
            return self.bridge.pull_selected(self.core, items, confirmed=True, stop=lambda: False,
                                             manifests=manifests)
        for bad in ({last: (b"changed", 200)}, {last: (raw, 201)}, {first: None}, {"other": (raw, 200)}):
            with self.assertRaises(ValueError):
                run(bad)
        self.assertFalse(self.state.requests)
        self.state.pull_mode = "layers"
        self.state.lines = [dict(status="pulling layer", digest=layer["digest"], total=180, completed=n)
                            for n in (10, 20, 75)]
        with self.assertRaisesRegex(ValueError, "without success"):
            run({first: (raw, 200)})
        self.assertEqual(self.state.pulled, [items[0]["model"]])
        snapshot = inspection.jobs(self.core.path, installs_only=True)
        self.assertEqual(snapshot[0]["last_download"], dict(phase="downloading", completed=75, total=200))
        self.assertTrue(all(not i["last_download"] and i["state"] == "queued" for i in snapshot[1:]))

    def test_repeated_pull_frames_keep_lease_live_and_detect_cancellation(self):
        from unittest.mock import patch
        task, raw = self._ready_pull("repeated")
        self.state.pull_mode = "layers"
        self.state.lines = [dict(status="pulling layer")] * 6
        seen = []
        clock = [0.0]
        def observe(ticket, session, status):
            seen.append(status)
            if len(seen) == 1:
                clock[0] += 1.1
                clock.append(time.time_ns())
            elif len(seen) == 3:
                self.core.recover("owner", clock[1])
                self.assertEqual(self.core.status("owner", task)["state"], "running")
                self.core.cancel("owner", task)
                clock[0] += 1.1
        with patch("cognitive_os.task_core.ollama_bridge.monotonic", new=lambda: clock[0]):
            with self.assertRaises(PermissionError):
                self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=raw, hook=observe)
        self.assertEqual(len(seen), 3)
        self.assertEqual(self.core.status("owner", task)["state"], "cancel_requested")
        self.assertEqual(self.state.requests, ["/api/tags", "/api/pull"])
        self.assertTrue(engine_busy(self.core.path))

    def test_chunked_pull_requires_complete_transfer_even_after_success(self):
        from http.client import IncompleteRead
        self.state.pull_mode = "chunked"
        self.state.chunks = [b'{"status":"pull', b'ing layer"}\n{"status":"succ', b'ess"}\n', b'']
        task, raw = self._ready_pull("complete")
        result = self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                       input_bytes=raw)
        self.assertEqual(result["state"], "review")
        self.state.chunks.pop()
        task, raw = self._ready_pull("incomplete")
        with self.assertRaises(IncompleteRead):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                  input_bytes=raw)
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertEqual(self.state.requests.count("/api/pull"), 2)
        self.assertTrue(engine_busy(self.core.path))

    def test_pull_frame_bound_applies_across_and_within_body_reads(self):
        from cognitive_os.ollama_adapter import MAX_LINE_BYTES, pull_frames
        class Body:
            length = 0
            def __init__(self, *chunks):
                self.chunks = iter(chunks)

            def read1(self, limit):
                chunk = next(self.chunks, b"")
                assert len(chunk) <= limit
                return chunk

        frames = []
        prefix = b" " * (MAX_LINE_BYTES-1)
        body = Body(prefix, b"\n{", b"}\n\n")
        self.assertEqual(list(pull_frames(body, frames.append)), [prefix+b"\n", b"{}\n", b"\n"])
        self.assertEqual(frames, [False, False])
        for parts in ((prefix, b"x\n"), (b"a\npartial",), (prefix, b"x", b"\n")):
            with self.assertRaises(ValueError):
                list(pull_frames(Body(*parts), frames.append))

    def test_legacy_deadline_during_partial_line_or_before_eof_never_replays(self):
        from unittest.mock import MagicMock, patch
        from cognitive_os import studio_install
        model = next(iter(studio_install.LOCAL_TEXT))
        for partial in (True, False):
            conn = MagicMock()
            response = conn.getresponse.return_value
            response.status = 200
            response.length = 0
            clock = [0]
            def read(_):
                if partial:
                    clock[0] = 7200
                    return b'{"status":"pull'
                if response.read1.call_count == 1:
                    return b'{"status":"success"}\n'
                clock[0] = 7200
                return b''
            response.read1.side_effect = read
            with patch.object(studio_install, "HTTPConnection", return_value=conn), \
                    patch.object(studio_install.time, "monotonic", side_effect=lambda: clock[0]):
                with self.assertRaisesRegex(ValueError, "超过时限"):
                    studio_install.pull(model)
            self.assertEqual(response.read1.call_count, 1 if partial else 2)
            conn.request.assert_called_once()
            conn.close.assert_called_once()

    def test_fragment_observes_revocation_without_waiting_for_newline(self):
        from unittest.mock import patch
        task, raw = self._ready_pull("fragment")
        release = Event()
        self.state.pull_mode = "fragment"
        self.state.revoke = lambda: self.core.cancel("owner", task)
        self.state.release = release
        with patch("cognitive_os.task_core.ollama_bridge.monotonic", side_effect=[0, 1.2]), \
                patch.object(self.core, "heartbeat", wraps=self.core.heartbeat) as renew, \
                ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.bridge.pull_task, self.core, task, model=self.model,
                                 expected_digest=self.digest, input_bytes=raw)
            try:
                with self.assertRaisesRegex(PermissionError, "no longer authorized"):
                    future.result(timeout=3)
            finally:
                release.set()
            renew.assert_not_called()
        self.assertEqual(self.core.status("owner", task)["state"], "cancel_requested")
        self.assertEqual(self.state.requests, ["/api/tags", "/api/pull"])
        self.assertTrue(engine_busy(self.core.path))

    def test_blank_pull_frames_notice_cancel_without_renewal(self):
        from unittest.mock import patch
        task, raw = self._ready_pull("whitespace")
        self.state.raw["/api/pull"] = (b'{"status":"pulling layer"}\n  \r\n\n', 0)
        def cancel(*_):
            self.core.cancel("owner", task)
        with patch("cognitive_os.task_core.ollama_bridge.monotonic", side_effect=[0, 0, 1.2, 2.4]), \
                patch.object(self.core, "heartbeat", wraps=self.core.heartbeat) as renew:
            with self.assertRaisesRegex(PermissionError, "no longer authorized"):
                self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=raw, hook=cancel)
            renew.assert_not_called()
        self.assertEqual(self.core.status("owner", task)["state"], "cancel_requested")
        self.assertTrue(engine_busy(self.core.path))

    def test_unrecognized_pull_prefix_never_renews_or_reports_a_download(self):
        from unittest.mock import patch
        task, raw = self._ready_pull("prefix")
        layer = "sha256:" + "a"*64
        self.state.pull_mode = "layers"
        self.state.lines = [dict(status=s, digest=layer, total=100, completed=42) for s in (
            "pullingError", "pulling ", "pulling failed", "pulling bbbbbbbbbbbb", "pulling aaaaaaaaaaaa",
            "pulling aaaaaaaaaaaa", "pulling")]
        observed = []
        def observe(*args):
            state = inspection.jobs(self.core.path, installs_only=True)[0]
            observed.append((renew.call_count, state["phase"]))
        with patch("cognitive_os.task_core.ollama_bridge.monotonic", side_effect=range(8)), \
                patch.object(self.core, "heartbeat", wraps=self.core.heartbeat) as renew:
            with self.assertRaisesRegex(ValueError, "without success"):
                self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=raw, hook=observe)
        self.assertEqual(observed, [(0, "manifest_check")]*4 + [(n, "downloading") for n in (1, 2, 3)])
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertTrue(engine_busy(self.core.path))

    def test_nonprogress_does_not_postpone_lease_refresh_on_valid_pull(self):
        from unittest.mock import patch
        task, raw = self._ready_pull("mixed")
        self.state.raw["/api/pull"] = (b'{"status":"waiting"}\n \n{"status":"pulling layer"}\n', 0)
        observed = []
        with patch("cognitive_os.task_core.ollama_bridge.monotonic", side_effect=[0, 1.1, 1.2, 1.3]), \
                patch.object(self.core, "heartbeat", wraps=self.core.heartbeat) as renew:
            with self.assertRaisesRegex(ValueError, "without success"):
                self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=raw, hook=lambda *_: observed.append(renew.call_count))
        self.assertEqual(observed, [0, 1])
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertTrue(engine_busy(self.core.path))

    def test_batch_grant_changed_during_inventory(self):
        items = self._batch()
        first = items[0]
        self.state.on_tags = lambda: self.core.authorize(
            "owner", first["task"], PULL_NODE, pull_pin(first["model"], self.digest), self.until)
        with self.assertRaisesRegex(PermissionError, "stale grant revision"):
            self.bridge.pull_selected(self.core, items, confirmed=True, stop=lambda: False)
        self.assertFalse(self.state.pulled)

    def test_timeline_redacts_unbound_wrong_capability_and_damaged_counts(self):
        from cognitive_os.task_core import control, event
        task, spec = self._ready_pull("history")
        other, _ = self._ready_infer("foreign")
        ticket = self.core.claim(task, PULL_NODE, pull_pin(self.model, self.digest))
        self.core.dispatch(ticket, PULL_NODE, pull_pin(self.model, self.digest), spec, "session")
        raw = json.dumps(dict(phase="downloading", completed=12, total=20))
        with self.core._transaction() as db:
            event(db, task, "install_progress", None, raw)
            event(db, other, "install_progress", ticket.attempt, raw)
            for damaged in ("private", raw.replace("12", "true"), raw.replace("12", "21"),
                            raw.replace("12", '11, "completed": 12'), raw[:-1]+', "private":1}'):
                event(db, task, "install_progress", ticket.attempt, damaged)
        for handle in (task, other):
            page = control.command(self.core.path, dict(operation="timeline", task=handle))
            if handle == other:
                self.assertNotIn(ticket.attempt, str(page))
            self.assertNotIn("private", str(page))
            self.assertTrue(all("progress" not in e for e in page["events"]))

    def test_layer_totals_are_pinned_not_per_layer_and_persist_after_disconnect(self):
        small = {"digest": "sha256:" + "1"*64, "size": 20}
        large = {"digest": "sha256:" + "2"*64, "size": 180,
                 "mediaType": "application/vnd.ollama.image.model"}
        raw = json.dumps({"config": small, "layers": [large, large]}).encode()
        self.digest = self.state.tag_digest = digest(raw)
        task, spec = self._ready_pull("layers")
        self.state.pull_mode = "layers"

        def chunk(item, n):
            return dict(status="pulling layer", digest=item["digest"], total=item["size"], completed=n)

        self.state.lines = [dict(status="pulling layer", total=900, completed=900),
                            chunk(large, 180), chunk(large, 40), chunk(small, True),
                            chunk(small, 20)]
        with self.assertRaises(ValueError):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                  input_bytes=spec, manifest_bytes=b"changed", expected_size=200)
        with self.assertRaisesRegex(ValueError, "wrong catalog size"):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                  input_bytes=spec, manifest_bytes=raw, expected_size=201)
        self.assertFalse(engine_busy(self.core.path))
        with self.assertRaisesRegex(ValueError, "without success"):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                  input_bytes=spec, manifest_bytes=raw, expected_size=200)
        reopened = Core(self.config, "owner")
        records = [json.loads(e[4]) for e in reopened.events("owner", task) if e[2] == "install_progress"]
        self.assertEqual([r["completed"] for r in records if r["phase"] == "downloading"], [None, 180, 200])
        from cognitive_os.task_core import control
        history = control.command(reopened.path, dict(operation="timeline", task=task))
        self.assertEqual(history["state"], "unknown")
        self.assertEqual([e["progress"] for e in history["events"] if e["kind"] == "install_progress"],
                         records[::-1])
        self.assertNotIn(self.digest, str(history))
        snapshot = inspection.jobs(reopened.path, installs_only=True)[0]
        self.assertEqual(snapshot["phase"], "unknown")
        self.assertEqual(snapshot["progress"], dict(phase="downloading", completed=200, total=200))
        self.assertTrue(engine_busy(reopened.path))
        self.assertIsNone(self.bridge.pull_task(reopened, task, model=self.model, expected_digest=self.digest,
                                                input_bytes=spec, manifest_bytes=raw, expected_size=200))

    def test_last_partial_bytes_survive_throttling_and_engine_check_disconnect(self):
        layer = {"digest": "sha256:" + "2"*64, "size": 180,
                 "mediaType": "application/vnd.ollama.image.model"}
        raw = json.dumps({"config": {"digest": "sha256:" + "1"*64, "size": 20}, "layers": [layer]}).encode()
        self.digest = self.state.tag_digest = digest(raw)
        task, spec = self._ready_pull("partial")
        self.state.pull_mode = "layers"
        self.state.lines = [dict(status="pulling layer", digest=layer["digest"], total=180, completed=n)
                            for n in (10, 42, 21, 110)]
        self.state.lines.append(dict(status="verifying sha256 digest"))
        with self.assertRaisesRegex(ValueError, "without success"):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                  input_bytes=spec, manifest_bytes=raw, expected_size=200)
        snapshot, = inspection.jobs(Core(self.config, "owner").path, installs_only=True)
        self.assertEqual(snapshot["phase"], "unknown")
        self.assertEqual(snapshot["progress"], dict(phase="engine_verifying", completed=None, total=None))
        self.assertEqual(snapshot["last_download"], dict(phase="downloading", completed=110, total=200))
        self.assertTrue(engine_busy(self.core.path))

    def test_unpinned_layer_bytes_are_not_a_model_percentage(self):
        task, spec = self._ready_pull("phase_only")
        self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest, input_bytes=spec)
        records = [json.loads(e[4]) for e in self.core.events("owner", task) if e[2] == "install_progress"]
        self.assertIn("engine_verifying", [r["phase"] for r in records])
        self.assertTrue(all(r["total"] is None for r in records))

    def test_legacy_adapter_and_pull_require_whole_unambiguous_responses(self):
        from unittest.mock import patch
        from cognitive_os import ollama_adapter, studio_install, studio_tools
        model = next(iter(studio_install.LOCAL_TEXT))
        with patch.object(ollama_adapter, "PORT", self.server.server_address[1]):
            for raw, missing in ((b'{"models":[]}', 3), (b'{"models":null,"models":[]}', 0),
                                 (b'{"models":[{"size":1e400}]}', 0)):
                self.state.raw["/api/tags"] = (raw, missing)
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    ollama_adapter.request_json("/api/tags")
                with self.subTest(raw=raw, studio=True), self.assertRaises(ValueError):
                    studio_tools.api("/api/tags")
            success = b'{"status":"success"}\n'
            for raw, missing in ((success, 4), (success[:-1], 0), (success + success, 0),
                                 (success + b'{"error":"late"}\n', 0),
                                 (b'{"status":"failed","status":"success"}\n', 0)):
                self.state.raw["/api/pull"] = (raw, missing)
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    studio_install.pull(model)
            self.state.raw["/api/pull"] = (success, 0)
            studio_install.pull(model)
            self.assertEqual(self.state.requests.count("/api/pull"), 6)

    def test_duplicate_inventory_before_pull_never_posts(self):
        task, raw = self._ready_pull("ambiguous_tags")
        self.state.raw["/api/tags"] = (b'{"models":null,"models":[]}', 0)
        with self.assertRaises(ValueError):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest, input_bytes=raw)
        self.assertEqual(self.state.requests, ["/api/tags"])
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")

    def interrupted_success(self, body, missing):
        task, raw = self._ready_pull("partial_success")
        self.state.raw["/api/pull"] = (body, missing)
        with self.assertRaises(ValueError):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest, input_bytes=raw)
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertTrue(engine_busy(self.core.path))
        self.assertEqual(self.state.requests, ["/api/tags", "/api/pull"])

    def test_short_body_after_success(self):
        self.interrupted_success(b'{"status":"success"}\n', 8)

    def test_undelimited_success(self):
        self.interrupted_success(b'{"status":"success"}', 0)

    def test_ambiguous_success(self):
        self.interrupted_success(b'{"status":"error","status":"success"}\n', 0)

    def test_short_generation_body_even_when_json_parses(self):
        task, prompt = self._ready_infer("short_body")
        body = json.dumps(dict(model=self.model, response="synthetic", done=True)).encode()
        self.state.raw["/api/generate"] = (body, 5)
        with self.assertRaises(ValueError):
            self.bridge.infer_task(self.core, task, model=self.model, expected_digest=self.digest, prompt_bytes=prompt)
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertTrue(engine_busy(self.core.path))
        self.assertEqual(self.state.requests.count("/api/generate"), 1)

    def test_process_fault_before_dispatch_commit_leaves_no_partial_model_lease(self):
        from unittest.mock import patch
        task, spec = self._ready_pull("interrupted_pull")
        inference, prompt = self._ready_infer("interrupted_infer")
        dispatch = self.core._dispatch

        def interrupt(*args):
            self.assertTrue(dispatch(*args))
            raise OSError("interrupted before commit")

        for name, operation, data in ((task, self.bridge.pull_task, dict(input_bytes=spec)),
                                      (inference, self.bridge.infer_task, dict(prompt_bytes=prompt))):
            history = self.core.events("owner", name)
            with patch.object(self.core, "_dispatch", interrupt), self.assertRaises(OSError):
                operation(self.core, name, model=self.model, expected_digest=self.digest, **data)
            self.assertFalse(self.state.requests)
            self.assertEqual(self.core.status("owner", name)["state"], "queued")
            self.assertEqual(self.core.events("owner", name), history)
            self.assertFalse(self.core.resources("owner"))
        state, _ = self.bridge.infer_task(self.core, inference, model=self.model,
                                          expected_digest=self.digest, prompt_bytes=prompt)
        self.assertEqual(state["state"], "review")
        self.assertEqual(self.state.requests.count("/api/generate"), 1)

    def test_bad_local_inputs_cannot_consume_attempts_or_hold_engine(self):
        task, payload = self._ready_pull("precheck_pull")
        inference, prompt = self._ready_infer("precheck_infer")
        invalid, raw = self._ready_infer("malformed", b"\xff")
        before = self.core.path.read_bytes()
        for model, data in ((self.model, bytearray(payload)), ("xx:cloud", b"{}"),
                            ("other:1b", json.dumps({"model":"other:1b", "digest":self.digest},
                                                   sort_keys=True).encode())):
            with self.assertRaises((ValueError, PermissionError, UnconfirmedVersion)):
                self.bridge.pull_task(self.core, task, model=model, expected_digest=self.digest,
                                      input_bytes=data)
        for name, model, data, error in ((invalid, self.model, raw, UnicodeDecodeError),
                                         (inference, self.model, b"other", PermissionError),
                                         (inference, "xx:cloud", prompt, UnconfirmedVersion)):
            with self.assertRaises(error):
                self.bridge.infer_task(self.core, name, model=model, expected_digest=self.digest,
                                       prompt_bytes=data)
        self.assertFalse(self.state.requests)
        self.assertEqual(self.core.path.read_bytes(), before)
        self.assertFalse(engine_busy(self.core.path))
        for name in (task, inference, invalid):
            self.assertIsNone(self.core.status("owner", name)["current_attempt"])
        state, _ = self.bridge.infer_task(self.core, inference, model=self.model,
                                          expected_digest=self.digest, prompt_bytes=prompt)
        self.assertEqual(state["state"], "review")
        self.assertEqual(self.state.requests.count("/api/generate"), 1)

    def test_first_install_requires_exact_postflight(self):
        task, spec = self._ready_pull("first")
        self.state.snapshots = [{"models": []}]
        result = self.bridge.pull_task(self.core, task, model=self.model,
                                       expected_digest=self.digest, input_bytes=spec)
        self.assertEqual(result["state"], "review")
        self.assertEqual(self.state.requests, ["/api/tags", "/api/pull", "/api/tags"])

    def test_locality_metadata_and_sizes_must_be_unambiguous_in_both_catalogs(self):
        from unittest.mock import patch
        from cognitive_os import ollama_adapter as adapter, studio_tools
        row = dict(name=self.model, digest=self.digest, size=123, remote_host="", remote_model="")
        for wrong in (dict(remote_host=False), dict(remote_model=[]), dict(remote_host=0),
                      dict(remote_model={}), dict(size=True), dict(size=0.5), dict(size=2**53)):
            snapshot = {"models":[dict(row, **wrong)]}
            with self.subTest(wrong=wrong), patch.object(adapter, "request_json", return_value=snapshot):
                self.assertEqual(adapter.status()["installed"], [])
                self.assertNotEqual(adapter.status(import_target=self.model)["api"], "ready")
            with self.subTest(bridge=wrong), patch.object(self.bridge, "_request_json", return_value=snapshot):
                with self.assertRaises(UnconfirmedVersion):
                    self.bridge._verify_model_digest(self.model, self.digest, allow_absent=True)
        with patch.object(adapter, "request_json", return_value={"models":[row]}):
            self.assertEqual(adapter.status()["installed"][0]["bytes"], 123)
        for wrong in (dict(remote_host=False), dict(remote_model={}), dict(error="")):
            meta = dict(capabilities=["completion"], **wrong)
            with patch.object(adapter, "_check_target"), patch.object(adapter, "request_json", return_value=meta):
                with self.assertRaises(UnconfirmedVersion):
                    adapter.model_details(self.model)
            with patch.object(studio_tools, "catalog", return_value=[row]), patch.object(studio_tools, "api", return_value=meta):
                with self.assertRaises(ValueError):
                    studio_tools.describe("text", self.model)

    def test_bad_generation_count_never_becomes_receipt_metadata(self):
        for n, value in enumerate((True, -1, 0.5, 2**53, {"private":"text"}, 0, 42)):
            task, prompt = self._ready_infer(f"counts{n}")
            reply = dict(model=self.model, response="ok", done=True, eval_count=value)
            self.state.raw["/api/generate"] = json.dumps(reply).encode(), 0
            status, output = self.bridge.infer_task(self.core, task, model=self.model,
                                                    expected_digest=self.digest, prompt_bytes=prompt)
            self.assertEqual(status["state"], "review")
            self.assertEqual(json.loads(output)["eval_count"], value if n >= 5 else None)
            self.assertNotIn(b"private", output)

    def test_plain_text_only_receipts_are_reusable_utf8(self):
        from cognitive_os import ollama_adapter as adapter, studio_tools
        good = dict(model=self.model, done=True, done_reason="stop")
        answer = "原文 🧭"
        def chat(**overrides):
            payload = dict(good, message=dict(role="assistant", content=answer, tool_calls=[]))
            payload["message"].update(overrides)
            self.state.raw["/api/chat"] = json.dumps(payload).encode(), 0
            return self.bridge.chat(self.model, self.digest, [dict(role="user", content="test")],
                                    before_send=lambda: None)
        self.assertEqual(chat(), answer)
        outer = dict(good, message=dict(role="assistant", content=answer), tool_calls=[{}])
        self.state.raw["/api/chat"] = json.dumps(outer).encode(), 0
        with self.assertRaises(IncompleteText):
            self.bridge.chat(self.model, self.digest, [dict(role="user", content="test")],
                             before_send=lambda: None)
        for bad in (dict(error=""), dict(remote_host="remote"), dict(remote_model=False)):
            with self.assertRaises(IncompleteText):
                chat(**bad)
        for calls in (None, False, {}, "", [{"function": {}}]):
            with self.assertRaises(IncompleteText):
                chat(tool_calls=calls)
        with self.assertRaises(IncompleteText):
            chat(content="bad\udfff")
        for bad in (dict(response="prefix\ud800"), dict(response="partial", tool_calls=[{}])):
            response = dict(good, **bad)
            with self.assertRaises(IncompleteText):
                adapter._completion(response, self.model)
            with self.assertRaises(studio_tools.FinishedTextError):
                studio_tools.text_result(response)
        self.state.raw["/api/generate"] = json.dumps(dict(good, response="bad\ud800")).encode(), 0
        task, prompt = self._ready_infer("unencodable")
        with self.assertRaises(IncompleteText):
            self.bridge.infer_task(self.core, task, model=self.model, expected_digest=self.digest,
                                   prompt_bytes=prompt)
        self.assertEqual(self.state.requests.count("/api/generate"), 1)
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertTrue(engine_busy(self.core.path))

    def test_remote_marker_on_reply_never_confirms_local_inference(self):
        from cognitive_os import ollama_adapter as adapter
        for n, wrong in enumerate((dict(remote_host="remote"), dict(remote_model=False), dict(error=""))):
            reply = dict(model=self.model, done=True, response="ok", **wrong)
            with self.assertRaises(UnconfirmedModel):
                adapter._completion(reply, self.model)
            with self.assertRaises(UnconfirmedModel):
                adapter._reported_model(dict(embeddings=[[0.5]], **wrong), self.model, optional=True)
            chat = dict(model=self.model, done=True, message=dict(role="assistant", content="ok"), **wrong)
            self.state.raw["/api/chat"] = json.dumps(chat).encode(), 0
            with self.assertRaises(IncompleteText):
                self.bridge.chat(self.model, self.digest, [dict(role="user", content="test")], before_send=lambda: None)
            self.assertEqual(self.state.requests.count("/api/chat"), n+1)
            self.state.raw["/api/generate"] = json.dumps(reply).encode(), 0
            task, prompt = self._ready_infer(f"origin{n}")
            with self.assertRaises(IncompleteText):
                self.bridge.infer_task(self.core, task, model=self.model, expected_digest=self.digest,
                                       prompt_bytes=prompt)
            self.assertEqual(self.state.requests.count("/api/generate"), n+1)
            status = self.core.status("owner", task)
            self.assertEqual(status["state"], "unknown")
            attempt = status["current_attempt"]
            rec = self.core.attempt_record("owner", task, attempt)
            self.core.confirm_stopped("owner", task, attempt, session=rec["session_ref"],
                                      evidence_hash=digest(b"fixture stopped"), verified_stopped=True)

    def test_catalog_veto_before_and_after_execution(self):
        row = {"name": self.model, "digest": self.digest}
        good = {"models": [row]}
        bad = [{"models": [dict(row, digest="0"*64)]}, {"models": [row, row]},
               {"models": [row, dict(row, name="library/" + self.model)]},
               {"models": [dict(row, model="other")]}, {"models": [dict(row, remote_host="remote")]},
               {"models": [None]}, dict(good, error="inventory failed"), {"models": []}]
        for pull in (True, False):
            for after in (False, True):
                for index, snapshot in enumerate(bad):
                    if pull and not after and snapshot == {"models": []}:
                        continue
                    with self.subTest(pull=pull, after=after, index=index):
                        self.state.requests.clear()
                        self.state.snapshots = ([good] * (1 if pull else 2) if after else []) + [snapshot]
                        key = f"case_{pull}_{after}_{index}"
                        task, data = self._ready_pull(key) if pull else self._ready_infer(key)
                        call = self.bridge.pull_task if pull else self.bridge.infer_task
                        kwargs = {"input_bytes": data} if pull else {"prompt_bytes": data}
                        with self.assertRaises(UnconfirmedVersion):
                            call(self.core, task, model=self.model, expected_digest=self.digest, **kwargs)
                        expected = ["/api/tags"]
                        if after:
                            if not pull:
                                expected.extend(["/api/ps", "/api/tags"])
                            expected.extend(["/api/pull" if pull else "/api/generate", "/api/tags"])
                        self.assertEqual(self.state.requests, expected)
                        status = self.core.status("owner", task)
                        self.assertEqual(status["state"], "unknown")
                        self.assertTrue(engine_busy(self.core.path))
                        attempt = status["current_attempt"]
                        rec = self.core.attempt_record("owner", task, attempt)
                        self.core.confirm_stopped("owner", task, attempt, session=rec["session_ref"],
                                                  evidence_hash=digest(b"fixture stopped"), verified_stopped=True)

    def test_runner_exit_waits_without_replay_and_never_unloads_other_models(self):
        from unittest.mock import patch
        empty = {"models": []}
        row = dict(name="library/" + self.model, digest="sha256:" + self.digest.upper(), size_vram=0)
        resident = {"models": [row]}
        other = {"models": [dict(row, name="other", digest="1"*64)]}
        self.state.residents = [empty, resident, resident, other]
        task, prompt = self._ready_infer("delayed")
        with patch("cognitive_os.task_core.ollama_bridge.sleep") as wait:
            result, _ = self.bridge.infer_task(self.core, task, model=self.model,
                                               expected_digest=self.digest, prompt_bytes=prompt)
        self.assertEqual(result["state"], "review")
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(self.state.keep_alive, 0)
        self.assertEqual(self.state.requests.count("/api/generate"), 1)
        self.assertFalse(self.state.deleted)
        self.assertFalse(engine_busy(self.core.path))

    def test_changed_during_residency_probe_never_sends_prompt(self):
        good = dict(name=self.model, digest=self.digest)
        self.state.snapshots = [{"models": [good]}, {"models": [dict(good, digest="0"*64)]}]
        task, prompt = self._ready_infer("between_probes")
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.infer_task(self.core, task, model=self.model, expected_digest=self.digest,
                                   prompt_bytes=prompt)
        self.assertEqual(self.state.requests, ["/api/tags", "/api/ps", "/api/tags"])
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertTrue(engine_busy(self.core.path))

    def test_catalog_changed_before_release_keeps_leases(self):
        good = dict(name=self.model, digest=self.digest)
        self.state.snapshots = [{"models": [good]}]*3 + [{"models": [dict(good, digest="0"*64)]}]
        task, prompt = self._ready_infer("exit_changed")
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.infer_task(self.core, task, model=self.model, expected_digest=self.digest,
                                   prompt_bytes=prompt)
        self.assertTrue(engine_busy(self.core.path))
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        self.assertEqual(self.state.requests.count("/api/generate"), 1)

    def test_unverified_or_preexisting_runner_blocks_generation(self):
        for i, live in enumerate([{}, {"models": [None]},
                {"models":[dict(name="other", digest="0"*64, size_vram=2**53)]},
                {"models":[dict(name="other", digest="0"*64, size_vram=0, remote_model=False)]},
                {"models": [
                dict(name="other", digest=self.digest, size_vram=0)]},
                {"models": [dict(name=self.model, digest="0"*64, size_vram=100)]}]):
            self.state.residents = [live]
            task, prompt = self._ready_infer(f"busy{i}")
            with self.assertRaises(UnconfirmedVersion):
                self.bridge.infer_task(self.core, task, model=self.model, expected_digest=self.digest,
                                       prompt_bytes=prompt)
            status = self.core.status("owner", task)
            self.assertEqual(status["state"], "unknown")
            attempt = status["current_attempt"]
            rec = self.core.attempt_record("owner", task, attempt)
            self.core.confirm_stopped("owner", task, attempt, session=rec["session_ref"],
                                      evidence_hash=digest(b"fixture stopped"), verified_stopped=True)
        self.assertNotIn("/api/generate", self.state.requests)

    def test_revoked_during_version_check(self):
        task, prompt = self._ready_infer("revoked")
        self.state.on_tags = lambda: self.core.cancel("owner", task)
        with self.assertRaises(PermissionError):
            self.bridge.infer_task(self.core, task, model=self.model, expected_digest=self.digest,
                                   prompt_bytes=prompt)
        self.assertEqual(self.state.requests, ["/api/tags"])
        self.assertEqual(self.core.status("owner", task)["state"], "cancel_requested")
        self.assertTrue(engine_busy(self.core.path))

    def test_refuses_non_loopback_host(self):
        with self.assertRaises(ValueError):
            OllamaBridge("192.168.1.50", 11434)

    def test_streaming_pull_progress_idempotency_and_lease_mutex(self):
        task, spec = self._ready_pull("pull_ok_1")
        # Duplicate submit with same request_id returns same task id.
        dup = self.core.submit("owner", "pull_ok_1", Request(
            "ollama_install_v1", "model.install.v1", "pull_pull_ok_1", digest(spec), self.until))
        self.assertEqual(dup, task)

        infer_task, prompt = self._ready_infer("inf_blocked_1")
        entered, release = Event(), Event()

        def hold(ticket, session, st):
            if st == "pulling layer" and not entered.is_set():
                entered.set()
                release.wait(10)

        with ThreadPoolExecutor(1) as pool:
            fut = pool.submit(self.bridge.pull_task, self.core, task,
                              model=self.model, expected_digest=self.digest, input_bytes=spec, hook=hold)
            try:
                self.assertTrue(entered.wait(5))
                self.assertTrue(engine_busy(self.core.path))
                # Inference is blocked while pull holds gpu:0 + engine:ollama.
                self.assertIsNone(self.bridge.infer_task(
                    self.core, infer_task, model=self.model, expected_digest=self.digest, prompt_bytes=prompt))
                self.assertEqual(self.core.status("owner", infer_task)["state"], "waiting_resource")
            finally:
                release.set()
            done = fut.result()

        self.assertEqual(done["state"], "review")
        self.assertFalse(engine_busy(self.core.path))
        kinds = [e[2] for e in self.core.events("owner", task)]
        self.assertIn("install_progress", kinds)
        self.assertNotIn("accepted", kinds)

        # Once pull finishes, inference runs cleanly and returns deterministic output receipt.
        inf_status, out = self.bridge.infer_task(
            self.core, infer_task, model=self.model, expected_digest=self.digest, prompt_bytes=prompt)
        self.assertEqual(inf_status["state"], "review")
        self.assertEqual(json.loads(out)["response"], "deterministic-ok")

    def test_pull_interruption_digest_mismatch_cleanup_and_infer_fail_closed(self):
        # Truncated stream -> unknown, leases held -> confirm_stopped -> delete_stopped_model.
        self.state.pull_mode = "truncated"
        t1, spec1 = self._ready_pull("pull_trunc")
        with self.assertRaises(ValueError):
            self.bridge.pull_task(self.core, t1, model=self.model, expected_digest=self.digest, input_bytes=spec1)
        st1 = self.core.status("owner", t1)
        self.assertEqual(st1["state"], "unknown")
        self.assertTrue(engine_busy(self.core.path))
        # Cleanup refused while unknown/unconfirmed.
        with self.assertRaises(PermissionError):
            self.bridge.delete_stopped_model(self.core, t1, st1["current_attempt"], model=self.model, confirmed=True)
        rec1 = self.core.attempt_record("owner", t1, st1["current_attempt"])
        self.core.confirm_stopped("owner", t1, st1["current_attempt"], session=rec1["session_ref"],
                                  evidence_hash=digest(b"stopped-pull"), verified_stopped=True)
        self.assertFalse(engine_busy(self.core.path))
        from contextlib import contextmanager

        @contextmanager
        def isolated(host, port, task, attempt, model):
            self.assertEqual((host, port), self.server.server_address)
            self.assertEqual((task, attempt), (t1, st1["current_attempt"]))
            yield self.digest

        with self.assertRaises(PermissionError):
            self.bridge.delete_stopped_model(self.core, t1, st1["current_attempt"], model=self.model, confirmed=True)
        with self.assertRaises(PermissionError):
            self.bridge.delete_stopped_model(self.core, t1, st1["current_attempt"], model="other:1b",
                                             confirmed=True, exclusive_store=isolated)
        with self.core._transaction() as db:
            db.execute("UPDATE stops SET evidence_hash=? WHERE attempt=?", ("0"*64, st1["current_attempt"]))
        with self.assertRaises(ValueError):
            self.bridge.delete_stopped_model(self.core, t1, st1["current_attempt"], model=self.model,
                                             confirmed=True, exclusive_store=isolated)
        self.assertFalse(self.state.deleted)
        with self.core._transaction() as db:
            db.execute("UPDATE stops SET evidence_hash=? WHERE attempt=?",
                       (digest(b"stopped-pull"), st1["current_attempt"]))
        self.state.tag_digest = "0"*64
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.delete_stopped_model(self.core, t1, st1["current_attempt"], model=self.model,
                                             confirmed=True, exclusive_store=isolated)
        self.assertFalse(self.state.deleted)
        self.state.tag_digest = self.digest
        self.state.snapshots = [{"models": [dict(name=self.model, digest=self.digest)]}, {"models": []}, {"models": []}]
        self.bridge.delete_stopped_model(self.core, t1, st1["current_attempt"], model=self.model,
                                         confirmed=True, exclusive_store=isolated)
        self.assertEqual(self.state.deleted, [self.model])

        # Wrong digest on /api/tags -> UnconfirmedVersion -> unknown & leases held.
        self.state.pull_mode = "ok"
        self.state.tag_digest = "0" * 64
        t2, spec2 = self._ready_pull("pull_bad_digest")
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.pull_task(self.core, t2, model=self.model, expected_digest=self.digest, input_bytes=spec2)
        st2 = self.core.status("owner", t2)
        self.assertEqual(st2["state"], "unknown")
        rec2 = self.core.attempt_record("owner", t2, st2["current_attempt"])
        self.core.confirm_stopped("owner", t2, st2["current_attempt"], session=rec2["session_ref"],
                                  evidence_hash=digest(b"stopped-bad-digest"), verified_stopped=True)

        # Inference fails closed on mismatched model and incomplete response.
        self.state.tag_digest = self.digest
        self.state.infer_mode = "wrong_model"
        ti1, p1 = self._ready_infer("inf_wrong_model")
        with self.assertRaises(UnconfirmedModel):
            self.bridge.infer_task(self.core, ti1, model=self.model, expected_digest=self.digest, prompt_bytes=p1)
        sti1 = self.core.status("owner", ti1)
        self.core.confirm_stopped("owner", ti1, sti1["current_attempt"],
                                  session=self.core.attempt_record("owner", ti1, sti1["current_attempt"])["session_ref"],
                                  evidence_hash=digest(b"stop-inf-1"), verified_stopped=True)

        self.state.infer_mode = "incomplete"
        ti2, p2 = self._ready_infer("inf_incomplete")
        with self.assertRaises(IncompleteText):
            self.bridge.infer_task(self.core, ti2, model=self.model, expected_digest=self.digest, prompt_bytes=p2)
        self.assertTrue(inspection.unresolved(self.core.path))

    def test_reopened_pull_review_matches_exact_receipt_without_redownload(self):
        task, payload = self._ready_pull("resume_review")
        state = self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=payload)
        reopened = Core(self.config, "owner")
        args = dict(attempt=state["current_attempt"], model=self.model, expected_digest=self.digest,
                    receipt_digest=reopened.result("owner", task)["digest"], accept=True, confirmed=True)
        self.state.requests.clear()
        for changes in (dict(confirmed=1), dict(accept=1), dict(attempt="other"),
                        dict(receipt_digest="a"*64), dict(expected_digest="1"*64), dict(model="other:1b")):
            with self.assertRaises((PermissionError, ValueError)):
                self.bridge.review_pull(reopened, task, **{**args, **changes})
        self.assertFalse(self.state.requests)
        self.state.tag_digest = "0"*64
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.review_pull(reopened, task, **args)
        self.assertEqual(reopened.status("owner", task)["state"], "review")
        self.state.tag_digest = self.digest
        self.assertEqual(self.bridge.review_pull(reopened, task, **args)["state"], "accepted")
        self.assertEqual(self.state.requests, ["/api/tags", "/api/tags"])
        self.assertFalse(self.state.deleted)
        with self.assertRaises(PermissionError):
            self.bridge.review_pull(reopened, task, **args)

    def test_cancellation_during_pull_review_invalidates_verdict(self):
        task, payload = self._ready_pull("review_race")
        state = self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=payload)
        self.state.on_tags = lambda: self.core.cancel("owner", task)
        self.state.requests.clear()
        with self.assertRaises(ValueError):
            self.bridge.review_pull(self.core, task, attempt=state["current_attempt"], model=self.model,
                                    expected_digest=self.digest, receipt_digest=self.core.result(
                                        "owner", task)["digest"], accept=True, confirmed=True)
        self.assertEqual(self.state.requests, ["/api/tags"])
        self.assertEqual(self.core.status("owner", task)["state"], "cancelled")
        self.assertIsNone(self.core.attempt_record("owner", task, state["current_attempt"])["verdict"])

    def test_reject_disappeared_pull_does_not_send_to_engine(self):
        task, payload = self._ready_pull("decline")
        state = self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=payload)
        self.state.requests.clear()
        self.state.tag_digest = "0"*64
        result = self.bridge.review_pull(self.core, task, attempt=state["current_attempt"],
            model=self.model, expected_digest=self.digest, receipt_digest=self.core.result("owner", task)["digest"],
            accept=False, confirmed=True)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.state.requests, [])
        self.assertFalse(self.state.deleted)


    def _accepted_pull(self):
        from cognitive_os.task_core import dialogue, pull_permission
        self.core.workflow("owner", dialogue.FLOW, dialogue.PROJECT, dialogue.GOAL)
        task, payload = self._ready_pull("chat_pull")
        state = self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest,
                                      input_bytes=payload)
        args = dict(model=self.model, attempt=state["current_attempt"], expected_digest=self.digest,
                    receipt_digest=self.core.result("owner", task)["digest"], confirmed=True)
        with self.assertRaises(PermissionError):
            pull_permission.decide(self.core, self.bridge, task=task, **args, previous=None, allowed=True)
        self.bridge.review_pull(self.core, task, **args, accept=True)
        return dict(args, task=task)

    def test_permission_follows_acceptance_in_ledger_and_archive(self):
        from cognitive_os import instance_archive
        from cognitive_os.task_core import pull_permission
        grant = self._accepted_pull()
        task = grant["task"]
        pull_permission.decide(self.core, self.bridge, previous=None, allowed=True, **grant)
        self.state.requests.clear()
        def read():
            return pull_permission.live(self.core.path, self.bridge)
        self.assertTrue(read())
        with self.core._transaction() as db:
            db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind='accepted'",
                       (task,))
        with self.subTest("online"), self.assertRaises(ValueError):
            read()
        with self.subTest("archive"), self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "invalid-order")
        self.assertFalse(self.state.requests)

    def test_accepted_exact_tag_needs_separate_live_permission(self):
        from cognitive_os import instance_archive
        from cognitive_os.task_core import dialogue, pull_permission
        grant = self._accepted_pull()

        def post(op, **kw):
            return dialogue.command(self.core.path, dict(operation=op, **kw), engine=self.bridge)

        self.assertEqual(post("models")["models"], [])
        self.state.requests.clear()
        for bad in (dict(receipt_digest="0"*64), dict(expected_digest="1"*64), dict(confirmed=1),
                    dict(attempt="wrong"), dict(model="other:1b"), dict(model="other:cloud")):
            with self.assertRaises((PermissionError, ValueError)):
                pull_permission.decide(self.core, self.bridge, previous=None, allowed=True, **dict(grant, **bad))
        self.assertFalse(self.state.requests)
        token = pull_permission.decide(self.core, self.bridge, previous=None, allowed=True, **grant)
        self.assertEqual([self.model], post("models")["models"])
        self.assertEqual(pull_permission.version(self.core.path, self.model), token)
        fresh = OllamaBridge(port=self.bridge.port)
        self.assertFalse(dialogue.permitted_models(self.core.path, engine=fresh))
        common = dict(prompt="public example", thread_id="thread", deadline=self.until)
        with self.assertRaises(PermissionError):
            post("submit", request="1"*32, **common)
        with self.assertRaises(PermissionError):
            post("submit", request="1"*32, mode="manual", model=self.model, **common)
        common["selection"] = dict(model=self.model, generation=post("models")["generations"][self.model])
        parent = None
        for request in ("2"*32, "3"*32):
            item = post("submit", request=request, mode="manual", model=self.model, parent_task=parent, **common)
            ref = dict(task=item["task"], fingerprint=item["fingerprint"])
            issued = post("authorize", **ref, until=self.until, pin=item["pin"], confirmed=True)
            from cognitive_os.task_core import handoff
            requests = list(self.state.requests)
            status = handoff.local_summary(self.core.path, revision_ref="b"*40)
            self.assertIn(item["task"], status["needs_authorization"])
            self.assertNotIn(item["task"], status["resumable_tasks"])
            self.assertEqual(self.state.requests, requests)
            view = post("preview", **ref, revision=issued["revision"])
            self.assertEqual(len(view["messages"]), 3 if parent else 1)
            pending = post("execute", **ref, revision=issued["revision"], confirmed=True,
                           context_digest=view["context_digest"])
            accepted = post("review", task=item["task"], attempt=pending["attempt"], accept=True,
                            artifact_digest=pending["artifact_digest"], confirmed=True)
            self.assertEqual(accepted["state"], "accepted")
            parent = item["task"]
        self.assertEqual(self.state.chat_models, [self.model]*2)
        self.assertNotIn("/api/pull", self.state.requests)
        export = dict(ref=dict(task=parent, artifact_digest=pending["artifact_digest"]), confirmed=True)
        packet = post("accepted_export", **export)
        self.assertEqual(json.loads(packet["payload"])["messages"], view["messages"])
        archive = self.root/"copy"
        anchor = instance_archive.build(self.config.parent, archive)
        instance_archive.build(archive, self.root/"replay", anchor)
        from tests.probe_v4_continuity import restore
        recovered = restore(self.root, archive, anchor, "restored_without_grant")
        self.assertFalse(dialogue.permitted_models(recovered.path, engine=fresh))
        self.assertEqual(dialogue.command(recovered.path, dict(operation="accepted_export", **export)), packet)
        self.state.requests.clear()
        pull_permission.decide(self.core, fresh, previous=token, allowed=False, **grant)
        self.assertEqual(post("accepted_export", **export), packet)
        self.assertFalse(post("models")["models"])
        self.assertFalse(self.state.requests)
        with self.assertRaises(PermissionError):
            pull_permission.decide(self.core, self.bridge, previous=token, allowed=True, **grant)
        self.assertFalse(self.state.requests)
        self.assertEqual(len(post("history")["turns"]), 2)

    def test_revoke_during_tag_recheck_cannot_revive_grant(self):
        from cognitive_os.task_core import dialogue, pull_permission
        grant = self._accepted_pull()
        token = pull_permission.decide(self.core, self.bridge, previous=None, allowed=True, **grant)
        def revoke():
            self.state.on_tags = None
            pull_permission.decide(self.core, self.bridge, previous=token, allowed=False, **grant)
        self.state.on_tags = revoke
        with self.assertRaises(PermissionError):
            pull_permission.decide(self.core, self.bridge, previous=token, allowed=True, **grant)
        self.assertFalse(dialogue.permitted_models(self.core.path, engine=self.bridge))
        self.assertNotIn("/api/chat", self.state.requests)


    def test_legacy_delete_ack_requires_complete_body_without_errors(self):
        from unittest.mock import patch
        from cognitive_os import model_cleanup, ollama_adapter
        model = next(iter(model_cleanup.LOCAL_TEXT))
        with patch.object(ollama_adapter, "PORT", self.server.server_address[1]):
            for body, missing in ((b'{}', 2), (b'{"error":"busy"}', 0), (b'{', 0)):
                self.state.raw["/api/delete"] = (body, missing)
                with self.assertRaises(ValueError):
                    model_cleanup._delete(model)
            for body in (b"", b"null", b"{}"):
                self.state.raw["/api/delete"] = (body, 0)
                model_cleanup._delete(model)
        self.assertEqual(self.state.deleted, [model]*6)

    def stopped_target(self):
        from contextlib import nullcontext
        task, raw = self._ready_pull("stopped_target", max_attempts=2)
        self.state.pull_mode = "truncated"
        with self.assertRaises(ValueError):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest, input_bytes=raw)
        attempt = self.core.status("owner", task)["current_attempt"]
        rec = self.core.attempt_record("owner", task, attempt)
        self.core.confirm_stopped("owner", task, attempt, session=rec["session_ref"],
                                  evidence_hash=digest(b"synthetic-stop"), verified_stopped=True)
        return dict(task=task, attempt=attempt, model=self.model, exclusive_store=lambda *a: nullcontext(self.digest))

    def assert_cleanup_status(self, args, outcome):
        rows = inspection.workspace_snapshot(self.core.path)["tasks"]
        installation = next(row["installation"] for row in rows if row["id"] == args["task"])
        self.assertEqual(installation["cleanup_history"], [dict(attempt=args["attempt"], outcome=outcome)])

    def test_cleanup_checks_shared_bytes_and_residency_around_delete_and_on_restart(self):
        args = self.stopped_target()
        exact = dict(name=self.model, digest=self.digest)
        alias = dict(name="alias:latest", digest="sha256:" + self.digest.upper(), size_vram=0)
        resident = {"models": [alias]}
        empty = {"models": []}
        for other in (alias, dict(alias, digest="invalid"), dict(alias, model="unrelated")):
            self.state.snapshots = [{"models": [exact, other]}]
            with self.assertRaises(UnconfirmedVersion):
                self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        for runners in (resident, {"error": "unavailable"}, {"models": [dict(exact, size_vram=-1)]}):
            self.state.residents = [runners]
            with self.assertRaises(UnconfirmedVersion):
                self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        self.assertFalse(self.state.deleted)
        self.assertFalse(engine_busy(self.core.path))
        self.state.residents = [empty, resident]
        self.state.snapshots = [{"models": [exact, dict(alias, digest="1"*64)]}, empty]
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        self.assert_cleanup_status(args, "pending")
        self.core = Core(self.config, "owner", slots=1)
        self.state.inventory = {}
        self.state.residents = [resident, empty]
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertTrue(engine_busy(self.core.path))
        self.assert_cleanup_status(args, "pending")
        result = self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertFalse(result["present"])
        self.assert_cleanup_status(args, "absent")
        self.assertFalse(engine_busy(self.core.path))
        self.assertEqual(self.state.deleted, [self.model])

    def test_cleanup_marker_requires_its_exact_request_in_live_validation(self):
        from cognitive_os.task_core import archive
        args = self.stopped_target()
        with self.core._transaction() as db:
            import sqlite3
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM tasks WHERE id=?", (args["task"],)).fetchone()
            db.execute("UPDATE attempts SET error='ollama_cleanup_pending' WHERE id=?", (args["attempt"],))
            with self.assertRaises(ValueError):
                archive.validate_task(db, row, self.core.owner, self.core.slots)
        self.assertEqual(self.state.deleted, [])

    def test_cleanup_request_must_follow_terminal_stop_even_after_settlement(self):
        from cognitive_os import instance_archive
        args = self.stopped_target()
        with self.assertRaises(ValueError):
            self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        task = args["task"]
        with self.core._transaction() as db:
            seq, = db.execute("SELECT seq FROM events WHERE task=? AND kind='failed'", (task,)).fetchone()
            db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind='failed'",
                       (task,))
        requests = list(self.state.requests)
        with self.assertRaises(ValueError):
            self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertEqual(requests, self.state.requests)
        self.assertTrue(inspection.update_unresolved(self.core.path))
        with self.core._transaction() as db:
            db.execute("UPDATE events SET seq=? WHERE task=? AND kind='failed'", (seq, task))
        self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertEqual(self.state.deleted, [self.model])
        with self.core._transaction() as db:
            db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind='failed'",
                       (task,))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "reordered-cleanup")

    def test_missing_delete_response_holds_restart_then_read_only_reconcile(self):
        from cognitive_os import ship_update
        args = self.stopped_target()
        self.state.raw["/api/delete"] = (b"{}", 5)
        with self.assertRaises(ValueError):
            self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        self.core = Core(self.config, "owner", slots=1)
        self.assertTrue(engine_busy(self.core.path))
        self.assertTrue(inspection.unresolved(self.core.path))
        self.assertEqual(ship_update.update_hold(self.config), "unresolved_tasks")
        with self.assertRaisesRegex(PermissionError, "cleanup still pending"):
            self.core.authorize("owner", args["task"], PULL_NODE, pull_pin(self.model, self.digest), self.until)
        from cognitive_os import instance_archive
        from cognitive_os.task_core import handoff
        summary = inspection.workbench_summary(self.core.path)
        self.assertIn(args["task"], summary["handoff"]["unresolved_ids"])
        self.assertIn("ollama_cleanup", summary["pause_reasons"])
        self.assert_cleanup_status(args, "pending")
        self.assertTrue(handoff.build_package(self.core.path, revision_ref="test")["unresolved"])
        with self.assertRaises((ValueError, PermissionError)):
            instance_archive.build(self.config.parent, self.root / "pending-cleanup")
        with self.assertRaises(PermissionError):
            self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        task, prompt = self._ready_infer("during_cleanup")
        self.assertIsNone(self.bridge.infer_task(self.core, task, model=self.model,
                                                expected_digest=self.digest, prompt_bytes=prompt))
        with self.assertRaises(PermissionError):
            self.bridge.reconcile_cleanup(self.core, confirmed_stopped=False, **args)
        self.state.tag_digest = "0"*64
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertTrue(inspection.update_unresolved(self.core.path))
        self.state.inventory = {}
        result = self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertFalse(result["present"])
        self.assert_cleanup_status(args, "absent")
        record = self.core.attempt_record("owner", args["task"], args["attempt"])
        self.assertEqual(record["error"], "owner_verified_stop")
        self.assertFalse(engine_busy(self.core.path))
        self.assertFalse(inspection.update_unresolved(self.core.path))
        self.assertEqual(self.state.deleted, [self.model])
        self.assertNotIn("/api/generate", self.state.requests)

    def test_cleanup_inventory_must_survive_residency_probe_even_after_restart(self):
        args = self.stopped_target()
        empty = {"models": []}
        exact = {"models": [dict(name=self.model, digest=self.digest)]}
        alias = {"models": [dict(name="shared:latest", digest=self.digest)]}
        changed = {"models": [dict(name=self.model, digest="f"*64)]}
        self.state.snapshots = [exact, empty, exact]
        with self.assertRaises(UnconfirmedVersion):
            self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        self.assert_cleanup_status(args, "pending")
        self.core = Core(self.config, "owner", slots=1)
        for before, after in ((exact, empty), (empty, exact), (empty, changed), (empty, alias), (alias, empty)):
            self.state.snapshots = [before, after]
            with self.assertRaises(UnconfirmedVersion):
                self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
            self.assert_cleanup_status(args, "pending")
            self.assertTrue(engine_busy(self.core.path))
            self.assertEqual(self.state.deleted, [self.model])
        self.state.snapshots = [empty, empty]
        result = self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertFalse(result["present"])
        self.assert_cleanup_status(args, "absent")
        self.assertFalse(engine_busy(self.core.path))
        self.assertEqual(self.state.deleted, [self.model])

    def test_delete_success_but_tag_remains_no_replay(self):
        args = self.stopped_target()
        with self.assertRaises(ValueError):
            self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        self.assertTrue(engine_busy(self.core.path))
        result = self.bridge.reconcile_cleanup(self.core, confirmed_stopped=True, **args)
        self.assertTrue(result["present"])
        self.assert_cleanup_status(args, "retained")
        self.assertFalse(inspection.unresolved(self.core.path))
        from cognitive_os import instance_archive
        anchor = instance_archive.build(self.config.parent, self.root / "settled")
        self.assertTrue(instance_archive.build(self.root / "settled", self.root / "restored", anchor))
        for _ in range(2):
            with self.assertRaises(PermissionError):
                self.bridge.delete_stopped_model(self.core, confirmed=True, **args)
        self.assertEqual(self.state.deleted, [self.model])

    def _stopped_recovery(self):
        from cognitive_os.task_core import inventory_recovery as inventory
        self.state.pull_mode = "truncated"
        task, source = self._ready_pull("interrupted")
        with self.assertRaisesRegex(ValueError, "without success"):
            self.bridge.pull_task(self.core, task, model=self.model, expected_digest=self.digest, input_bytes=source)
        self.core = Core(self.config, "owner")
        previous = self.core.status("owner", task)["current_attempt"]
        old = self.core.attempt_record("owner", task, previous)
        self.interrupted_task = task
        args = dict(previous=previous, model=self.model, expected_digest=self.digest, deadline=self.until)
        self.state.requests.clear()
        with self.assertRaises(PermissionError):
            inventory.submit(self.core, "recover", **args)
        self.core.confirm_stopped("owner", task, previous, session=old["session_ref"],
                                  evidence_hash=digest(b"verified synthetic stop"), verified_stopped=True)
        with self.assertRaises(PermissionError):
            inventory.submit(self.core, "recover", **dict(args, model="wrong:1b"))
        info = inventory.submit(self.core, "recover", **args)
        self.assertEqual(inventory.submit(self.core, "recover", **args), info)
        self.assertEqual(self.core.status("owner", task)["state"], "failed")
        self.core.authorize("owner", info["task"], inventory.NODE, info["pin"], self.until,
                            initial_fingerprint=info["fingerprint"])
        self.assertFalse(self.state.requests)
        return dict(task=info["task"], model=self.model, expected_digest=self.digest, confirmed=True)

    def test_direct_observation_rejects_prior_download_grant_before_contact(self):
        from cognitive_os.task_core import inventory_recovery as inventory
        args = dict(model=self.model, expected_digest=self.digest, confirmed=True)
        info = inventory.register_local(self.core, "mixed", deadline=self.until, **args)
        task = info["task"]
        self.core.authorize("owner", task, PULL_NODE, pull_pin(self.model, self.digest), self.until)
        self.core.authorize("owner", task, inventory.OBSERVE, info["pin"], self.until, expected_revision=1)
        with self.assertRaisesRegex(ValueError, "download grant"):
            inventory.execute(self.core, self.bridge, task=task, revision=2, **args)
        self.assertFalse(self.state.requests)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])

    def test_direct_observation_without_pull_then_independent_permission(self):
        from cognitive_os import instance_archive
        from cognitive_os.task_core import dialogue, inventory_recovery as inventory, pull_permission
        self.core.workflow("owner", dialogue.FLOW, dialogue.PROJECT, dialogue.GOAL)
        args = dict(model=self.model, expected_digest=self.digest, confirmed=True)
        def register(**changes):
            return inventory.register_local(self.core, "existing", deadline=self.until, **dict(args, **changes))
        for invalid in (dict(confirmed=1), dict(model="untagged"), dict(model="test:cloud"),
                        dict(expected_digest="bad")):
            with self.assertRaises((ValueError, PermissionError)):
                register(**invalid)
        info = register()
        self.assertEqual(info, register())
        task = info["task"]
        args["task"] = task
        self.assertEqual(self.core.status("owner", task)["state"], "waiting_authorization")
        with self.assertRaises(PermissionError):
            inventory.execute(self.core, self.bridge, revision=1, **args)
        self.core.authorize("owner", task, inventory.OBSERVE, info["pin"], self.until,
                            initial_fingerprint=info["fingerprint"])
        with self.assertRaises((ValueError, PermissionError)):
            inventory.execute(self.core, self.bridge, revision=1, **dict(args, model="different:1b"))
        self.assertFalse(self.state.requests)
        self.state.inventory = {}
        with self.assertRaises(UnconfirmedVersion):
            inventory.execute(self.core, self.bridge, revision=1, **args)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        self.state.inventory[self.model] = self.digest
        result = inventory.execute(self.core, self.bridge, revision=1, **args)
        attempt = result["current_attempt"]
        args.update(attempt=attempt, receipt_digest=self.core.result("owner", task)["digest"])
        with self.assertRaises(ValueError):
            pull_permission.decide(self.core, self.bridge, **args, previous=None, allowed=True)
        self.state.inventory[self.model] = "0"*64
        with self.assertRaises(UnconfirmedVersion):
            inventory.review(self.core, self.bridge, **args, accept=True)
        self.state.inventory[self.model] = self.digest
        inventory.review(self.core, self.bridge, **args, accept=True)
        self.assertFalse(pull_permission.live(self.core.path, self.bridge))
        token = pull_permission.decide(self.core, self.bridge, **args, previous=None, allowed=True)
        self.assertIn(self.model, pull_permission.live(self.core.path, self.bridge))
        with self.assertRaises(PermissionError):
            dialogue.select_model(self.core.path, mode="auto", engine=self.bridge)
        self.assertFalse(pull_permission.live(self.core.path, OllamaBridge(port=self.bridge.port)))
        pull_permission.decide(self.core, self.bridge, **args, previous=token, allowed=False)
        self.assertFalse(pull_permission.live(self.core.path, self.bridge))
        self.assertEqual(set(self.state.requests), {"/api/tags"})
        anchor = instance_archive.build(self.config.parent, self.root / "copy")
        instance_archive.build(self.root / "copy", self.root / "restore", anchor)
        with self.core._transaction() as db:
            db.execute("UPDATE reviews SET evidence_hash=? WHERE attempt=?", ("1"*64, attempt))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "bad")
        with self.assertRaises(ValueError):
            pull_permission.decide(self.core, self.bridge, **args, previous=pull_permission.version(
                self.core.path, self.model), allowed=True)

    def test_present_head_explicitly_switches_to_read_only_on_same_task(self):
        from cognitive_os import instance_archive
        from cognitive_os.task_core import dialogue, inventory_recovery as inventory, pull_permission
        items = self._batch()
        head = items[0]
        task, model = head["task"], head["model"]
        self.state.inventory[model] = self.digest
        blocked = self.bridge.pull_selected(self.core, items, confirmed=True, stop=lambda: False)
        self.assertEqual(blocked["reason"], "already_present")
        args = dict(task=task, model=model, expected_digest=self.digest, confirmed=True)
        grant = dict(args, fingerprint=head["fingerprint"], revision=head["revision"], until=self.until)
        for bad in (dict(confirmed=1), dict(revision=2), dict(fingerprint="0"*64),
                    dict(model=items[1]["model"]), dict(expected_digest="1"*64)):
            with self.assertRaises((ValueError, PermissionError)):
                inventory.authorize_existing(self.core, **{**grant, **bad})
        rev = inventory.authorize_existing(self.core, **grant)
        with self.assertRaises(PermissionError):
            inventory.authorize_existing(self.core, **grant)
        with self.assertRaises(PermissionError):
            self.bridge.pull_selected(self.core, [dict(head, revision=rev)], confirmed=True, stop=lambda: False)
        self.assertEqual(self.state.requests, ["/api/tags"])
        self.state.inventory.clear()
        with self.assertRaises(UnconfirmedVersion):
            inventory.execute(self.core, self.bridge, revision=rev, **args)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        self.state.inventory[model] = self.digest
        state = inventory.execute(self.core, self.bridge, revision=rev, **args)
        self.assertEqual(state["state"], "review")
        args.update(attempt=state["current_attempt"], receipt_digest=self.core.result("owner", task)["digest"])
        with self.assertRaises(PermissionError):
            self.bridge.review_pull(self.core, **args, accept=True)
        self.state.inventory[model] = "0"*64
        with self.assertRaises(UnconfirmedVersion):
            inventory.review(self.core, self.bridge, **args, accept=True)
        self.state.inventory[model] = self.digest
        reopened = Core(self.config, "owner")
        self.assertEqual(inventory.review(reopened, self.bridge, **args, accept=True)["state"], "accepted")
        reopened.workflow("owner", dialogue.FLOW, dialogue.PROJECT, dialogue.GOAL)
        self.assertFalse(dialogue.permitted_models(reopened.path, engine=self.bridge))
        pull_permission.decide(reopened, self.bridge, **args, previous=None, allowed=True)
        self.assertIn(model, dialogue.permitted_models(reopened.path, engine=self.bridge))
        self.assertEqual(set(self.state.requests), {"/api/tags"})
        self.assertFalse(self.state.pulled)
        archive = self.root / "existing"
        anchor = instance_archive.build(self.config.parent, archive)
        instance_archive.build(archive, self.root / "cold", anchor)
        tail = self.bridge.pull_selected(reopened, items[1:], confirmed=True, stop=lambda: False)
        self.assertEqual(tail["review"], [item["task"] for item in items[1:]])
        self.assertEqual(self.state.pulled, [item["model"] for item in items[1:]])
        with reopened._transaction() as db:
            db.execute("UPDATE grants SET pin=? WHERE task=? AND revision=1", ("0"*64, task))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "broken")

    def test_rediscover_after_disconnect_is_not_another_pull(self):
        from cognitive_os import instance_archive
        from cognitive_os.task_core import dialogue, inventory_recovery as inventory, pull_permission
        args = self._stopped_recovery()
        task = args["task"]
        self.state.inventory = {}
        with self.assertRaises(UnconfirmedVersion):
            inventory.execute(self.core, self.bridge, **args, revision=1)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        self.state.inventory = {self.model: self.digest}
        result = inventory.execute(self.core, self.bridge, **args, revision=1)
        self.assertEqual(result["state"], "review")
        args.update(attempt=result["current_attempt"], receipt_digest=self.core.result("owner", task)["digest"])
        self.state.inventory = {self.model: "0"*64}
        with self.assertRaises(UnconfirmedVersion):
            inventory.review(self.core, self.bridge, **args, accept=True)
        with self.assertRaises(PermissionError):
            self.bridge.review_pull(self.core, **args, accept=True)
        self.state.inventory = {self.model: self.digest}
        reopened = Core(self.config, "owner")
        self.assertEqual(inventory.review(reopened, self.bridge, **args, accept=True)["state"], "accepted")
        reopened.workflow("owner", dialogue.FLOW, dialogue.PROJECT, dialogue.GOAL)
        self.assertFalse(dialogue.permitted_models(reopened.path, engine=self.bridge))
        pull_permission.decide(reopened, self.bridge, **args, previous=None, allowed=True)
        self.assertIn(self.model, dialogue.permitted_models(reopened.path, engine=self.bridge))
        self.assertEqual(self.state.requests, ["/api/tags"]*6)
        self.assertFalse(self.state.deleted)
        reopened.cancel("owner", self.interrupted_task)
        archive = self.root/"copy"
        anchor = instance_archive.build(self.config.parent, archive)
        instance_archive.build(archive, self.root/"cold", anchor)
        with reopened._transaction() as db:
            db.execute("UPDATE reviews SET evidence_hash=? WHERE attempt=?", ("0"*64, args["attempt"]))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root/"broken")
        with self.assertRaises(ValueError):
            dialogue.permitted_models(reopened.path, engine=self.bridge)
        from cognitive_os.task_core import control
        with self.assertRaisesRegex(ValueError, "inventory verdict"):
            control.command(reopened.path, dict(operation="review_history", task=task))

    def test_declined_inventory_history_and_cold_copy_replay_without_engine(self):
        from cognitive_os import instance_archive
        from cognitive_os.task_core import control, inventory_recovery as inventory
        args = self._stopped_recovery()
        task = args["task"]
        self.state.inventory = {self.model: self.digest}
        result = inventory.execute(self.core, self.bridge, **args, revision=1)
        attempt = result["current_attempt"]
        args.update(attempt=attempt, receipt_digest=self.core.result("owner", task)["digest"])
        self.state.requests.clear()
        instance_archive.build(self.config.parent, self.root / "pending")
        with self.core._transaction() as db:
            db.execute("UPDATE artifacts SET artifact_ref=? WHERE attempt=?", ("unrelated", attempt))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "badref")
        for accept in (True, False):
            with self.assertRaisesRegex(PermissionError, "unbound inventory receipt"):
                inventory.review(self.core, self.bridge, **args, accept=accept)
        with self.core._transaction() as db:
            db.execute("UPDATE artifacts SET artifact_ref=? WHERE attempt=?", (attempt, attempt))
        self.assertEqual(inventory.review(self.core, self.bridge, **args, accept=False)["state"], "failed")
        history = dict(operation="review_history", task=task)
        self.assertEqual(control.command(self.core.path, history)["decisions"][0]["verdict"], "failed")
        self.core.cancel("owner", task)
        instance_archive.build(self.config.parent, self.root / "rejected")
        with self.core._transaction() as db:
            db.execute("UPDATE reviews SET evidence_hash=? WHERE attempt=?", ("0"*64, attempt))
        with self.assertRaisesRegex(ValueError, "inventory verdict"):
            control.command(self.core.path, history)
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "badreview")
        self.assertFalse(self.state.requests)

    def test_changed_inventory_inside_lease_blocks_without_post(self):
        from cognitive_os.task_core import inventory_recovery as inventory
        args = self._stopped_recovery()
        self.state.snapshots = [{"models": [dict(name=self.model, digest=self.digest)]}, {"models": []}]
        with self.assertRaises(UnconfirmedVersion):
            inventory.execute(self.core, self.bridge, **args, revision=1)
        self.assertTrue(engine_busy(self.core.path))
        self.assertEqual(self.core.status("owner", args["task"])["state"], "unknown")
        self.assertEqual(self.state.requests, ["/api/tags"]*2)


    def test_inventory_reference_vetoes_stale_exclusive_store(self):
        from contextlib import nullcontext
        from cognitive_os.task_core import inventory_recovery as inventory
        args = self._stopped_recovery()
        result = inventory.execute(self.core, self.bridge, **args, revision=1)
        args.update(attempt=result["current_attempt"], receipt_digest=self.core.result("owner", args["task"])["digest"])
        inventory.review(self.core, self.bridge, **args, accept=True)
        old = self.interrupted_task
        previous = self.core.status("owner", old)["current_attempt"]
        self.state.requests.clear()
        with self.assertRaises(PermissionError):
            self.bridge.delete_stopped_model(self.core, old, previous, model=self.model, confirmed=True,
                                             exclusive_store=lambda *_: nullcontext(self.digest))
        self.assertFalse(self.state.requests)
        self.assertFalse(self.state.deleted)

    def test_direct_observation_vetoes_cleanup_before_and_during_inventory(self):
        from cognitive_os.task_core import inventory_recovery as inventory
        args = self.stopped_target()
        self.state.requests.clear()

        def register(request):
            return inventory.register_local(self.core, request, model=self.model, expected_digest=self.digest,
                                            deadline=self.until, confirmed=True)

        first = register("observation")
        with self.assertRaisesRegex(PermissionError, "references"):
            self.bridge.delete_stopped_model(self.core, **args, confirmed=True)
        self.assertFalse(self.state.requests)
        self.core.cancel("owner", first["task"])
        self.state.on_tags = lambda: register("registered_during_probe")
        with self.assertRaisesRegex(PermissionError, "references"):
            self.bridge.delete_stopped_model(self.core, **args, confirmed=True)
        self.assertEqual(self.state.requests, ["/api/ps", "/api/tags"])
        self.assertFalse(self.state.deleted)
        self.assertFalse(engine_busy(self.core.path))

    def test_default_and_qualified_pull_references_veto_exact_cleanup(self):
        self.state.model = self.model = "fixture:latest"
        args = self.stopped_target()
        self.state.requests.clear()
        for n, name in enumerate(("fixture", "library/fixture", "registry.ollama.ai/library/fixture:latest")):
            self.model = name
            task, _ = self._ready_pull(f"alias{n}")
            with self.assertRaisesRegex(PermissionError, "references"):
                self.bridge.delete_stopped_model(self.core, **args, confirmed=True)
            self.core.cancel("owner", task)
        self.assertFalse(self.state.requests)
        self.assertFalse(self.state.deleted)

    def test_default_tag_observation_also_vetoes_unqualified_cleanup(self):
        from cognitive_os.task_core import inventory_recovery as inventory
        self.state.model = self.model = "fixture"
        args = self.stopped_target()
        self.state.requests.clear()
        inventory.register_local(self.core, "existing", model="fixture:latest", expected_digest=self.digest,
                                 deadline=self.until, confirmed=True)
        with self.assertRaisesRegex(PermissionError, "references"):
            self.bridge.delete_stopped_model(self.core, **args, confirmed=True)
        self.assertFalse(self.state.requests)
        self.assertFalse(self.state.deleted)

    def test_new_reference_during_inventory_check_vetoes_cleanup(self):
        from contextlib import nullcontext
        args = self._stopped_recovery()
        self.core.cancel("owner", args["task"])
        old = self.interrupted_task
        previous = self.core.status("owner", old)["current_attempt"]
        self.state.on_tags = lambda: self._ready_pull("new_pull")
        with self.assertRaises(PermissionError):
            self.bridge.delete_stopped_model(self.core, old, previous, model=self.model, confirmed=True,
                                             exclusive_store=lambda *_: nullcontext(self.digest))
        self.assertEqual(self.state.requests, ["/api/ps", "/api/tags"])
        self.assertFalse(self.state.deleted)


if __name__ == "__main__":
    unittest.main()
