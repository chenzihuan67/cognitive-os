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
            with patch.object(tools.ollama_adapter,'request_json',return_value={'models':[]}), \
                 self.assertRaises(InterruptedError):
                studio_import.install(spec,lambda:(_ for _ in ()).throw(InterruptedError()))
            upload.assert_not_called()

    def test_import_refuses_occupied_or_unverifiable_target_before_upload(self):
        path = self.base/"verified.gguf"
        path.write_bytes(b"GGUFfixture")
        name = "studio-"+self.req+":latest"
        spec = dict(name=name,pin=tools.digest(path.read_bytes()))
        entry = dict(name=name,digest=PIN,size=12)
        alias = "registry.ollama.ai/library/"+name.split(":")[0].upper()
        for response in (dict(models=[entry]),dict(models=[dict(name=alias)]),
                         dict(models=[dict(name="other",model=name)]),
                         dict(models=[dict(name=name,remote_host="remote",size=0)]),
                         dict(models=[dict(name="other",model="different")]),
                         dict(models=[{}]),dict(models=None),dict(error="offline",models=[])):
            with self.subTest(response=response), \
                 patch.object(tools.ollama_adapter,"request_json",return_value=response), \
                 patch.object(studio_import,"api") as create,patch.object(studio_import,"upload") as send:
                with self.assertRaises(ValueError):
                    studio_import.install(spec,lambda:self.fail("write authorization"),path)
                send.assert_not_called()
                create.assert_not_called()

    def test_import_rechecks_after_picker_before_upload(self):
        path = self.base/"verified.gguf"
        path.write_bytes(b"GGUFfixture")
        tid=self.app.submit(self.pid,self.req,"import",b"",source="fixture",
                            license_note="sample",pin=tools.digest(path.read_bytes()))
        occupied = dict(models=[dict(name="studio-"+tid+":latest",digest=PIN,size=12)])
        with patch.object(tools.ollama_adapter,"request_json",side_effect=[occupied,{"models":[]},occupied]), \
             patch.object(studio_import,"choose",return_value=path) as picker, \
             patch.object(studio_import,"upload") as send,patch.object(studio_import,"api") as create:
            with self.assertRaises(tools.ImportUnavailable):
                self.app.run(tid)
            self.assertEqual(self.state(),"queued")
            picker.assert_not_called()
            with self.assertRaisesRegex(ValueError,"已占用"):
                self.app.run(tid)
            picker.assert_called_once()
            self.assertEqual(self.state(),"failed")
            send.assert_not_called()
            create.assert_not_called()

    def test_import_collision_after_upload_does_not_create_or_resend(self):
        path = self.base/"verified.gguf"
        path.write_bytes(b"GGUFfixture")
        tid=self.app.submit(self.pid,self.req,"import",b"",source="fixture",
                            license_note="sample",pin=tools.digest(path.read_bytes()))
        occupied=dict(models=[dict(name="library/studio-"+tid)])
        with patch.object(tools.ollama_adapter,"request_json",side_effect=[{"models":[]},{"models":[]},occupied]), \
             patch.object(studio_import,"choose",return_value=path),patch.object(studio_import,"upload") as send, \
             patch.object(studio_import,"api") as create:
            with self.assertRaises(ValueError):
                self.app.run(tid)
            self.assertEqual(self.state(),"unknown")
            reopened = Studio(self.config)
            reopened.recover()
            with self.assertRaises(ValueError):
                reopened.run(tid)
            with self.assertRaises(ValueError):
                reopened.result(tid,preview=True)
            self.assertEqual(self.state(),"unknown")
            send.assert_called_once()
            create.assert_not_called()

    def test_import_requires_fresh_unique_readback_after_create(self):
        path = self.base/"verified.gguf"
        path.write_bytes(b"GGUFfixture")
        name = "studio-"+self.req+":latest"
        spec = dict(name=name,pin=tools.digest(path.read_bytes()))
        entry = dict(name=name,digest=PIN,size=12)
        for rows in ([],[entry,entry],[entry,{}],[dict(entry,size=True)],[dict(entry,digest="partial")],
                     [dict(entry,remote_model="remote")],[dict(entry,name=name.split(":")[0])],[entry]):
            calls=[]
            def tags(route):
                self.assertEqual(route,"/api/tags")
                calls.append("tags")
                return {"models":rows if "create" in calls else []}
            def upload(stream,digest):
                calls.append("upload")
                self.assertEqual(tools.digest(stream.read()),digest)
            def create(route,params):
                calls.append("create")
                self.assertEqual(route,"/api/create")
                self.assertEqual(params,dict(model=name,files={"model.gguf":"sha256:"+spec["pin"]},stream=False))
                return {"status":"success"}
            with self.subTest(rows=rows),patch.object(tools.ollama_adapter,"request_json",side_effect=tags), \
                 patch.object(studio_import,"upload",side_effect=upload),patch.object(studio_import,"api",side_effect=create):
                authorize=lambda:calls.append("authorize")
                if rows==[entry]:
                    receipt=json.loads(studio_import.install(spec,authorize,path))
                    self.assertEqual(receipt,dict(source_sha256=spec["pin"],installed=dict(name=name,digest=PIN,bytes=12)))
                else:
                    with self.assertRaises(ValueError):
                        studio_import.install(spec,authorize,path)
                self.assertEqual(calls,["tags","authorize","upload","tags","authorize","create","tags"])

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

    def test_load_duplicate_admission_is_atomic_and_preserves_original_identity(self):
        name="warm:latest"
        model=dict(name=name,digest=PIN,bytes=12)
        def submit(key,pid=self.pid,limit=4):
            return self.app.submit(pid,key,"load",b"",name,limit,"fixture","test",PIN)
        def offer(key):
            try:return submit(key)
            except tools.PendingLoad:return None
        with patch.object(tools,"describe",return_value=model),ThreadPoolExecutor(2) as pool:
            keys=[uuid.uuid4().hex for _ in range(2)]
            ids=list(pool.map(offer,keys))
            self.assertEqual(ids.count(None),1)
            original=next(i for i in ids if i)
            self.assertEqual(original,submit(original))
            self.assertEqual(len(self.app.snapshot()["tasks"]),1)
            other=self.app.project("other")
            self.assertTrue(submit(uuid.uuid4().hex,pid=other))
            self.assertTrue(submit(uuid.uuid4().hex,limit=8))
            self.app.decide(original,"revoke")
            self.assertTrue(submit(uuid.uuid4().hex))

    def test_unload_duplicate_registration_and_reopen_keep_original_id(self):
        name="release:latest"
        model=dict(name=name,digest=PIN)
        def submit(key):
            return self.app.submit(self.pid,key,"unload",b"",name,pin=PIN)
        def offer(key):
            try:return submit(key)
            except tools.PendingUnload:return None
        with patch.object(tools,"describe",return_value=model),ThreadPoolExecutor(2) as pool:
            ids=list(pool.map(offer,[uuid.uuid4().hex for _ in range(2)]))
            self.assertEqual(ids.count(None),1)
            original=next(i for i in ids if i)
            self.app=Studio(self.config)
            self.assertEqual(submit(original),original)
            self.assertIsNone(offer(uuid.uuid4().hex))
            self.assertEqual(len(self.app.snapshot()["tasks"]),1)
            live={name:dict(digest=PIN,bytes=1)}
            with patch.object(tools,"catalog",return_value=[model]), \
                    patch.object(tools,"resident",side_effect=[live,live,{}]), \
                    patch.object(tools,"api",return_value=dict(done=True,model=name)) as call:
                self.app.run(original)
                call.assert_called_once_with("/api/generate",dict(model=name,stream=False,keep_alive=0))
            self.assertEqual(self.state(),"review")
            again=submit(uuid.uuid4().hex)
            self.assertNotEqual(again,original)
            self.app.decide(again,"revoke")
            self.assertTrue(submit(uuid.uuid4().hex))

    def test_load_refuses_late_catalog_resource_or_residence_change_without_post(self):
        name="warm:latest"
        model=dict(name=name,digest=PIN)
        high=dict(status="ok",devices=[dict(memory_free_mib=12)])
        low=dict(status="ok",devices=[dict(memory_free_mib=3)])
        for mode in ("version","memory","other","alias","unreadable"):
            ident=uuid.uuid4().hex
            current=dict(model,digest="e"*64) if mode=="version" else model
            conflict={"other":{name:dict(digest="d"*64)},"alias":{"renamed":dict(digest=PIN)},
                      "unreadable":ValueError("unknown")}.get(mode,{})
            with self.subTest(mode=mode),patch.object(tools,"describe",side_effect=[model,model,current]), \
                    patch.object(tools,"catalog",return_value=[model]), \
                    patch.object(tools,"resident",side_effect=[{},conflict]), \
                    patch.object(tools.inventory,"probe_nvidia",side_effect=[high,low if mode=="memory" else high]), \
                    patch.object(tools,"api") as call:
                self.app.submit(self.pid,ident,"load",b"",name,4,"fixture","test",PIN)
                with self.assertRaises(ValueError) as denied:self.app.run(ident)
                self.assertNotIsInstance(denied.exception,tools.ResourceUnavailable)
                self.app=Studio(self.config)
                row=next(t for t in self.app.snapshot()["tasks"] if t["id"]==ident)
                self.assertEqual(row["state"],"failed")
                with self.assertRaises(ValueError):self.app.run(ident)
                call.assert_not_called()

    def test_lost_load_response_holds_lane_and_refuses_replay_across_restart(self):
        name="warm:latest"
        model=dict(name=name,digest=PIN)
        def submit(key):return self.app.submit(self.pid,key,"load",b"",name,4,"fixture","test",PIN)
        with patch.object(tools,"describe",return_value=model),patch.object(tools,"resident",return_value={}), \
                patch.object(tools,"catalog",return_value=[model]), \
                patch.object(tools.inventory,"probe_nvidia",return_value=dict(status="ok",devices=[dict(memory_free_mib=12)])), \
                patch.object(tools,"api",side_effect=TimeoutError) as call:
            ident=submit(self.req)
            with self.assertRaises(TimeoutError):self.app.run(ident)
            self.app=Studio(self.config)
            self.assertEqual(self.state(),"unknown")
            self.assertEqual(submit(ident),ident)
            with self.assertRaises(tools.PendingLoad):submit(uuid.uuid4().hex)
            with self.assertRaises(ValueError):self.app.run(ident)
            self.assertTrue(self.app.gpu_busy())
            call.assert_called_once_with("/api/generate",dict(model=name,stream=False,keep_alive="5m"))

    def test_unload_rechecks_after_claim_and_never_posts_on_change(self):
        name = "fixture:latest"
        model = dict(name=name, digest=PIN, bytes=1200)
        live = {name:dict(digest=PIN, bytes=0)}
        for mode in ("renamed","missing","swapped","catalog","unreadable"):
            ident = uuid.uuid4().hex
            changed = {"renamed":{"alias":live[name]},"missing":{},
                       "swapped":{name:dict(digest="f"*64,bytes=400)},
                       "catalog":live,"unreadable":ValueError("unknown")}[mode]
            last = dict(model,digest="b"*64) if mode=="catalog" else model
            with self.subTest(mode=mode), patch.object(tools,"describe",side_effect=[model,model,last]), \
                    patch.object(tools,"catalog",return_value=[model]), \
                    patch.object(tools,"resident",side_effect=[live,changed]), patch.object(tools,"api") as call:
                self.app.submit(self.pid,ident,"unload",b"",name,pin=PIN)
                with self.assertRaises(ValueError):
                    self.app.run(ident)
                self.app = Studio(self.config)
                row = next(t for t in self.app.snapshot()["tasks"] if t["id"]==ident)
                self.assertEqual(row["state"],"failed")
                with self.assertRaises(ValueError):
                    self.app.run(ident)
                with self.assertRaises(ValueError):
                    self.app.result(ident,True)
                call.assert_not_called()

    def test_alias_after_unload_stays_unresolved_across_reopen(self):
        name = "fixture:latest"
        model = dict(name=name, digest=PIN, bytes=1200)
        live = {name:dict(digest=PIN, bytes=400)}
        alias = {"renamed:latest":dict(digest="sha256:"+PIN.upper(), bytes=0)}
        with patch.object(tools, "describe", return_value=model), \
                patch.object(tools, "catalog", return_value=[model]), \
                patch.object(tools, "api", return_value=dict(done=True, model=name)) as call, \
                patch.object(tools, "resident", side_effect=[live,live]+[alias]*6) as reads, \
                patch.object(tools, "sleep") as wait:
            ident = self.app.submit(self.pid, self.req, "unload", b"", name, 0, "", "", PIN)
            with self.assertRaisesRegex(ValueError, "驻留变化"):
                self.app.run(ident)
            self.app = Studio(self.config)
            self.assertEqual(self.state(), "unknown")
            with self.assertRaises(ValueError):
                self.app.result(ident, True)
            with self.assertRaises(ValueError):
                self.app.run(ident)
            self.assertEqual((reads.call_count, wait.call_count), (8,5))
            call.assert_called_once_with("/api/generate", dict(model=name, stream=False, keep_alive=0))

    def test_residence_receipt_is_scoped_and_rechecks_alias_only_by_reading(self):
        name = "fixture:latest"
        model = dict(name=name, digest=PIN)
        current = {name:dict(digest=PIN, bytes=0)}
        unrelated = {"another:latest":dict(digest="b"*64, bytes=512)}
        alias = {"alias":dict(digest="SHA256:"+PIN, bytes=0)}
        for kind, samples, expected in (
                ("load", [{**current, **unrelated}], current),
                ("unload", [current, alias, unrelated], {})):
            with self.subTest(kind=kind), patch.object(tools, "describe", return_value=model), \
                    patch.object(tools, "api", return_value=dict(done=True, model=name)) as generate, \
                    patch.object(tools, "resident", side_effect=samples) as reads, patch.object(tools,"sleep"):
                out = tools.execute(dict(kind=kind,name=name,model=model), b"")
                self.assertEqual(json.loads(out), dict(action=kind,model=name,scope="target",resident=expected))
                self.assertEqual((generate.call_count, reads.call_count), (1,len(samples)))

    def test_runner_fields_and_qualified_duplicates_cannot_certify_residency(self):
        row = dict(name="fixture:latest", digest=PIN, size_vram=0)
        alias = "registry.ollama.ai/library/FIXTURE"
        for rows in ([None], [{}], [dict(row,model=None)], [dict(row,model="other")],
                     [dict(row,size_vram=2**53)], [dict(row,remote_model=False)],
                     [row,dict(row,name=alias)], [dict(row,name=":latest")]):
            with self.subTest(rows=rows), patch.object(tools,"api",return_value={"models":rows}):
                with self.assertRaisesRegex(ValueError,"驻留"):
                    tools.resident()
        with patch.object(tools,"api",return_value={"models":[dict(row,model=alias)]}):
            self.assertEqual(tools.resident(), {row["name"]:dict(digest=PIN,bytes=0)})
        with self.assertRaisesRegex(ValueError,"驻留"):
            tools._released({alias:dict(digest="e"*64)},row["name"],PIN)
        self.assertFalse(tools._released({alias:dict(digest="sha256:"+PIN.upper())},row["name"],PIN))
        self.assertTrue(tools._released({"other":dict(digest="e"*64)},row["name"],PIN))

    def test_partial_residency_cannot_certify_release(self):
        row = dict(name="fixture:latest", digest=PIN, size_vram=0)
        for pin in (None, "", 42, "bad", "a"*63, "x"*64, ["a"*64]):
            with self.subTest(digest=pin), patch.object(tools, "api", return_value={
                    "models":[row,dict(row,name="alias",digest=pin)]}):
                with self.assertRaisesRegex(ValueError,"驻留"):
                    tools.resident()
        with patch.object(tools,"api",return_value={"models":[row]}):
            self.assertEqual(tools.resident(), {row["name"]:dict(digest=PIN,bytes=0)})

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
        with patch.object(tools.ollama_adapter,"request_json",return_value={"models":[]}), \
             patch.object(studio_import,"choose",return_value=path),patch.object(studio_import,"upload") as send:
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

    def test_finished_text_losing_authority_discards_without_blocking_later_work(self):
        name = "demo:latest"
        policy = self.config.parent / "owner.toml"
        owner = 'subject="operator"\ngoal="fixture"\nhubs=[]\nexecutors=["demo:latest"]'
        for change in (owner.replace('"demo:latest"', ''), 'invalid=', owner.replace("fixture","new")):
            policy.write_text(owner, encoding="utf8")
            def reply(path, data):
                self.assertEqual(path, "/api/generate")
                policy.write_text(change, encoding="utf8")
                return dict(done=True, model=name, response="do not retain", done_reason="stop")
            with patch.object(tools, "preflight"), patch.object(tools, "resident", return_value={}), \
                    patch.object(tools, "api", side_effect=reply) as call, \
                    patch.object(tools, "describe", return_value=dict(name=name, digest=PIN)):
                key = self.app.submit(self.pid, uuid.uuid4().hex, "text", b"sample", name, 4, "fixture", "test", PIN)
                self.app.run(key)
                policy.write_text(owner, encoding="utf8")
                reopened = Studio(self.config)
                self.assertFalse(reopened.gpu_busy())
                with reopened.transaction(False) as db:
                    row = db.execute("SELECT state,revoked,output,hash FROM tasks WHERE id=?", (key,)).fetchone()
                    self.assertEqual(tuple(row), ("cancelled", 1, None, None))
                    events = db.execute("SELECT action FROM events WHERE task=? ORDER BY seq", (key,))
                    self.assertEqual([e[0] for e in events], ["queued", "running", "discarded"])
                for action in (lambda: reopened.run(key), lambda: reopened.result(key, True),
                               lambda: reopened.decide(key, "accept", tools.digest(b"do not retain"))):
                    with self.assertRaises(ValueError):
                        action()
                self.assertEqual(call.call_count, 1)

    def test_busy_after_first_read_keeps_original_queued_without_engine_replay(self):
        name = "fixture:latest"
        def enqueue(project):
            return self.app.submit(project,uuid.uuid4().hex,"text",b"fixture",name,4,"fixture","test",PIN)
        with patch.object(tools,"describe",return_value=dict(name=name,digest=PIN)):
            question=enqueue(self.pid)
            racing=enqueue(self.app.project("other"))
        def race(spec):
            if spec["request"]==question:
                with self.assertRaises(TimeoutError):
                    self.app.run(racing)
                self.app.decide(racing,"revoke")
        with patch.object(tools,"preflight",side_effect=race), \
                patch.object(tools,"execute",side_effect=TimeoutError) as execute:
            with self.assertRaises(tools.ResourceUnavailable):
                self.app.run(question)
            self.assertEqual(execute.call_count,1)
            self.assertEqual(execute.call_args.args[0]["request"],racing)
        self.app=Studio(self.config)
        with patch.object(tools,"preflight") as probe:
            with self.assertRaises(tools.ResourceUnavailable):
                self.app.run(question)
            probe.assert_not_called()
        rows={row["id"]:row for row in self.app.snapshot()["tasks"]}
        self.assertEqual(rows[question]["state"],"queued")
        self.assertEqual(rows[racing]["state"],"unknown")
        self.app.run(self.submit())  # independent CPU job
        self.app.decide(racing,"stopped","synthetic worker independently stopped")
        with patch.object(tools,"preflight"),patch.object(tools,"execute",return_value=b"ok") as execute:
            self.app.run(question)
            execute.assert_called_once()
            self.assertEqual(self.app.result(question,True)[1],b"ok")

    def test_text_timeout_with_revocation_keeps_unknown_and_blocks_another_call(self):
        name = "demo:latest"
        policy = self.config.parent / "owner.toml"
        owner = 'subject="operator"\ngoal="fixture"\nhubs=[]\nexecutors=["demo:latest"]'
        policy.write_text(owner, encoding="utf8")
        def timeout(path, data):
            policy.write_text(owner.replace('"demo:latest"', ''), encoding="utf8")
            raise TimeoutError()
        with patch.object(tools, "preflight"), patch.object(tools, "api", side_effect=timeout) as call, \
                patch.object(tools, "describe", return_value=dict(name=name, digest=PIN)):
            first, second = [self.app.submit(self.pid, uuid.uuid4().hex, "text", b"demo", name,
                                             4, "fixture", "test", PIN) for _ in range(2)]
            with self.assertRaises(TimeoutError):
                self.app.run(first)
            policy.write_text(owner, encoding="utf8")
            reopened = Studio(self.config)
            self.assertTrue(reopened.gpu_busy())
            with reopened.transaction(False) as db:
                self.assertEqual(db.execute("SELECT state FROM tasks WHERE id=?", (first,)).fetchone()[0], "unknown")
            for key in (first, second):
                with self.assertRaises(ValueError):
                    reopened.run(key)
            self.assertEqual(call.call_count, 1)

    def test_embedding_rechecks_before_send_and_holds_late_mismatch_across_reopen(self):
        name, pin = "fixture:latest", "sha256:"+PIN
        model = dict(name=name,digest=pin)
        sent = []
        def probe(path, data=None, **kwargs):
            if path == "/api/tags":
                return dict(models=[dict(model,size=10)])
            if path == "/api/show":
                return dict(capabilities=["embedding"])
            if path == "/api/ps":
                return dict(models=[dict(name="library/FIXTURE",digest="b"*64)] if conflict or sent else [])
            self.assertEqual(path,"/api/embed")
            sent.append(path)
            return dict(embeddings=[[1],[1],[1]])
        with patch.object(tools,"describe",return_value=model),patch.object(tools,"resident",return_value={}), \
                patch.object(tools.inventory,"probe_nvidia",return_value=dict(status="ok",devices=[dict(memory_free_mib=8)])), \
                patch.object(tools.ollama_adapter,"request_json",side_effect=probe):
            for conflict in (True, False):
                ident = self.app.submit(self.pid,uuid.uuid4().hex,"embedding",b"",name,4,"fixture","test",pin)
                with self.assertRaises(tools.ollama_adapter.UnconfirmedVersion):
                    self.app.run(ident)
                self.app=Studio(self.config)
                with self.app.transaction(False) as db:
                    row=db.execute("SELECT state,output,hash FROM tasks WHERE id=?",(ident,)).fetchone()
                    self.assertEqual(tuple(row),("failed" if conflict else "unknown", None, None))
                with self.assertRaises(ValueError):
                    self.app.run(ident)
                self.assertEqual(len(sent), int(not conflict))

    def test_qualified_change_after_generation_keeps_unconfirmed_result_across_reopen(self):
        self.assert_unconfirmed_text(dict(name="registry.ollama.ai/library/DEMO",size_vram=8,digest="b"*64))

    def test_conflicting_runner_fields_after_generation_keep_unconfirmed_result_across_reopen(self):
        self.assert_unconfirmed_text(dict(name="demo:latest",model="other",size_vram=8,digest=PIN))

    def test_changed_runner_after_generation_never_archives_under_original_tag(self):
        self.assert_unconfirmed_text(dict(name="demo:latest",size_vram=8,digest="c"*64))

    def assert_unconfirmed_text(self, reported):
        name = "demo:latest"
        model = dict(name=name, digest=PIN)
        calls = []
        def engine(path, data=None):
            calls.append(path)
            if path == "/api/ps":
                rows = [] if "/api/generate" not in calls else [reported]
                return {"models": rows}
            self.assertEqual(path, "/api/generate")
            return dict(done=True, model=name, response="mismatched body", done_reason="stop")
        with patch.object(tools,"describe",return_value=model), patch.object(tools,"api",side_effect=engine), \
                patch.object(tools,"catalog",return_value=[model]), \
                patch.object(tools.inventory,"probe_nvidia",return_value=dict(status="ok",devices=[dict(memory_free_mib=8)])):
            t = self.app.submit(self.pid,self.req,"text",b"synthetic",name,4,"fixture","test",PIN)
            with self.assertRaisesRegex(ValueError, "驻留状态未知" if "model" in reported else "同名驻留模型版本变化"):
                self.app.run(t)
            self.assertEqual(calls, ["/api/ps","/api/ps","/api/generate","/api/ps"])
            reopened = Studio(self.config)
            self.assertEqual(reopened.snapshot()["tasks"][0]["state"], "unknown")
            with self.assertRaises(ValueError):
                reopened.result(t,True)
            with self.assertRaises(ValueError):
                reopened.run(t)
            self.assertEqual(calls.count("/api/generate"), 1)
            with reopened.transaction(False) as db:
                self.assertEqual(tuple(db.execute("SELECT output,hash FROM tasks WHERE id=?", (t,)).fetchone()),
                                 (None,None))

    def test_text_can_finish_after_release_without_reloading_or_leaking_another_model(self):
        name = "demo:latest"
        model = dict(name=name, digest=PIN)
        spec = dict(kind="text",name=name,model=model,release_after_text=True)
        reply = dict(done=True, model=name, response="ok", done_reason="stop")
        for live in ({}, {name:{"digest":PIN}}, {"other":{"digest":"e"*64}}):
            with patch.object(tools,"describe",return_value=model),patch.object(tools,"api",return_value=reply) as api, \
                    patch.object(tools,"resident",return_value=live) as read:
                self.assertEqual(tools.execute(spec,b"synthetic"), b"ok")
                self.assertEqual(api.call_args.args[1]["keep_alive"], 0)
                api.assert_called_once()
                read.assert_called_once()

    def test_remote_responses_cannot_confirm_local_generation_or_residency(self):
        name = "demo:latest"
        model = dict(name=name, digest=PIN)
        for kind in ("load", "unload", "text"):
            spec = dict(kind=kind, name=name, model=model)
            for wrong in (dict(remote_host="remote"), dict(remote_model=False), dict(error="")):
                reply = dict(done=True, model=name, response="ok", done_reason="stop", **wrong)
                with self.subTest(kind=kind, wrong=wrong), patch.object(tools, "describe", return_value=model), \
                        patch.object(tools, "api", return_value=reply) as api, \
                        patch.object(tools, "resident", return_value={}):
                    with self.assertRaisesRegex(ValueError, "模型不符"):
                        tools.execute(spec, b"synthetic")
                    api.assert_called_once()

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
            with patch.object(tools,"resident",return_value={}):
                self.assertEqual(tools.execute(dict(kind="text",name=name,model=model),b"old"),b"answer")
            self.assertEqual(api.call_args.args[1]["options"],dict(num_predict=1024))
            self.assertNotIn("think",api.call_args.args[1])
            self.app.close_project(self.pid)
            with self.assertRaises(ValueError):
                self.app.draft(t,self.pid)
