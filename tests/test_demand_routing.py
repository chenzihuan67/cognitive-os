from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import TestCase
from unittest.mock import Mock, patch

from cognitive_os.model_router import choose_text_model
from cognitive_os.demand_runtime import DemandRuntime


class LegacyModelTests(TestCase):
    def setUp(self):
        from cognitive_os.studio_profiles import LOCAL_TEXT
        self.tag = "gemma4:31b-it-q4_K_M"
        self.pin = LOCAL_TEXT[self.tag].digest
        self.trial = dict(name=self.tag,bytes=200,digest=self.pin)
        self.alias = dict(name="retag:latest",bytes=200,digest="SHA256:"+self.pin.upper())
        self.safe = dict(name="prior:latest",bytes=7,digest="f"*64)

    def test_scopes_do_not_modify_the_original_inventory(self):
        from cognitive_os.studio_profiles import legacy_models
        kept = [self.safe,dict(name="gemma4:26b"),dict(name="gpt-oss:20b")]
        rows = [self.trial,self.alias,dict(name="registry.ollama.ai/library/"+self.tag.lower()),
                dict(name="retag"),dict(name="library/RETAG:latest",digest="c"*64)]+kept
        self.assertEqual(legacy_models(rows),kept)
        runtime=DemandRuntime(Mock(),Mock(),Lock())
        report=runtime.report(dict(api="ready",installed=rows))
        self.assertEqual(report["installed"],kept)
        self.assertTrue(report["studio_only"])
        self.assertEqual(len(rows),8)
        runtime.services.executable.return_value=None
        self.assertEqual(runtime.report(dict(api="unavailable"))["installed"],kept)

    def test_dashboard_distinguishes_a_scoped_list_from_an_empty_installation(self):
        from cognitive_os.dashboard import language_catalog
        runtime=DemandRuntime(Mock(),Mock(),Lock())
        for rows in ([self.trial,self.alias],[self.trial,self.safe]):
            text=language_catalog(runtime.report(dict(api="ready",installed=rows)))
            self.assertIn("原工作台",text)
            self.assertNotIn("尚未发现本地模型",text)
            self.assertNotIn(self.tag,text)
            self.assertNotIn(self.alias["name"],text)
            self.assertEqual(self.safe["name"] in text,self.safe in rows)
        self.assertIn("尚未发现本地模型",language_catalog(dict(installed=[])))

    def test_offline_alias_and_reopen_menu(self):
        from hashlib import sha256
        from dataclasses import replace
        from cognitive_os.studio_profiles import LOCAL_TEXT
        from cognitive_os.chat_page import render_chat
        from cognitive_os.model_lab import render_lab
        with TemporaryDirectory() as folder:
            root=Path(folder)
            file=root/"Resources/Models/Ollama/manifests/registry.ollama.ai/library/renamed/latest"
            file.parent.mkdir(parents=True)
            raw=b'{"layers":[{"size":44}]}'
            file.write_bytes(raw)
            services=Mock(root=root)
            services.executable.return_value=file
            preset=replace(LOCAL_TEXT[self.tag],digest=sha256(raw).hexdigest())
            with patch.dict(LOCAL_TEXT,{self.tag:preset}):
                info=DemandRuntime(services,Mock(),Lock()).report(dict(api="unavailable"))
            self.assertTrue(info["studio_only"])
            self.assertEqual(info["installed"],[])
            self.assertFalse(info["auto_available"])
            for page in (render_chat,render_lab):
                html=page(root/"instance.toml",info,"fixture",[])
                self.assertNotIn("renamed",html)
                self.assertNotIn("<option",html)
                self.assertIn("原工作台",html)

    def test_router_does_not_offer_probe_or_call_the_trial(self):
        with patch("cognitive_os.model_router.status") as live, \
                patch("cognitive_os.model_router.model_details",return_value=["completion"]) as details, \
                patch("cognitive_os.model_router.request_json",side_effect=AssertionError):
            live.return_value={"installed":[self.trial,self.alias]}
            with self.assertRaisesRegex(ValueError,"no verified"):
                choose_text_model("synthetic")
            details.assert_not_called()
            live.return_value={"installed":[self.trial,self.alias,self.safe]}
            chosen,route=choose_text_model("synthetic")
            self.assertEqual([chosen],route["candidates"])
            self.assertEqual(route["execution"], {"model":chosen, "digest":self.safe["digest"]})
            details.assert_called_once_with(self.safe["name"], catalog_pin=self.safe["digest"])
            for option in (dict(hub_model=self.tag),dict(hub_pool=[self.alias["name"]]),
                           dict(owner={"hubs":[self.tag],"executors":[self.safe["name"]]})):
                with self.assertRaises(ValueError):
                    choose_text_model("synthetic",**option)

    def test_legacy_web_forms_recheck_the_live_list_before_enqueue(self):
        from http.client import HTTPConnection
        from threading import Thread
        from urllib.parse import urlencode
        import re
        from cognitive_os.dashboard import make_server
        from cognitive_os.queue import JobQueue
        rows=[self.safe,self.trial,self.alias]
        with TemporaryDirectory() as folder, patch("cognitive_os.dashboard.llm_status",
                return_value=dict(api="ready",installed=rows,model_ready=False)):
            instance=Path(folder)/"instance.toml"
            instance.write_text("schema_version = 1\n",encoding="utf-8")
            with make_server(instance,port=0) as server:
                thread=Thread(target=server.serve_forever,daemon=True)
                thread.start()
                try:
                    for path,action,fields in (("/chat","chat_run",dict(prompt="fixture")),
                                               ("/model-lab","model_run",dict(kind="text"))):
                        port=server.server_port
                        conn=HTTPConnection("127.0.0.1",port,timeout=4)
                        try:
                            conn.request("GET",path)
                            response=conn.getresponse()
                            self.assertEqual(response.status,200)
                            page=response.read().decode()
                            self.assertIn(self.safe["name"],page)
                            self.assertNotIn(self.tag,page)
                            self.assertNotIn(self.alias["name"],page)
                            token=re.search(r'name="token" value="([^"]+)"',page).group(1)
                            fields["submission"]=re.search(r'name="submission" value="([0-9a-f]{32})"',page).group(1)
                            for model in (self.tag,self.alias["name"]):
                                body=urlencode(dict(token=token,action=action,model=model,**fields))
                                conn.request("POST","/actions",body,{"Origin":f"http://127.0.0.1:{port}",
                                             "Content-Type":"application/x-www-form-urlencoded"})
                                response=conn.getresponse()
                                response.read()
                                self.assertEqual(response.status,409)
                        finally:
                            conn.close()
                    self.assertEqual(JobQueue(instance).jobs(),[])
                finally:
                    server.shutdown()
                    thread.join(4)

    def test_review_uses_only_the_next_independently_authorized_hub(self):
        from cognitive_os import hub_review as review
        import json
        candidate = dict(name="alternative",digest="b"*64)
        unrelated = dict(name="not-authorized",digest="d"*64)
        owner = dict(hubs=[self.alias["name"],self.safe["name"],candidate["name"]],revision="fixture")
        draft = dict(claim="synthetic source",evidence="synthetic",scope="fixture",
                     value_premise="none",assumptions="none",external_constraints="none",
                     kind="fact",status="self_reported")
        with patch.object(review,"read_policy",return_value=owner), \
                patch.object(review,"knowledge",return_value=dict(origin="fixture",original="synthetic source")), \
                patch.object(review,"status",return_value=dict(installed=[unrelated,self.alias,candidate,self.safe])), \
                patch.object(review,"model_details",return_value=["completion"]) as details, \
                patch.object(review,"generate_text",return_value={"response":json.dumps(draft),
                                                                 "catalog_digest":self.safe["digest"]}) as send:
            self.assertEqual(review.draft_review("fixture",1)["review_hub"],self.safe["name"])
            owner["hubs"]=[self.alias["name"]]
            with self.assertRaisesRegex(ValueError,"no authorized"):
                review.draft_review("fixture",1)
            details.assert_called_once_with(self.safe["name"], catalog_pin=self.safe["digest"])
            self.assertEqual(send.call_count,1)

    def test_changed_hub_is_stopped_before_request_and_fallback(self):
        for others in ([],[dict(self.safe,name="other")]):
            live=[dict(installed=[self.safe]+others),
                  dict(installed=[dict(self.safe,digest=self.pin)]+others)]
            with patch("cognitive_os.model_router.status",side_effect=live), \
                    patch("cognitive_os.model_router.model_details",return_value=["completion"]), \
                    patch("cognitive_os.model_router.request_json",side_effect=AssertionError), \
                    self.assertRaisesRegex(ValueError,"model changed"):
                choose_text_model("synthetic",hub_model=self.safe["name"])

    def test_old_worker_can_neither_infer_nor_embed_after_retag(self):
        from cognitive_os import ollama_adapter as adapter
        for kind in ("text","embedding"):
            live=[dict(installed=[self.safe]),dict(installed=[dict(self.safe,digest=self.pin)])]
            with patch.object(adapter,"status",side_effect=live), \
                    patch.object(adapter,"request_json",return_value={"capabilities":["completion","embedding"]}) as send, \
                    self.assertRaisesRegex(ValueError,"Studio verification"):
                adapter.run_model_test(self.safe["name"],kind)
            self.assertEqual([c.args[0] for c in send.call_args_list],["/api/show"])
        with patch.object(adapter,"status",return_value={"installed":[self.trial,self.alias]}), \
                patch.object(adapter,"request_json",side_effect=AssertionError):
            for name in (self.tag,self.alias["name"]):
                for caps in (None,["completion"]):
                    with self.assertRaises(ValueError):
                        adapter.generate_text(name,"synthetic",caps)


class RoutingTests(TestCase):
    @patch("cognitive_os.model_router.status")
    @patch("cognitive_os.model_router.model_details", return_value=["completion"])
    @patch("cognitive_os.model_router.request_json")
    @patch("cognitive_os.ollama_adapter.request_json", return_value={"models":[]})
    def test_selection_binds_executor_even_when_hub_or_fallback_differs(self, live, request, details, status):
        from cognitive_os.ollama_adapter import UnconfirmedVersion
        writer = dict(name="writer", digest="b"*64, bytes=1)
        hub = dict(name="hub", digest="c"*64, bytes=2)
        rows = dict(installed=[hub, writer])
        status.return_value = rows
        good = dict(model="hub", done=True, response='{"model":"writer","reason":"match"}')
        owner = dict(hubs=["hub"], executors=["writer"], goal="fixture")
        for options in (dict(hub_pool=["hub"]),dict(owner=owner),dict(hub_model="hub")):
            request.return_value = good
            chosen, route = choose_text_model("synthetic", **options)
            self.assertEqual((chosen, route["router"], route["method"]), ("writer","hub","model"))
            self.assertEqual(route["execution"], dict(model="writer",digest="b"*64))
        request.return_value = dict(good, response="invalid")
        chosen, route = choose_text_model("synthetic", hub_model="hub")
        self.assertEqual((chosen, route["method"], route["execution"]["digest"]), ("writer","fallback","b"*64))
        with self.assertRaisesRegex(ValueError, "no valid proposal"):
            choose_text_model("synthetic", owner=owner)
        for target in (writer, hub):
            status.side_effect = [rows, rows, rows, dict(installed=[hub,writer,dict(target,digest="d"*64)])]
            with self.assertRaises(UnconfirmedVersion):
                choose_text_model("synthetic", hub_model="hub")
        status.side_effect = None
        request.reset_mock()
        details.side_effect = UnconfirmedVersion("uncertain")
        live.reset_mock()
        with self.assertRaises(UnconfirmedVersion):
            choose_text_model("synthetic", hub_model="hub")
        request.assert_not_called()
        live.assert_not_called()

    @patch("cognitive_os.model_router.status")
    @patch("cognitive_os.model_router.model_details")
    @patch("cognitive_os.model_router.request_json")
    def test_model_decides_and_invalid_choice_falls_back(self, request, details, status):
        status.return_value = {"installed": [{"name": "qwen3.5:9b", "bytes": 6},
                                              {"name": "large:27b", "bytes": 17},
                                              {"name": "embedding:4b", "bytes": 2}]}
        details.side_effect = lambda name: ["embedding"] if name.startswith("embedding") else ["completion"]
        request.return_value = {"done": True, "response": '{"model":"large:27b","reason":"complex task"}'}
        model, route = choose_text_model("complex task")
        self.assertEqual((model, route["method"]), ("large:27b", "model"))
        request.return_value = {"done": True, "response": '{"model":"embedding:4b","reason":"bad"}'}
        self.assertEqual(choose_text_model("test")[0], "qwen3.5:9b")


    @patch("cognitive_os.model_router.status")
    @patch("cognitive_os.model_router.model_details", return_value=["completion"])
    @patch("cognitive_os.model_router.request_json")
    def test_fixed_hub_routes_to_a_separate_execution_model(self, request, details, status):
        status.return_value = {"installed": [{"name": "qwen3.5:9b", "bytes": 6},
                                              {"name": "custom:7b", "bytes": 4}]}
        request.return_value = {"done": True, "response": '{"model":"qwen3.5:9b","reason":"fit"}'}
        model, route = choose_text_model("task", hub_model="custom:7b")
        self.assertEqual(model, "qwen3.5:9b")
        self.assertEqual(route["hub_source"], "fixed")
        self.assertEqual(request.call_args.args[1]["model"], "custom:7b")
        with self.assertRaisesRegex(ValueError, "configured hub"):
            choose_text_model("task", hub_model="missing:7b")
        request.assert_called_once()

class DemandTests(TestCase):
    @patch("cognitive_os.demand_runtime.request_json", return_value={"models": []})
    def test_idle_only_stops_auto_owned_idle(self, request):
        services = Mock()
        services.status.return_value = {"owned": True}
        queue = Mock()
        queue.jobs.return_value = []
        runtime = DemandRuntime(services, queue, Lock())
        runtime.automatic = True
        runtime.pinned = True
        runtime.idle_check()
        services.stop.assert_not_called()
        runtime.pinned = False
        runtime.idle_check()
        services.stop.assert_called_once()
        self.assertFalse(runtime.automatic)

    @patch("cognitive_os.demand_runtime.status")
    @patch("cognitive_os.demand_runtime.port_open", return_value=False)
    def test_demand_start(self, port, status):
        import json
        import cognitive_os.demand_runtime as module
        services = Mock()
        services.status.return_value = {"owned": False}
        queue = Mock()
        runtime = DemandRuntime(services, queue, Lock())
        status.side_effect = [{"api": "unavailable"}, {"api": "ready"}]
        job = {"project": "llm_chat", "argv": json.dumps(["python", str(Path(module.__file__).with_name("chat_page.py")), "id"])}
        runtime.prepare(job)
        services.start.assert_called_once()
        self.assertTrue(runtime.automatic)
        runtime.close()
