import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cognitive_os.ollama_adapter import (MODEL, generate, generate_text, model_test_data,
                                         run_sample, status, run_model_test, report_digest, UnconfirmedVersion)


class OllamaTests(unittest.TestCase):
    @patch("cognitive_os.ollama_adapter.request_json")
    def test_pinned_runner_checks_current_target_without_requiring_it_to_stay_loaded(self, request):
        from cognitive_os.ollama_adapter import check_residency
        pin = "a"*64
        target = dict(name="fixture:latest", digest="sha256:"+pin.upper())
        other = dict(name="other", digest="b"*64)
        for models in ([], [other], [other, target], [dict(target,model="registry.ollama.ai/library/FIXTURE")]):
            request.return_value = dict(models=models)
            check_residency("fixture",pin)
        for response in (None, {}, {"models":None}, dict(error="unknown",models=[]), dict(error=False,models=[]),
                         *[dict(models=rows) for rows in ([None],[target,target],[dict(name="fixture")],
                              [dict(target,remote_host=0)],[dict(target,size_vram=2**53)],
                              [dict(target,model="other")],[dict(other,model="fixture")],
                              [dict(name="library/FIXTURE:latest",digest="e"*64)])]):
            request.return_value = response
            with self.assertRaises(UnconfirmedVersion):
                check_residency("fixture",pin)
        request.side_effect = TimeoutError
        with self.assertRaises(UnconfirmedVersion):
            check_residency("fixture",pin)
        self.assertTrue(all(call.args == ("/api/ps",) for call in request.call_args_list))

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_pinned_lab_runner_conflict_does_not_retry_or_accept(self, request):
        for kind in ("text","embedding"):
            for late in (False,True):
                sent=[]
                def engine(path,payload=None,**kwargs):
                    if path=="/api/tags":return dict(models=[dict(name=MODEL,size=1,digest="a"*64)])
                    if path=="/api/show":return dict(capabilities=["completion","embedding"])
                    if path=="/api/ps":
                        return dict(models=[] if late and not sent else [dict(name=MODEL,digest="b"*64)])
                    sent.append(path)
                    return dict(model=MODEL,done=True,response="fixture",embeddings=[[1],[1],[1]])
                request.side_effect=engine
                with self.subTest(kind=kind,late=late),self.assertRaises(UnconfirmedVersion):
                    model_test_data(MODEL,kind,catalog_pin="a"*64)
                self.assertEqual(sent,(["/api/embed" if kind=="embedding" else "/api/generate"] if late else []))

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_lab_version_checked_at_execution_after_show_and_after_inference(self, request):
        pin = "a"*64
        for kind in ("text", "embedding"):
            for change_at in (0, 1, 2, 3):
                versions = iter([pin]*change_at + ["b"*64]*3)
                sent = []
                def engine(path, payload=None, **kwargs):
                    if path == "/api/ps":
                        return dict(models=[])
                    if path == "/api/tags":
                        return dict(models=[dict(name=MODEL, size=9, digest="sha256:" + next(versions))])
                    if path == "/api/show":
                        return dict(capabilities=["completion", "embedding"])
                    sent.append(path)
                    self.assertEqual(payload["keep_alive"], 0)
                    return dict(model=MODEL, done=True, response="合成", embeddings=[[1], [1], [1]])
                request.side_effect = engine
                with self.subTest(kind=kind, change_at=change_at):
                    if change_at < 3:
                        with self.assertRaises(UnconfirmedVersion):
                            model_test_data(MODEL, kind, catalog_pin=pin)
                    else:
                        data = model_test_data(MODEL, kind, catalog_pin=pin)
                        self.assertEqual(data["catalog_digest"], pin)
                    self.assertEqual(len(sent), int(change_at >= 2))

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_lab_never_substitutes_studio_authority_or_reuses_a_trial(self, request):
        from cognitive_os.studio_profiles import LOCAL_TEXT
        name = "gemma4:31b-it-q4_K_M"
        for model, pin in ((name, "a"*64), ("ambiguous:1", LOCAL_TEXT[name].digest)):
            request.return_value = dict(models=[dict(name=model, size=9, digest=pin)])
            for kind in ("text", "embedding"):
                with self.assertRaises(UnconfirmedVersion):
                    model_test_data(model, kind, catalog_pin=pin)
                with self.assertRaises(UnconfirmedVersion):
                    model_test_data(model, kind, studio_pin=pin, catalog_pin=pin)
        self.assertTrue(all(call.args[0] == "/api/tags" for call in request.call_args_list))

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_lab_exact_job_link_rejects_bad_results_and_duplicate_execution(self, request):
        from cognitive_os.model_lab import read_result, render_lab
        from cognitive_os.queue import JobQueue
        from cognitive_os.dashboard_actions import enqueue_model_test
        from contextlib import chdir
        pin = "f"*64
        menu = dict(api="ready", installed=[dict(name=MODEL, digest=pin)])
        tags = dict(models=[dict(name=MODEL, digest=pin, size=1)])
        request.side_effect = [tags, dict(capabilities=["embedding"]), dict(models=[]), tags,
                               dict(embeddings=[[1], [1], [1]]), dict(models=[]), tags]
        with TemporaryDirectory() as tmp:
            instance = Path(tmp).resolve() / "instance.toml"
            instance.write_text("schema_version = 1\n", encoding="utf-8")
            queue = JobQueue(instance)
            job = enqueue_model_test(instance, queue, MODEL, "embedding", True, catalog_pin=pin)
            queue.claim(job)
            folder = instance.parent / "projects/llm_sample"
            folder.mkdir(parents=True, exist_ok=True)
            with chdir(folder):
                for kwargs in (dict(job=job), dict(catalog_pin=pin), dict(job="bad", catalog_pin=pin)):
                    with self.assertRaises(UnconfirmedVersion):
                        run_model_test(MODEL, "embedding", **kwargs)
                path = run_model_test(MODEL, "embedding", job=job, catalog_pin=pin).resolve()
                with self.assertRaises(ValueError):
                    run_model_test(MODEL, "embedding", job=job, catalog_pin=pin)
            self.assertEqual([x.args[0] for x in request.call_args_list], [
                "/api/tags", "/api/show", "/api/ps", "/api/tags", "/api/embed", "/api/ps", "/api/tags"])
            self.assertEqual(path.name, "sample-" + job + ".json")
            self.assertNotIn("核对本次报告", render_lab(instance, menu, "mock", queue.jobs()))
            with self.assertRaises(ValueError):
                read_result(instance, path.name, queue)
            queue.finish(job, "succeeded", 0)
            jobs = queue.jobs() + [dict(project="unrelated")]*31
            self.assertIn("核对本次报告", render_lab(instance, menu, "mock", jobs))
            later = [dict(project="llm_sample", state="failed", created_at="later", id=f"{i:032x}")
                     for i in range(40)]
            selected = render_lab(instance, menu, "mock", jobs + later, selected=job)
            self.assertIn('id="selected"', selected)
            self.assertEqual(selected.count("核对本次报告"), 1)
            report = json.loads(read_result(instance, path.name, JobQueue(instance)))
            self.assertIsNone(report["reported_model"])
            self.assertEqual(report["lab_job"], job)
            for diff in (dict(dimensions=0), dict(dimensions=True), dict(inputs=[]),
                         dict(related_similarity=2), dict(unrelated_similarity=None),
                         dict(model="other:1"), dict(catalog_digest="d"*64), dict(lab_job="0"*32),
                         dict(reported_model="other:1"), dict(kind="text", reported_model=MODEL)):
                bad = dict(report, **diff)
                bad["report_sha256"] = report_digest(bad)
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_result(instance, path.name, queue)
                html = render_lab(instance, menu, "mock", queue.jobs(), selected=job, queue=queue)
                self.assertIn("未重新执行", html)
                self.assertNotIn("核对本次报告", html)
                self.assertNotIn(path.name, html)
                self.assertNotIn("<form", html)
            for broken in ("{}", json.dumps(dict(report, dimensions=1234)),
                           '{"model":"another",' + json.dumps(report)[1:]):
                path.write_text(broken, encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_result(instance, path.name, queue)

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_selected_test_needs_intact_text_and_rechecks_the_download(self, request):
        from cognitive_os.dashboard_actions import enqueue_model_test
        from cognitive_os.model_lab import read_result, render_lab
        from cognitive_os.queue import JobQueue
        from contextlib import chdir
        pin = "a"*64
        tags = dict(models=[dict(name=MODEL, digest=pin, size=1)])
        menu = dict(api="ready", installed=tags["models"])
        request.side_effect = [tags, dict(capabilities=["completion"]), dict(models=[]), tags,
                               dict(model=MODEL, done=True, response="synthetic"), dict(models=[]), tags]
        with TemporaryDirectory() as tmp:
            instance = Path(tmp).resolve() / "instance.toml"
            instance.write_text("schema_version = 1\n", encoding="utf-8")
            queue = JobQueue(instance)
            job = enqueue_model_test(instance, queue, MODEL, "text", True, catalog_pin=pin)
            queue.claim(job)
            folder = instance.parent / "projects/llm_sample"
            folder.mkdir(parents=True, exist_ok=True)
            with chdir(folder):
                path = run_model_test(MODEL, "text", job=job, catalog_pin=pin).resolve()
            queue.finish(job, "succeeded", 0)
            rows = queue.jobs()
            request.reset_mock()
            def page():
                return render_lab(instance, menu, "mock", rows, selected=job, queue=queue)
            original = path.read_bytes()
            report = json.loads(original)
            self.assertIn("核对本次报告", page())
            for diff in (dict(response=" "), dict(done_reason="length"), dict(prompt="another"),
                         dict(settings={"model":"other"})):
                bad = dict(report, **diff)
                bad["report_sha256"] = report_digest(bad)
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_result(instance, path.name, queue)
                self.assertNotIn("核对本次报告", page())
            path.write_bytes(original)
            self.assertIn("核对本次报告", page())
            self.assertEqual(json.loads(read_result(instance, path.name, queue)), report)
            self.assertEqual(queue.jobs(), rows)
            request.assert_not_called()

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_discovery(self, request):
        request.return_value = {"models": [{"name": MODEL, "size": 7000000000},
                                            {"name": "remote:cloud", "size": 0}]}
        report = status()
        self.assertTrue(report["model_ready"])
        self.assertEqual(len(report["installed"]), 1)

    @patch("cognitive_os.ollama_adapter.request_json", side_effect=ConnectionRefusedError)
    def test_offline(self, request):
        self.assertFalse(status()["model_ready"])
        self.assertEqual(status()["api"], "unavailable")

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_generate_and_save(self, request):
        request.side_effect = [{"models": [{"name": MODEL, "size": 1}]},
                               {"done": True, "response": "测试成功", "model": MODEL}]
        with TemporaryDirectory() as temp:
            previous = Path.cwd()
            try:
                os.chdir(temp)
                result = json.loads(run_sample().read_text(encoding="utf-8"))
                self.assertEqual(result["response"], "测试成功")
                self.assertEqual(result["reported_model"], MODEL)
                payload = request.call_args.args[1]
                self.assertEqual(payload["keep_alive"], 0)
                self.assertEqual(payload["options"]["num_ctx"], 8192)
            finally:
                os.chdir(previous)

    @patch("cognitive_os.ollama_adapter.status", return_value={"model_ready": False})
    def test_missing_model(self, report):
        with self.assertRaises(ValueError):
            generate("test")


    @patch("cognitive_os.ollama_adapter.status", return_value={"installed":[{"name":"test:4b"}]})
    @patch("cognitive_os.ollama_adapter.model_details", return_value=["embedding"])
    @patch("cognitive_os.ollama_adapter.request_json")
    def test_embedding(self, request, details, catalog):
        request.return_value = {"embeddings": [[1, 0], [1, 0], [0, 1]]}
        with TemporaryDirectory() as temp:
            previous = Path.cwd()
            try:
                os.chdir(temp)
                result = json.loads(run_model_test("test:4b", "embedding").read_text(encoding="utf-8"))
                self.assertEqual(result["dimensions"], 2)
                self.assertEqual(result["related_similarity"], 1)
                self.assertEqual(result["unrelated_similarity"], 0)
                self.assertIsNone(result["reported_model"])
            finally:
                os.chdir(previous)

    @patch("cognitive_os.ollama_adapter.model_details", return_value=["embedding"])
    def test_wrong_kind(self, details):
        with self.assertRaises(ValueError):
            run_model_test("test:4b", "text")

    @patch("cognitive_os.ollama_adapter.status", return_value={
        "installed": [{"name": MODEL}], "model_ready": True})
    @patch("cognitive_os.ollama_adapter.request_json")
    def test_legacy_speed_requires_exact_nonnegative_integer_counters(self, request, catalog):
        for n, ns, rate in ((True, 2, None), (-3, 2, None), (5, True, None), (2, 1.5, None),
                            (2**53, 5, None), (10**400, 3, None), (3, 0, None),
                            (0, 1, 0.0), (5, 2_000_000_000, 2.5)):
            request.return_value = dict(done=True, model=MODEL, response="ok", done_reason="stop",
                                        eval_count=n, eval_duration=ns, total_duration=False, load_duration=-1)
            with self.subTest(n=n, ns=ns):
                result = generate_text(MODEL, "text", ["completion"])
                self.assertEqual(result.get("tokens_per_second"), rate)
                self.assertEqual(result["response"], "ok")
                self.assertIsNone(result["load_duration"])
                self.assertIsNone(result["total_duration"])
                self.assertIsNone(generate("text")["total_duration"])

    @patch("cognitive_os.ollama_adapter.status", return_value={
        "installed": [{"name": MODEL}], "model_ready": True})
    @patch("cognitive_os.ollama_adapter.request_json")
    def test_text_receipt_never_uses_requested_model_to_fill_missing_or_wrong_report(self, request, catalog):
        ok = dict(done=True, response="合成回答", model=MODEL, done_reason="stop")
        for generate_one in (lambda: generate("text"), lambda: generate_text(MODEL, "text", ["completion"])):
            request.return_value = ok
            self.assertEqual(generate_one()["reported_model"], MODEL)
            for changes in ({"model": "other:1"}, {"model": None}, {"model": ""},
                            {"done_reason": "length"}, {"done": 1}, {"response": " "}):
                with self.subTest(changes=changes):
                    request.return_value = dict(ok, **changes)
                    with self.assertRaises(ValueError):
                        generate_one()
            request.return_value = {"done": True, "response": "合成回答"}
            with self.assertRaises(ValueError):
                generate_one()

    @patch("cognitive_os.ollama_adapter.status", return_value={
        "installed": [{"name": "test:4b", "digest": "a"*64}]})
    @patch("cognitive_os.ollama_adapter.model_details", return_value=["embedding"])
    @patch("cognitive_os.ollama_adapter.request_json")
    def test_embedding_report_matches_requested_target(self, request, details, catalog):
        request.side_effect = lambda path,*args,**kwargs: {"models":[]} if path=="/api/ps" else request.return_value
        for pin in (None, "a"*64):
            data = dict(embeddings=[[1, 0], [1, 0], [0, 1]])
            request.return_value = dict(data, model="test:4b")
            self.assertEqual(model_test_data("test:4b", "embedding", studio_pin=pin)["reported_model"], "test:4b")
            for bad in ("other:1", "", None):
                request.return_value = dict(data, model=bad)
                with self.assertRaises(ValueError):
                    model_test_data("test:4b", "embedding", studio_pin=pin)
