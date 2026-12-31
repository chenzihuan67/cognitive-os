from pathlib import Path
from contextlib import chdir
import json
from tempfile import TemporaryDirectory
from unittest.mock import ANY, patch
import os
import unittest

from cognitive_os.chat_page import run_request, load_record, write_record, validate_prompt, render_chat
from cognitive_os.dashboard_actions import enqueue_chat
from cognitive_os.queue import JobQueue


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.instance = Path(self.enterContext(TemporaryDirectory())).resolve() / "instance.toml"
        self.instance.write_text("schema_version = 1\n", encoding="utf-8")
        self.folder = self.instance.parent / "projects/llm_chat"
        self.folder.mkdir(parents=True)
        self.key = "e" * 32

    def page(self, key=None):
        identifier = key or self.key
        jobs = [dict(project="llm_chat", id=identifier, state="succeeded", created_at="then")]
        return render_chat(self.instance, {"installed": [], "api": "unavailable"}, "token", jobs, identifier)

    def test_manual_menu_excludes_trial_aliases_missing_versions_and_ambiguous_names(self):
        from cognitive_os.chat_page import named_choices
        from cognitive_os.studio_profiles import LOCAL_TEXT
        trial = LOCAL_TEXT["gemma4:31b-it-q4_K_M"].digest
        rows = [dict(name="one:1",digest="sha256:"+"a"*64),dict(name="two:2",digest="b"*64),
                dict(name="two:2",digest="c"*64),dict(name="missing:1"),dict(name="alias",digest=trial),
                dict(name="gemma4:31b-it-q4_K_M",digest="d"*64),dict(name="short",digest="a"*12)]
        self.assertEqual(list(named_choices(rows).values()), [("one:1","a"*64)])

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_catalog_checked_before_and_after_generation_and_reopened_without_engine(self, send):
        from cognitive_os.ollama_adapter import UnconfirmedVersion
        name,pin="fixture:1","a"*64
        def engine(path, payload=None, timeout=None):
            if path=="/api/ps":
                return dict(models=[])
            if path=="/api/tags":
                return dict(models=[dict(name=name, size=1, digest=next(versions))])
            if path=="/api/show":
                return dict(capabilities=["completion"])
            self.assertEqual(path,"/api/generate")
            generated.append(payload["model"])
            return dict(model=name,response="固定版本回答",done=True)
        send.side_effect=engine
        for stage in range(4):
            key=str(stage)*32
            generated=[]
            versions=iter(["sha256:"+pin]*stage+["b"*64])
            write_record(self.folder,key,"request",dict(model=name,prompt="问题",catalog_digest=pin))
            with chdir(self.folder):
                for missing in (None,"--catalog="+"c"*64):
                    with self.assertRaises(UnconfirmedVersion):run_request(key,missing)
                send.assert_not_called()
                if stage<3:
                    with self.assertRaises(UnconfirmedVersion):run_request(key,"--catalog="+pin)
                    self.assertFalse((self.folder/f"answer-{key}.json").exists())
                else:
                    run_request(key,"--catalog="+pin)
                    self.assertEqual(load_record(self.folder,key,"answer")["catalog_digest"],pin)
            self.assertEqual(generated,[name] if stage>=2 else [])
            send.reset_mock()
        page=self.page(key)
        self.assertIn("固定版本回答",page)
        self.assertIn("发送前与回答后目录版本一致",page)
        send.assert_not_called()
        path=self.folder/f"answer-{key}.json"
        changed=load_record(self.folder,key,"answer")
        changed["catalog_digest"]="c"*64
        path.write_text(json.dumps(changed),encoding="utf-8")
        self.assertNotIn("固定版本回答",self.page(key))

    def test_manual_routed_and_hub_resident_conflict_never_falls_back_or_keeps_body(self):
        from cognitive_os.ollama_adapter import UnconfirmedVersion
        pin="a"*64
        for i,mode in enumerate(("writer","auto","hub")):
            for j,stage in enumerate(("before","after","missing","ok")):
                key=f"{i}{j}"*16
                req=dict(model="writer" if mode=="writer" else "auto",prompt="fixture")
                if mode=="writer":req.update(catalog_digest=pin)
                if mode=="hub":req.update(hub_model="router")
                write_record(self.folder,key,"request",req)
                names=["router","writer"] if mode=="hub" else ["writer"]
                sent=[]
                def engine(path,payload=None,**kwargs):
                    if path=="/api/tags":return dict(models=[dict(name=m,size=2,digest=pin) for m in names])
                    if path=="/api/show":return dict(capabilities=["completion"])
                    if path=="/api/ps":
                        if stage=="missing":raise TimeoutError
                        if stage=="ok" or (stage=="after" and not sent):return dict(models=[])
                        return dict(models=[dict(name=names[0],digest="e"*64)])
                    self.assertEqual(path,"/api/generate")
                    sent.append(payload["model"])
                    return dict(model=sent[-1],done=True,response="invalid routing" if "format" in payload else "reply")
                with self.subTest(mode=mode,stage=stage),chdir(self.folder), \
                     patch("cognitive_os.ollama_adapter.request_json",side_effect=engine), \
                     patch("cognitive_os.model_router.request_json",side_effect=engine):
                    marker="--catalog="+pin if mode=="writer" else None
                    if stage=="ok":
                        run_request(key,marker)
                        self.assertEqual(load_record(self.folder,key,"answer")["response"],"reply")
                    else:
                        with self.assertRaises(UnconfirmedVersion):run_request(key,marker)
                        self.assertFalse((self.folder/f"answer-{key}.json").exists())
                        self.assertEqual(sent,names[:1] if stage=="after" else [])

    def test_manual_form_version_is_bound_before_queuing_and_never_sent_as_text(self):
        import html
        import re
        from http.client import HTTPConnection
        from threading import Thread
        from urllib.parse import urlencode
        from cognitive_os.dashboard import make_server
        model=dict(name="fixture:1",size=10,digest="a"*64)
        status=dict(api="ready",installed=[model],model_ready=True)
        with patch("cognitive_os.dashboard.llm_status",return_value=status), \
             patch("cognitive_os.dashboard.BrowserWorker.submit") as submit, make_server(self.instance,port=0) as server:
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            def request(fields=None):
                conn=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                try:
                    if fields is None:
                        conn.request("GET","/chat")
                    else:
                        conn.request("POST","/actions",urlencode(fields),
                            {"Origin":f"http://127.0.0.1:{server.server_port}",
                             "Content-Type":"application/x-www-form-urlencoded"})
                    response=conn.getresponse()
                    return response.status,response.read().decode()
                finally:
                    conn.close()
            try:
                code,page=request()
                self.assertEqual(code,200)
                token=re.search(r'name="token" value="([^"]+)"',page)[1]
                choice=html.unescape(re.search(r'<option value="([^"]+)">fixture:1',page)[1])
                submission=re.search(r'name="submission" value="([0-9a-f]{32})"',page)[1]
                fields=dict(action="chat_run",token=token,submission=submission,prompt="synthetic question",model=choice)
                self.assertEqual(request(dict(fields,model="fixture:1"))[0],409)
                model["digest"]="b"*64
                self.assertEqual(request(fields)[0],409)
                submit.assert_not_called()
                self.assertFalse(JobQueue(self.instance).jobs())
                model["digest"]="a"*64
                self.assertEqual(request(fields)[0],303)
                model["digest"]="b"*64
                self.assertEqual(request(fields)[0],303)
                self.assertEqual(request(dict(fields,prompt="changed"))[0],409)
                queue=JobQueue(self.instance)
                summary,=queue.jobs()
                submit.assert_called_once_with(summary["id"])
                job=queue.claim(summary["id"])
                self.assertNotIn(fields["prompt"],job["argv"])
                self.assertEqual(json.loads(job["argv"])[-1],"--catalog="+"a"*64)
                self.assertEqual(load_record(self.folder,job["id"],"request")["catalog_digest"],"a"*64)
            finally:
                server.shutdown()
                thread.join(5)

    def test_page_authority_is_server_side_and_checked_before_creating_a_request(self):
        import re
        from cognitive_os.chat_page import DialoguePermissionError
        from cognitive_os.dashboard import _ModelForms
        from cognitive_os.owner_control import read_policy
        forms = _ModelForms()
        queue = JobQueue(self.instance)
        policy = self.instance.parent / "owner.toml"
        owner = 'subject="fixture"\ngoal="original"\nhubs=["hub"]\nexecutors=["writer"]'

        def page_revision():
            status = dict(api="ready", auto_available=True, installed=[])
            page = render_chat(self.instance, status, "token", [], issue=forms.issue)
            key = re.search(r'name="submission" value="([0-9a-f]{32})"', page)[1]
            fields = dict(action=["chat_run"], submission=[key], model=["auto"], prompt=["synthetic"])
            revision = forms.check(fields)[3]
            if revision:
                self.assertNotIn(revision, page)
            return revision

        absent = page_revision()
        self.assertEqual(absent, "")
        policy.write_text(owner, encoding="utf8")
        original = page_revision()
        self.assertEqual(original, read_policy(self.instance.parent)["revision"])
        policy.write_text(owner.replace("original", "different"), encoding="utf8")
        for revision in (absent, original):
            for model in ("auto", "writer"):
                with self.assertRaises(DialoguePermissionError):
                    enqueue_chat(self.instance, queue, model, "synthetic", True, page_revision=revision)
        with patch("cognitive_os.dashboard_actions.read_policy", return_value=None):
            with self.assertRaises(DialoguePermissionError):
                enqueue_chat(self.instance, queue, "auto", "synthetic", True, page_revision=original)
        self.assertFalse(queue.jobs())
        self.assertFalse(list(self.folder.glob("request-*.json")))
        key = enqueue_chat(self.instance, queue, "auto", "synthetic", True, page_revision=page_revision())
        self.assertEqual(load_record(self.folder, key, "request")["owner_revision"], page_revision())

    def test_evicted_forms_are_never_reissued_and_waiting_pages_do_not_issue_forms(self):
        from cognitive_os.dashboard import _ModelForms
        receipts = _ModelForms()
        key = receipts.issue("chat_run")
        data = dict(action=["chat_run"], submission=[key], model=["auto"], prompt=["synthetic question"])
        _, digest, original, revision = receipts.check(data)
        self.assertEqual(revision, "")
        self.assertIsNone(original)
        receipts.remember(key, digest, self.key)
        self.assertEqual(receipts.check(data)[2], self.key)
        self.assertNotIn("synthetic question", repr(receipts.pages))
        write_record(self.folder, self.key, "request", dict(model="auto", prompt="synthetic question"))
        for state in ("pending", "running"):
            job = dict(project="llm_chat", id=self.key, state=state, created_at="then")
            html = render_chat(self.instance, dict(installed=[], api="ready", auto_available=True),
                               "token", [job], self.key, issue=receipts.issue)
            self.assertNotIn('name="submission"', html)
            self.assertEqual(len(receipts.pages), 1)
        for _ in range(512):
            receipts.issue("model_run")
        self.assertEqual(len(receipts.pages), 512)
        with self.assertRaises(ValueError):
            receipts.check(data)

    def test_local_form_reply_loss_and_worker_start_failure_locate_the_registered_job(self):
        import html
        import re
        from http.client import HTTPConnection
        from threading import Thread
        from urllib.parse import urlencode
        from cognitive_os.dashboard import make_server
        status = dict(api="ready", installed=[dict(name="fixture:1", size=1, digest="c"*64)])
        with patch("cognitive_os.dashboard.llm_status", return_value=status) as catalogue, \
             patch("cognitive_os.dashboard.BrowserWorker.submit", side_effect=RuntimeError) as start, \
             make_server(self.instance, port=0) as server:
            port = server.server_port
            def request(path, fields=None):
                conn = HTTPConnection("127.0.0.1", port, timeout=4)
                try:
                    if fields is None:
                        conn.request("GET", path)
                    else:
                        conn.request("POST", path, urlencode(fields),
                            {"Origin":f"http://127.0.0.1:{port}", "Content-Type":"application/x-www-form-urlencoded"})
                    response = conn.getresponse()
                    return response.status, response.getheader("Location"), response.read().decode()
                finally:
                    conn.close()

            def form(path):
                _, _, page = request(path)
                fields = dict(re.findall(r'name="(token|submission)" value="([^"]+)"', page))
                fields["model"] = html.unescape(re.search(r'<option value="([^"]+)">fixture:1', page)[1])
                if path == "/chat":
                    return dict(fields, action="chat_run", prompt="same question")
                return dict(fields, action="model_run", kind="text")

            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                first, second, lab = form("/chat"), form("/chat"), form("/model-lab")
                self.assertEqual(request("/actions", dict(lab, submission=first["submission"]))[0], 409)
                self.assertEqual(request("/actions", dict(lab, token="wrong"))[0], 403)
                self.assertEqual(request("/actions", list(lab.items())+[("submission","")])[0], 400)
                self.assertEqual(request("/actions", {k:v for k,v in lab.items() if k!="submission"})[0], 400)
                self.assertEqual(request("/actions", dict(first, submission="d"*32))[0], 409)
                start.assert_not_called()
                for count, fields in enumerate((first, lab, second), 1):
                    code, location, _ = request("/actions", fields)
                    self.assertEqual(code, 303)
                    jobs = JobQueue(self.instance).jobs()
                    self.assertEqual(len(jobs), count)
                    self.assertIn(jobs[-1]["id"], location)
                    self.assertEqual(jobs[-1]["state"], "pending")
                    catalogue.reset_mock()
                    server.runtime.studio_busy = lambda **kwargs: True
                    try:
                        # Hold the actual action lock as well as the shared
                        # GPU lane. Only the existing receipt may be located.
                        with server.action_lock:
                            self.assertEqual(request("/actions", fields)[:2], (303, location))
                            self.assertEqual(request("/actions", dict(fields, token="invalid"))[:2], (403, None))
                            changed = dict(fields, kind="embedding") if fields is lab else dict(fields, prompt="changed")
                            self.assertEqual(request("/actions", changed)[:2], (409, None))
                            if fields is not second:
                                self.assertEqual(request("/actions", second)[:2], (409, None))
                            self.assertEqual(request("/actions", dict(lab, submission=first["submission"]))[:2],
                                             (409, None))
                        self.assertEqual(request("/actions", fields)[:2], (303, location))
                        self.assertEqual(request("/actions", dict(fields, model="different:1"))[0], 409)
                        catalogue.assert_not_called()
                        self.assertEqual(start.call_count, count)
                        self.assertEqual(JobQueue(self.instance).jobs(), jobs)
                        with patch("cognitive_os.dashboard._ModelForms.issue", side_effect=AssertionError):
                            for path in ("/chat", "/model-lab", location.split("#")[0]):
                                status_code, _, held = request(path)
                                self.assertEqual(status_code, 200)
                                self.assertIn("显卡任务仍在运行或状态未确认", held)
                                self.assertNotIn('name="submission"', held)
                                self.assertNotIn("控制台执行下一项", held)
                                self.assertNotIn("提交其他问题", held)
                        self.assertEqual(request("/actions", fields)[:2], (303, location))
                        self.assertEqual(JobQueue(self.instance).jobs(), jobs)
                    finally:
                        server.runtime.studio_busy = None
                    code, _, body = request(location.split("#")[0])
                    self.assertEqual(code, 200)
                    self.assertIn("本次任务" if fields is lab else "本次对话", body)
                self.assertEqual(request("/model-lab?job=" + jobs[0]["id"])[0], 404)
            finally:
                server.shutdown()
                thread.join(5)

    def test_history_is_scoped_read_only_and_stable_while_new_jobs_arrive(self):
        from contextlib import closing
        from http.client import HTTPConnection
        import re
        from threading import Thread
        from cognitive_os.dashboard import make_server

        queue = JobQueue(self.instance)
        # Equal timestamps and equal displayed prefixes across both projects.
        chat, lab = [[f"{2*i+offset:032x}" for i in range(62)] for offset in (0, 1)]
        def append(start, stop):
            with closing(queue.connect()) as db, db:
                db.executemany("INSERT INTO jobs(id,project,state,created_at,argv,error) VALUES(?,?,?,?,?,?)",
                               [(keys[i], project, "failed", "same", "hidden-args", "hidden-failure")
                                for i in range(start, stop)
                                for project, keys in (("llm_chat", chat), ("llm_sample", lab))])
        append(0, 61)
        write_record(self.folder, chat[0], "request", dict(model="auto", prompt="hidden-question"))
        with make_server(self.instance, port=0) as server, \
             patch("cognitive_os.dashboard.llm_status", return_value=dict(installed=[], api="unavailable")) as engine, \
             patch("cognitive_os.dashboard.BrowserWorker.submit") as start:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def fetch(path, code=200, headers=None):
                with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=5)) as client:
                    client.request("GET", path, headers=headers or {})
                    response = client.getresponse()
                    body = response.read().decode()
                    self.assertEqual(response.status, code, path)
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    return body
            def listing(path, keys):
                body = fetch(path)
                self.assertEqual(re.findall(r'href="(?:/chat/|/model-lab\?job=)([0-9a-f]{32})', body), keys)
                for text in ("hidden-", "token", "<form", "http-equiv", "/model-results/"):
                    self.assertNotIn(text, body)
                return body
            try:
                pages = [("/chat", chat, lab), ("/model-lab", lab, chat)]
                for path, keys, other in pages:
                    self.assertIn(f'href="{path}?older={keys[31]}"', fetch(path))
                engine.reset_mock()
                append(61, 62)
                expected = queue.jobs()
                with patch.object(JobQueue, "jobs", side_effect=AssertionError), \
                     patch("cognitive_os.dashboard._ModelForms.issue", side_effect=AssertionError), \
                     patch("cognitive_os.chat_page.load_record", side_effect=AssertionError), \
                     patch("cognitive_os.model_lab.result_files", side_effect=AssertionError):
                    for path, keys, other in pages:
                        middle = listing(path+"?older="+keys[31], keys[30:0:-1])
                        self.assertEqual(middle.count(" · 失败 · "), 30)
                        self.assertIn("?newer="+keys[30], middle)
                        self.assertIn("?older="+keys[1], middle)
                        self.assertNotIn("?older=", listing(path+"?older="+keys[1], [keys[0]]))
                        listing(path+"?newer="+keys[0], keys[30:0:-1])
                        listing(path+"?newer="+keys[30], keys[60:30:-1])
                        self.assertNotIn("?newer=", listing(path+"?newer="+keys[60], [keys[61]]))
                        listing(path+"?history", keys[61:31:-1])
                        for query in ("older="+other[5], "newer="+other[2], "older="+keys[0],
                                      "newer="+keys[-1], "older="+keys[2]+"&older="+keys[3],
                                      "older="+keys[3]+"&job="+keys[2], "history&", "older=bad", "older="+"f"*32):
                            fetch(path+"?"+query, 404)
                        fetch(path+"?history", 403, {"Sec-Fetch-Site": "cross-site"})
                engine.assert_not_called()
                self.assertIn("hidden-question", fetch("/chat/"+chat[0]))
                self.assertIn('id="selected"', fetch("/model-lab?job="+lab[0]))
                start.assert_not_called()
                self.assertEqual(queue.jobs(), expected)
            finally:
                server.shutdown()
                thread.join(5)

    def test_unreadable_dialogue_keeps_only_the_receipt_and_never_issues_a_retry(self):
        job = dict(project="llm_chat", id=self.key, state="succeeded", created_at="then", exit_code=0)
        menu = dict(installed=[dict(name="writer", digest="a"*64)], api="ready")
        def blocked():
            html = render_chat(self.instance, menu, "private-token", [job], self.key,
                               issue=lambda *a, **kw: self.fail("unexpected form"))
            for text in (self.key, "未重新发送", "/chat?history", "succeeded"):
                self.assertIn(text, html)
            for text in ("private-token", "<form", "http-equiv", "private-", "<pre>"):
                self.assertNotIn(text, html)
        request = self.folder / f"request-{self.key}.json"
        answer = self.folder / f"answer-{self.key}.json"
        valid = dict(model="writer", prompt="private-question")
        write_record(self.folder, self.key, "answer", dict(valid, response="private-answer"))
        blocked()
        for body in ("{}", "[", "[]", "["*1200 + "]"*1200,
                     '{"model":"writer","prompt":"\\ud800"}',
                     '{"model":"writer","prompt":"private-wrong","prompt":"private-question"}',
                     json.dumps(dict(valid, prompt="private-other")), json.dumps(dict(valid, prompt=[]))):
            request.write_text(body, encoding="utf-8")
            blocked()
            self.assertEqual(request.read_text(encoding="utf-8"), body)
        request.write_text(json.dumps(valid), encoding="utf-8")
        job["exit_code"] = 1
        blocked()
        job["exit_code"] = 0
        self.assertIn("private-answer", self.page())
        answer.write_text('{"response":"private-first","response":"private-second"}', encoding="utf-8")
        blocked()

    def test_linked_dialogue_is_not_presented_as_the_selected_record(self):
        write_record(self.folder, self.key, "request", dict(model="writer", prompt="private-question"))
        write_record(self.folder, self.key, "answer", dict(response="private-answer"))
        copy = self.folder / "other.json"
        os.link(self.folder / f"answer-{self.key}.json", copy)
        html = self.page()
        self.assertIn("未重新发送", html)
        self.assertNotIn("private-", html)

    def test_old_record_stays_readable_without_claiming_engine_confirmation(self):
        write_record(self.folder, self.key, "request", dict(model="auto", prompt="问题"))
        write_record(self.folder, self.key, "answer", dict(response="<旧回答>", model="saved:1",
                     routing=dict(router="other:7"), done_reason="length"))
        path = self.folder / f"answer-{self.key}.json"
        original = path.read_bytes()
        page = self.page()
        self.assertIn("型号未核实", page)
        self.assertIn("&lt;旧回答&gt;", page)
        self.assertIn("saved:1", page)
        self.assertIn("内容可能不完整", page)
        self.assertNotIn("实际执行模型", page)
        self.assertEqual(path.read_bytes(), original)

    def test_old_record_conflict_or_loss_does_not_release_unrelated_answer(self):
        write_record(self.folder, self.key, "request", dict(model="legacy:1", prompt="问题"))
        self.assertIn("未重新发送", self.page())
        for conflict in (dict(model="wrong:1"), dict(prompt="其他问题"), dict(settings=dict(model="wrong:1")),
                         dict(routing=[])):
            path = self.folder / f"answer-{self.key}.json"
            path.write_text(json.dumps(dict(response="不相干", **conflict)), encoding="utf8")
            self.assertNotIn("不相干", self.page())
            self.assertIn("未重新发送", self.page())

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_automatic_and_named_reopen_match_selection_and_refuse_replay_or_swap(self, send):
        def engine(path, payload=None, timeout=None):
            if path == "/api/tags":
                return dict(models=[dict(name="selected:1", size=9)])
            if path == "/api/show":
                return dict(capabilities=["completion"])
            self.assertEqual(path, "/api/generate")
            return dict(model="selected:1", response="唯一回答", done=True, done_reason="stop")
        send.side_effect = engine
        for key, model in ((self.key, "auto"), ("b"*32, "selected:1")):
            write_record(self.folder, key, "request", dict(model=model, prompt="同句"))
            with chdir(self.folder):
                run_request(key)
                send.reset_mock()
                with self.assertRaises(ValueError):
                    run_request(key)
            page = self.page(key)
            self.assertIn("引擎回报型号 selected:1", page)
            self.assertIn("唯一回答", page)
            if model == "auto":
                self.assertIn("无法核实智能选择的执行版本", page)
            send.assert_not_called()
        path = self.folder / f"answer-{self.key}.json"
        answer = load_record(self.folder, self.key, "answer")
        other = "c" * 32
        write_record(self.folder, other, "request", dict(model="auto", prompt="同句"))
        write_record(self.folder, other, "answer", answer)
        self.assertNotIn("唯一回答", self.page(other))
        for change in (dict(response="替换回答"), dict(reported_model="other:7"), dict(routing=dict(candidates=[]))):
            path.write_text(json.dumps(dict(answer, **change)), encoding="utf8")
            self.assertIn("未重新发送", self.page())
            self.assertNotIn("替换回答", self.page())
        send.assert_not_called()

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_auto_checks_execution_before_show_before_send_and_after_answer(self, send):
        from cognitive_os.ollama_adapter import UnconfirmedVersion
        pin = "a"*64
        for n, stage in enumerate(("before_show", "after_show", "after_answer", "stable")):
            key = str(n)*32
            write_record(self.folder, key, "request", {"model":"auto", "prompt":"合成"})
            reads = []
            def engine(path, payload=None, timeout=None):
                reads.append(path)
                if path == "/api/ps":
                    return dict(models=[])
                if path == "/api/tags":
                    changed = ((stage == "before_show" and reads.count(path) >= 4) or
                               (stage == "after_show" and reads.count("/api/show") == 2) or
                               (stage == "after_answer" and "/api/generate" in reads))
                    digest = "b"*64 if changed else ("sha256:"+pin.upper() if len(reads)>1 else pin)
                    return dict(models=[dict(name="one:1", size=10, digest=digest)])
                if path == "/api/show":
                    return dict(capabilities=["completion"])
                self.assertEqual(path, "/api/generate")
                return dict(done=True, model="one:1", response="合成回复")
            send.side_effect = engine
            with self.subTest(stage=stage), chdir(self.folder):
                if stage != "stable":
                    with self.assertRaises(UnconfirmedVersion):
                        run_request(key)
                    self.assertFalse((self.folder/f"answer-{key}.json").exists())
                else:
                    run_request(key)
                    self.assertIn("智能选择的执行模型 · " + pin[:12], self.page(key))
                    answer = load_record(self.folder, key, "answer")
                    self.assertNotIn("catalog_digest", answer)
                    self.assertEqual(answer["routing"]["execution"], dict(model="one:1", digest=pin))
                    answer["routing"]["execution"]["digest"] = "d"*64
                    (self.folder/f"answer-{key}.json").write_text(json.dumps(answer), encoding="utf-8")
                    self.assertNotIn("合成回复", self.page(key))
                self.assertEqual(reads.count("/api/generate"), int(stage in ("after_answer", "stable")))

    def test_policy_change_at_each_model_boundary_does_not_reroute_or_keep_an_answer(self):
        from cognitive_os.chat_page import DialoguePermissionError
        policy = self.instance.parent / "owner.toml"
        original = 'subject="fixture"\ngoal="demo"\nhubs=["hub"]\nexecutors=["writer"]'
        changed = original.replace("writer", "other")
        pin = "a"*64
        models = [dict(name=name, size=9, digest=pin) for name in ("hub", "writer")]
        for when, model, sent, code in (
                ("hub-show", "auto", [], 48), ("hub-response", "auto", ["hub"], 49),
                ("writer-show", "auto", ["hub"], 49), ("writer-show", "writer", [], 48),
                ("answer", "writer", ["writer"], 50), ("answer", "auto", ["hub", "writer"], 50)):
            policy.write_text(original, encoding="utf8")
            key = enqueue_chat(self.instance, JobQueue(self.instance), model, "合成问题",
                               defer_validation=True, catalog_pin=None if model == "auto" else pin)
            calls = []

            def engine(path, payload=None, timeout=None):
                if path == "/api/tags":
                    return dict(models=models)
                if path == "/api/ps":
                    return dict(models=[])
                if path == "/api/show":
                    if when == "hub-show" or (when == "writer-show" and (model != "auto" or calls)):
                        policy.write_text(changed, encoding="utf8")
                    return dict(capabilities=["completion"])
                self.assertEqual(path, "/api/generate")
                calls.append(payload["model"])
                if when == ("hub-response" if "format" in payload else "answer"):
                    policy.write_text(changed, encoding="utf8")
                text = '{"model":"writer","reason":"valid"}' if "format" in payload else "不应保存"
                return dict(done=True, model=payload["model"], response=text)

            with self.subTest(when=when, model=model), chdir(self.folder), \
                    patch("cognitive_os.ollama_adapter.request_json", side_effect=engine), \
                    patch("cognitive_os.model_router.request_json", side_effect=engine):
                with self.assertRaises(DialoguePermissionError) as failure:
                    run_request(key, None if model == "auto" else "--catalog="+pin)
                self.assertEqual(failure.exception.exit_code, code)
                self.assertEqual(calls, sent)
                self.assertFalse((self.folder / f"answer-{key}.json").exists())
                self.assertEqual(load_record(self.folder, key, "request")["prompt"], "合成问题")

    def test_new_policy_cannot_redirect_a_waiting_request_or_trigger_router_fallback(self):
        from cognitive_os.chat_page import DialoguePermissionError
        policy = self.instance.parent / "owner.toml"
        original = 'subject="fixture"\ngoal="demo"\nhubs=["hub"]\nexecutors=["writer"]'
        key = enqueue_chat(self.instance, JobQueue(self.instance), "auto", "合成问题", True)
        def install_policy(name):
            policy.write_text(original, encoding="utf8")
            return ["completion"]
        models = [dict(name=name, bytes=9) for name in ("hub", "writer")]
        with chdir(self.folder), patch("cognitive_os.model_router.status", return_value={"installed":models}), \
                patch("cognitive_os.model_router.model_details", side_effect=install_policy) as probe, \
                patch("cognitive_os.model_router.request_json") as router, \
                patch("cognitive_os.chat_page.generate_text") as answer:
            with self.assertRaises(DialoguePermissionError) as failure:
                run_request(key)
            self.assertEqual(failure.exception.exit_code, 48)
            self.assertTrue(probe.called)
            probe.reset_mock()
            with self.assertRaises(DialoguePermissionError):
                run_request(key)
            probe.assert_not_called()
            router.assert_not_called()
            answer.assert_not_called()

    def test_policy_with_no_executors_does_not_report_a_missing_engine(self):
        policy = self.instance.parent / "owner.toml"
        policy.write_text('subject="fixture"\ngoal="demo"\nhubs=["hub"]\nexecutors=[]')
        status = dict(api="ready", auto_available=True, installed=[dict(name="writer", digest="a"*64)])
        page = render_chat(self.instance, status, "token", [])
        self.assertIn("没有可选的对话模型", page)
        self.assertNotIn("未发现本地", page)
        self.assertNotIn("<form", page)

    def test_changed_snapshot_and_unreadable_authority_preserve_failed_receipt_without_send(self):
        from cognitive_os.chat_page import DialoguePermissionError
        from cognitive_os.owner_control import read_policy
        policy = self.instance.parent / "owner.toml"
        policy.write_text('subject="fixture"\ngoal="demo"\nhubs=["hub"]\nexecutors=["writer"]')
        owner = read_policy(self.instance.parent)
        write_record(self.folder, self.key, "request", dict(model="writer", prompt="合成问题",
                     owner_revision=owner["revision"], owner_snapshot=owner | {"goal":"different"}))
        with chdir(self.folder), patch("cognitive_os.chat_page.generate_text") as send:
            with self.assertRaises(DialoguePermissionError):
                run_request(self.key)
            send.assert_not_called()
        policy.write_text("private_invalid=")
        status = dict(api="ready", auto_available=True, installed=[dict(name="writer", digest="a"*64)])
        for code, msg in ((48, "问题未发送"), (49, "未发给回答模型"), (50, "本次回答未保存")):
            job = dict(project="llm_chat", id=self.key, state="failed", exit_code=code, created_at="then")
            page = render_chat(self.instance, status, "token", [job], self.key)
            self.assertIn(msg, page)
            self.assertIn("不会自动重试", page)
            self.assertIn("暂停发送", page)
            self.assertNotIn("<form", page)
            self.assertNotIn("private_invalid", page)

    def test_routed_version_must_match_executor_and_return(self):
        from cognitive_os.ollama_adapter import UnconfirmedVersion
        pin = "a"*64
        write_record(self.folder, self.key, "request", dict(model="auto", prompt="合成问题"))
        route = {"execution": dict(model="writer", digest=pin), "candidates":["writer"], "router":"hub"}
        with patch("cognitive_os.chat_page.choose_text_model", return_value=("writer",route)), \
             patch("cognitive_os.chat_page.generate_text") as call, chdir(self.folder):
            for returned in ({}, dict(catalog_digest="b"*64)):
                call.return_value = returned
                with self.assertRaises(UnconfirmedVersion):
                    run_request(self.key)
                call.assert_called_with("writer", "合成问题", catalog_pin=pin, before_send=ANY)
            route["execution"]["model"] = "hub"
            call.reset_mock()
            with self.assertRaises(UnconfirmedVersion):
                run_request(self.key)
            call.assert_not_called()
        self.assertFalse((self.folder/f"answer-{self.key}.json").exists())

    def test_request_and_answer(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            identifier = "a" * 32
            write_record(folder, identifier, "request", {"model": "test:9b", "prompt": "你好"})
            previous = Path.cwd()
            try:
                os.chdir(folder)
                with patch("cognitive_os.chat_page.generate_text", return_value={"response": "你好！"}) as generate:
                    run_request(identifier)
                generate.assert_called_once_with("test:9b", "你好", catalog_pin=None, before_send=ANY)
                self.assertEqual(load_record(folder, identifier, "answer")["response"], "你好！")
            finally:
                os.chdir(previous)

    def test_prompt_limit(self):
        for invalid in ("", " ", "a" * 2001):
            with self.assertRaises(ValueError):
                validate_prompt(invalid)

    def test_failed_jobs_report_only_known_failure_categories(self):
        from cognitive_os.model_lab import render_lab
        from cognitive_os.ollama_adapter import IncompleteText, UnconfirmedModel
        write_record(self.folder, self.key, "request", dict(model="named:1", prompt="合成问题"))
        status = dict(api="unavailable", installed=[])
        for code, note in ((UnconfirmedModel.exit_code, "型号缺失或不符"),
                           (IncompleteText.exit_code, "未返回完整正文")):
            job = dict(id=self.key, state="failed", exit_code=code, created_at="then", error="secret error")
            for page in (render_chat(self.instance, status, "token", [dict(job, project="llm_chat")], self.key),
                         render_lab(self.instance, status, "token", [dict(job, project="llm_sample")])):
                self.assertIn(note, page)
                self.assertNotIn("secret error", page)

    @patch("cognitive_os.ollama_adapter.model_details", return_value=["completion"])
    def test_queue_prompt_not_in_argv(self, details):
        with TemporaryDirectory() as temp:
            instance = Path(temp).resolve() / "instance.toml"
            instance.write_text("schema_version = 1\n", encoding="utf-8")
            queue = JobQueue(instance)
            identifier = enqueue_chat(instance, queue, "test:9b", "<script>private</script>")
            job = queue.claim(identifier)
            self.assertNotIn("private", job["argv"])
            self.assertEqual(job["id"], identifier)
            html = render_chat(instance, {"installed": [], "api": "ready"}, "token", queue.jobs(), identifier)
            self.assertIn("&lt;script&gt;private&lt;/script&gt;", html)
            self.assertNotIn("<script>", html)
            queue.finish(identifier, "interrupted")

    @patch("cognitive_os.ollama_adapter.model_details", return_value=["embedding"])
    def test_embedding_rejected(self, details):
        with TemporaryDirectory() as temp:
            instance = Path(temp) / "instance.toml"
            instance.write_text("schema_version = 1\n", encoding="utf-8")
            queue = JobQueue(instance)
            with self.assertRaises(ValueError):
                enqueue_chat(instance, queue, "embedding:4b", "test")
            self.assertEqual(queue.jobs(), [])
