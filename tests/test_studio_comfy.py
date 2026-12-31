import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import call, patch
import uuid

from test_studio import png
from init_instance import initialize
from cognitive_os import studio_comfy as c, studio_image_setup as setup, studio_tools as tools
from cognitive_os.studio import Studio


class ImageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(c, "BASE", self.root/"engine"))
        self.enterContext(patch.object(c, "ROOT", self.root))
        # The portable runtime now requires an explicit layout even before
        # showing the confirmation prompt. Keep all paths in this fixture.
        home=self.root/"Software"/"ComfyUI-fixture"
        self.enterContext(patch.object(setup,"HOME",home))
        self.enterContext(patch.object(setup,"ENGINE",home/"ComfyUI_windows_portable"))
        self.enterContext(patch.object(setup,"CACHE",self.root/"engine"/"downloads"))

    def test_decline(self):
        with patch("builtins.input", return_value="n"), patch.object(setup,"release") as api:
            with self.assertRaises(SystemExit):
                setup.install()
            api.assert_not_called()
        self.assertFalse(c.BASE.exists())

    def test_missing_software_root_refuses_before_download(self):
        with patch.object(c,"ROOT",None),patch.object(setup,"release") as release,patch.object(setup,"fetch") as fetch:
            with self.assertRaisesRegex(ValueError,"未指定图片环境"):
                setup.install()
            release.assert_not_called();fetch.assert_not_called()

    def test_resume_and_refuse_overwrite(self):
        path = self.root/"file"
        partial = self.root/"file.part"
        partial.write_bytes(b"abc")
        sha = hashlib.sha256(b"abc").hexdigest()
        with patch.object(setup.subprocess,"run") as curl:
            setup.fetch("https://example.invalid",path,sha)
            with self.assertRaises(ValueError):
                setup.fetch("https://example.invalid",path,"0"*64)
            curl.assert_not_called()
        self.assertEqual(path.read_bytes(), b"abc")

    def test_reject_corruption(self):
        with patch.dict(os.environ,SystemRoot=str(self.root)), patch.object(setup.subprocess,"run"):
            with self.assertRaises(ValueError):
                setup.fetch("https://example.invalid",self.root/"file","0"*64)
        self.assertFalse((self.root/"file").exists())

    def test_legacy_opt_in(self):
        with patch.object(tools,"catalog",return_value=[]) as cat, patch.object(tools,"resident"), patch.object(tools.inventory,"probe_nvidia"):
            normal=tools.diagnostics()
            self.assertIsNone(normal["images"])
            cat.assert_called_once_with(report=normal, install_checks=normal["install_checks"])
            cat.reset_mock()
            legacy=tools.diagnostics(True)
            self.assertEqual(legacy["images"],[])
            self.assertEqual(cat.call_args_list,[call(report=legacy, install_checks=legacy["install_checks"]),call(True)])

    def test_wrong_service(self):
        with patch.object(c,"request",return_value={"system":{"argv":[]}}):
            with self.assertRaises(ValueError):
                c.profile()

    def test_wrong_history(self):
        uid = str(uuid.uuid4())
        responses = [dict(prompt_id=uid),{uid:dict(prompt=[1,uid,{}])}]
        with patch.object(c,"request",side_effect=responses):
            with self.assertRaisesRegex(ValueError,"工作流"):
                c.generate(dict(seed=1),b"test",lambda *args: None)

    def test_loopback(self):
        uid = str(uuid.uuid4())
        image = png(1024,1024)
        flows = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def reply(self,data,typ="application/json"):
                raw = data if isinstance(data,bytes) else json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type",typ)
                self.send_header("Content-Length",str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                flows.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["prompt"])
                self.reply(dict(prompt_id=uid,node_errors={}))

            def do_GET(self):
                if self.path=="/system_stats":
                    self.reply(dict(system=dict(argv=["--base-directory",str(c.BASE),*c.FLAGS],comfyui_version="0.48.0")))
                elif self.path=="/prompt":
                    self.reply(dict(exec_info=dict(queue_remaining=0)))
                elif self.path=="/history/"+uid:
                    result = dict(filename="ComfyUI_temp_a_00001_.png",type="temp",subfolder="")
                    self.reply({uid:dict(prompt=[0,uid,flows[0]],status=dict(status_str="success",completed=True),
                                         outputs={"10":dict(images=[result])})})
                elif self.path.startswith("/view?"):
                    self.reply(image,"image/png")
                else:
                    self.send_error(404)

        http = ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(http.server_close)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        self.addCleanup(http.shutdown)
        self.enterContext(patch.object(c,"PORT",http.server_port))
        self.enterContext(patch.object(tools.inventory,"probe_nvidia",return_value=dict(
            status="ok",devices=[dict(memory_free_mib=20000)])))
        self.enterContext(patch.object(c,"FILES",{k:hashlib.sha256(k.encode()).hexdigest() for k in c.FILES}))
        for k in c.FILES:
            path = c.BASE/"models"/k
            path.parent.mkdir(parents=True)
            path.write_bytes(k.encode())
        app = Studio(initialize(self.root/"demo"))
        project = app.project("test")
        model = c.discover()[0][0]
        def submit():
            return app.submit(project,uuid.uuid4().hex,"comfy","蓝天".encode(),c.NAME,16384,c.SOURCE,"test",model["digest"])
        task = submit()
        before=app.snapshot()["tasks"][0]
        self.assertIsNone(before["comfy_prompt_id"])
        self.assertIsNone(before["comfy_workflow_sha256"])
        app.run(task)
        receipt=app.snapshot()["tasks"][0]
        expected=hashlib.sha256(json.dumps(flows[0],sort_keys=True,ensure_ascii=False,
                                           separators=(",",":")).encode("utf-8")).hexdigest()
        self.assertEqual(receipt["comfy_prompt_id"],uid)
        self.assertEqual(receipt["comfy_workflow_sha256"],expected)
        with app.transaction() as db:
            for _ in range(101):
                db.execute("INSERT INTO events(task,stamp,action,note) VALUES(?,?,?,?)",
                           (task,"test","test",None))
        self.assertEqual(app.snapshot()["tasks"][0]["comfy_workflow_sha256"],expected)
        self.assertEqual(app.result(task,preview=True),("png",image))
        self.assertEqual(flows,[c.graph("蓝天",int(task[:13],16))])
        task = submit()
        path.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            app.run(task)
        self.assertEqual(len(flows),1)
