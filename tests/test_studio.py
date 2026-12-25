from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
import zlib

from init_instance import initialize
from cognitive_os import studio_tools as tools, studio_import, instance_archive
from cognitive_os.studio_server import Studio, server

CSV = 'id,amount\n001,2\n001,\n東京,\n001,-2'.encode()
PIN = 'a'*64


def png(width=20, height=10):
    def chunk(name,data):
        return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data))
    return (b'\x89PNG\r\n\x1a\n'+chunk(b"IHDR",struct.pack(">IIBBBBB",width,height,8,2,0,0,0))
            +chunk(b"IDAT",zlib.compress((b'\0'+b'abc'*width)*height))+chunk(b'IEND',b''))


class TestStudio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.config = initialize(self.base/'demo')
        self.app = Studio(self.config)
        self.pid = self.app.project("测试")
        self.req = uuid.uuid4().hex

    def submit(self):
        return self.app.submit(self.pid,self.req,"report",CSV)

    def state(self):
        return self.app.snapshot()["tasks"][0]["state"]

    def test_idempotency_and_acceptance(self):
        t = self.submit()
        self.assertEqual(self.submit(),t)
        with self.assertRaises(ValueError):
            self.app.submit(self.pid,t,'report',b'other')
        self.app.run(t)
        with self.assertRaises(ValueError):
            self.app.result(t)
        with self.assertRaises(ValueError):
            self.app.decide(t,"accept","stale")
        output = self.app.result(t,True)[1]
        totals = json.loads(output)
        self.assertEqual(totals['001'],dict(known_sum=0,rows=3,missing=1))
        self.assertIsNone(totals['東京']['known_sum'])
        self.app.decide(t,"accept",tools.digest(output))
        self.app.close_project(self.pid)
        with self.app.transaction(False) as db:
            self.assertIsNone(db.execute("SELECT input FROM tasks").fetchone()[0])
        with self.assertRaises(ValueError):
            self.app.submit(self.pid,uuid.uuid4().hex,"report",CSV)
        anchor = instance_archive.build(self.config.parent,self.base/"copy")
        instance_archive.build(self.base/"copy",self.base/"restored",anchor)
        restored = Studio(self.base/"restored/data/instance.toml")
        self.assertEqual(restored.result(t)[1],output)
        with restored.transaction() as db:
            db.execute("UPDATE tasks SET output=x'00'")
        with self.assertRaises(ValueError):
            restored.result(t)

    def test_invalid_data(self):
        for raw in (b"",b"id,amount\n",b"id,amount\n,1",b"id,amount\nx,2.5"):
            with self.assertRaises(ValueError):
                tools.report(raw)
        with self.assertRaises(ValueError):
            tools.png_size(png()[:-1])
        with self.assertRaises(ValueError):
            tools.png_size(png()+b"payload")

    def test_revocation_race(self):
        t = self.submit()
        other = Studio(self.config)
        started, release = threading.Event(),threading.Event()
        def execute(*args):
            started.set()
            release.wait(5)
            return b"late"
        with patch.object(tools,"execute",execute), ThreadPoolExecutor(2) as pool:
            f = pool.submit(self.app.run,t)
            self.assertTrue(started.wait(3))
            try:
                with self.assertRaises(ValueError):
                    other.run(t)
                other.decide(t,"revoke")
                with self.assertRaises(ValueError):
                    other.close_project(self.pid)
            finally:
                release.set()
            f.result()
        self.assertEqual(self.state(),"cancelled")
        with self.assertRaises(ValueError):
            other.result(t,True)

    def test_actual_process_loss(self):
        t = self.submit()
        code = """from cognitive_os.studio import Studio,tools
import os,sys
tools.execute = lambda *args: os._exit(17)
Studio(sys.argv[1]).run(sys.argv[2])"""
        self.assertEqual(subprocess.run([sys.executable,'-c',code,str(self.config),t]).returncode,17)
        self.app.recover()
        self.assertEqual(self.state(),"unknown")
        b = self.app.submit(self.pid,uuid.uuid4().hex,"report",CSV)
        with self.assertRaises(ValueError):
            self.app.run(b)
        with self.assertRaises(ValueError):
            self.app.decide(t,"stopped","")
        self.app.decide(t,"stopped","joined test worker exit 17")
        self.app.run(b)
        with self.assertRaises(ValueError):
            self.app.run(t)

    def test_corruption_empty_and_policy(self):
        t = self.submit()
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET input=x'00'")
        with self.assertRaises(ValueError):
            self.app.run(t)
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET input=?",(CSV,))
        with patch.object(tools,"execute",return_value=b''):
            with self.assertRaises(ValueError):
                self.app.run(t)
        self.assertEqual(self.state(),"failed")
        owner = self.config.parent/'owner.toml'
        owner.write_text('subject="owner"\ngoal="test"\nhubs=[]\nexecutors=[]')
        with self.assertRaises(ValueError):
            self.app.submit(self.pid,uuid.uuid4().hex,"text",b"test",name="restricted")

    def test_schema_guard(self):
        with self.app.transaction() as db:
            db.execute("PRAGMA user_version=90")
        with self.assertRaises(ValueError):
            Studio(self.config)

    @unittest.skipUnless(shutil.which("ffmpeg"),"requires FFmpeg with libx264")
    def test_video(self):
        t = self.app.submit(self.pid,self.req,"video",png())
        self.app.run(t)
        self.assertEqual(self.app.result(t,True)[1][4:8],b'ftyp')

    def test_session(self):
        http,url = server(self.app)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        origin,key = url.split('/#')
        for ref,token,expected in [(origin,'bad',403),('http://other',key,403),(origin,key,200)]:
            c=HTTPConnection(*http.server_address)
            c.request('POST','/api',json.dumps(dict(action="snapshot",args={})),
                      {'X-Session':token,'Origin':ref,'Content-Type':'application/json'})
            r=c.getresponse()
            self.assertEqual(r.status,expected)
            r.read()
            c.close()

    def test_import_blocked(self):
        path = self.base/"x.gguf"
        path.write_bytes(b'GGUFtest')
        with patch.object(studio_import,'choose',return_value=path),patch.object(studio_import,'upload') as upload:
            spec=dict(name="demo",pin=PIN)
            with self.assertRaises(ValueError):
                studio_import.install(spec,lambda:None)
            spec["pin"]=tools.digest(path.read_bytes())
            with self.assertRaises(InterruptedError):
                studio_import.install(spec,lambda:(_ for _ in ()).throw(InterruptedError()))
            upload.assert_not_called()

    def test_http_model_lifecycle(self):
        live = {}
        model = dict(name="demo:latest",digest=PIN,size=12)
        class Fake(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b'{}')
                result = {"/api/tags":{"models":[model]},"/api/show":{"capabilities":["completion"]},
                          "/api/version":{"version":"fixture"},"/api/ps":{"models":list(live.values())}}.get(self.path)
                if self.path == "/api/generate":
                    if data["keep_alive"]:
                        live["demo"]=dict(model,size_vram=8)
                    else:
                        live.clear()
                    result = dict(done=True,model=data["model"],response="ok",done_reason="stop")
                    if data.get("prompt")=="wrong":
                        result["model"]="other"
                raw=json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            do_POST=do_GET
        http = ThreadingHTTPServer(('127.0.0.1',0),Fake)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        with patch.object(tools.ollama_adapter,'PORT',http.server_port),patch.object(tools.inventory,'probe_nvidia') as gpu:
            def submit(kind,data):
                return self.app.submit(self.pid,uuid.uuid4().hex,kind,data,model['name'],4,"fixture","test",PIN)
            t=submit("load",b"")
            gpu.return_value=dict(status="ok",devices=[dict(memory_free_mib=None)])
            with self.assertRaises(ValueError):
                self.app.run(t)
            gpu.return_value["devices"][0]["memory_free_mib"]=8
            self.app.run(t)
            self.assertTrue(live)
            text=submit("text",b"hi")
            self.app.run(text)
            self.assertEqual(self.app.result(text,True)[1],b"ok")
            self.app.run(submit("unload",b""))
            self.assertFalse(live)
            with self.assertRaises(ValueError):
                self.app.run(submit("text",b"wrong"))
            self.assertEqual(self.state(),"unknown")
            with self.assertRaises(ValueError):
                self.app.run(submit("text",b"wait"))
            self.app.run(self.submit())

    def test_embedding_only_can_unload_without_text_permission_or_replay(self):
        model = dict(name="embed:latest",digest=PIN,bytes=123)
        name = model["name"]
        calls=[]
        def api(path,data=None):
            if path=="/api/show":return {"capabilities":["embedding"]}
            if path=="/api/version":return {"version":"fixture"}
            self.assertEqual(path,"/api/generate")
            self.assertEqual(data,dict(model=name,stream=False,keep_alive=0))
            calls.append(path)
            return dict(done=True,model=name,done_reason="unload")
        live={name:dict(digest=PIN,bytes=123)}
        with patch.object(tools,"api",side_effect=api),patch.object(tools,"catalog",return_value=[model]), \
             patch.object(tools,"resident",side_effect=[live,live,live,{}]),patch.object(tools,"sleep") as wait:
            for action in ("load","text"):
                with self.assertRaises(ValueError):tools.describe(action,name)
            spec=dict(kind="unload",name=name,model=tools.describe("unload",name))
            tools.preflight(spec)
            self.assertEqual(json.loads(tools.execute(spec,b""))["resident"],{})
            self.assertEqual(wait.call_count,2)
            self.assertEqual(len(calls),1)
        for current in (live,{name:dict(digest="b"*64,bytes=1)}):
            with patch.object(tools,"api",side_effect=api),patch.object(tools,"resident",return_value=current), \
                 patch.object(tools,"sleep") as wait:
                with self.assertRaisesRegex(ValueError,"驻留变化"):tools.execute(spec,b"")
                self.assertEqual(wait.call_count,5 if current==live else 0)
        self.assertEqual(len(calls),3)

    def test_image_binding(self):
        import base64
        spec=dict(kind="image",name="local",model=dict(digest=PIN))
        data=png(512,512)
        response=dict(images=[base64.b64encode(data).decode()],info=json.dumps(dict(sd_model_hash=PIN[:10])))
        with patch.object(tools,"api",return_value=response),patch.object(tools,"describe",return_value=spec["model"]):
            self.assertEqual(tools.execute(spec,b"local test"),data)
            response["info"]=json.dumps(dict(sd_model_hash="b"*10))
            with self.assertRaises(ValueError):
                tools.execute(spec,b"local test")

    def test_import_before_and_after_send(self):
        path = self.base/"test.gguf"
        path.write_bytes(b"GGUFfixture")
        def submit(pin):
            return self.app.submit(self.pid,uuid.uuid4().hex,"import",b"",source="fixture",
                                   license_note="sample",pin=pin)
        with patch.object(studio_import,"choose",return_value=path),patch.object(studio_import,"upload") as send:
            with self.assertRaises(ValueError):
                self.app.run(submit(PIN))
            send.assert_not_called()
            self.assertEqual(self.state(),"failed")
            send.side_effect=TimeoutError()
            with self.assertRaises(TimeoutError):
                self.app.run(submit(tools.digest(path.read_bytes())))
            self.assertEqual(self.state(),"unknown")

    def test_receipt_tamper(self):
        t=self.submit()
        self.app.run(t)
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET state='accepted'")
        with self.assertRaises(ValueError):
            Studio(self.config)

        with self.assertRaises(ValueError):
            self.app.result(t)

    def test_distinct_projects(self):
        t=self.submit()
        p=self.app.project("测试")
        self.assertNotEqual(self.pid,p)
        self.app.close_project(p)
        self.app.run(t)
        self.assertEqual(self.state(),"review")
        self.app.decide(t,"revoke")
        self.app.close_project(self.pid)
        with self.assertRaises(ValueError):
            self.app.result(t,True)

    def test_launcher_restart(self):
        from cognitive_os import studio_server
        import os
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(studio_server.webbrowser,"open"),patch(
                "http.server.ThreadingHTTPServer.serve_forever"),patch("builtins.print"):
            studio_server.main()
            studio_server.main()
        self.assertTrue((self.base/"CognitiveOS-Studio-v1/.cognitive-os/studio.sqlite3").exists())

    def test_finished_text_and_old_attempts(self):
        name = "qwen3.5:9b"
        model = dict(name=name,digest=PIN)
        def submit():
            return self.app.submit(self.pid,uuid.uuid4().hex,"text",b"hello",name,10,"fixture","test",PIN)
        with patch.object(tools,"describe",return_value=model),patch.object(tools,"preflight"),patch.object(tools,"api") as api:
            for reason,body,msg in [("length","partial","长度"),("stop"," ","正文"),(None,"answer","原因")]:
                api.return_value=dict(model=name,done=True,done_reason=reason,response=body,eval_count=1024)
                t=submit()
                with self.assertRaisesRegex(tools.FinishedTextError,msg):
                    self.app.run(t)
                self.assertEqual(self.state(),"failed")
                self.assertIs(api.call_args.args[1]["think"],False)
                self.assertEqual(api.call_args.args[1]["options"]["num_predict"],4096)
                self.assertEqual(self.app.draft(t,self.pid),"hello")
                with self.assertRaises(ValueError):
                    self.app.result(t,True)
                with self.assertRaises(ValueError):
                    self.app.draft(t,"other")
            for failure in [TimeoutError(),dict(model=name,done=False,done_reason="length")]:
                api.side_effect=[failure]
                t=submit()
                with self.assertRaises((TimeoutError,ValueError)):
                    self.app.run(t)
                self.assertEqual(self.state(),"unknown")
                with self.assertRaises(ValueError):
                    self.app.draft(t,self.pid)
                self.app.decide(t,"stopped","fixture terminated")
                self.assertEqual(Studio(self.config).draft(t,self.pid),"hello")
            api.side_effect=None
            api.return_value=dict(model=name,done=True,done_reason="stop",response="answer")
            self.assertEqual(tools.execute(dict(kind="text",name=name,model=model),b"old"),b"answer")
            self.assertEqual(api.call_args.args[1]["options"],dict(num_predict=1024))
            self.assertNotIn("think",api.call_args.args[1])
            self.app.close_project(self.pid)
            with self.assertRaises(ValueError):
                self.app.draft(t,self.pid)
