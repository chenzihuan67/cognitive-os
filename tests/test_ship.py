"""Actual loopback launch and shared private-instance continuity, no model inference."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
import unittest
from urllib.parse import urlsplit
from unittest.mock import patch

from cognitive_os import ship
from cognitive_os.vault_cli import opened


class ShipTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.instance=self.base/"Ship"

    @unittest.skipUnless(os.name=="nt", "Windows host entry only")
    def test_managed_entry_and_read_only_prerequisite_check(self):
        root=Path(__file__).resolve().parents[1]
        local=self.base/"host runtime"
        local.mkdir()
        env=dict(os.environ,LOCALAPPDATA=str(local),GITHUB_ACTIONS="true")
        def run(script, option):
            return subprocess.run(["cmd.exe","/d","/c",script,option],cwd=root,env=env,
                                  capture_output=True,timeout=30).returncode
        self.assertEqual(run("start-remote-prerequisites.cmd","--check"),1)
        self.assertEqual(run("start-existing-ship.cmd","--check"),1)
        self.assertEqual(run("start-existing-ship.cmd","--help"),0)
        self.assertEqual(run("start-managed-ship.cmd","--help"),0)
        self.assertNotEqual(run("start-managed-ship.cmd","--invalid-option"),0)
        runtime=local/"CognitiveOS-Runtime"/"remote-v1"
        self.assertFalse(runtime.exists())
        runtime.mkdir(parents=True)
        self.assertEqual(run("start-managed-ship.cmd","--help"),1)
        self.assertFalse((local/"CognitiveOS-Ship-v1").exists())
        directory=local/"CognitiveOS-Ship-v1"
        directory.mkdir()
        cfg=directory/"instance.toml"
        cfg.write_text('schema_version=1')
        self.assertEqual(run("start-existing-ship.cmd","--check"),1)
        self.assertEqual(list(directory.iterdir()),[cfg])

    @unittest.skipUnless(os.name=="nt" and os.getenv("GITHUB_WORKFLOW")=="Practical Ship release acceptance",
                         "Dedicated Windows release runner downloads the hash-locked wheels")
    def test_native_offline_preparation_stops_before_connector(self):
        import shutil
        import sys
        root=Path(__file__).resolve().parents[1]
        app=self.base/"ship offline"
        app.mkdir()
        shutil.copytree(root/"cognitive_os",app/"cognitive_os",ignore=shutil.ignore_patterns("__pycache__"))
        for file in ("start-remote-prerequisites.cmd","requirements-remote-win.lock","check_instance.py","init_instance.py"):
            shutil.copy2(root/file,app/file)
        wheels=app/"offline-wheels"
        wheels.mkdir()
        local=self.base/"host runtime"
        runtime=local/"CognitiveOS-Runtime"/"remote-v1"
        subprocess.run([sys.executable,"-m","venv",str(runtime)],check=True,timeout=90)
        env=os.environ.copy()
        env["LOCALAPPDATA"]=str(local)
        # Never search for a system connector or run WinGet in this fixture.
        env.update(PATH=str(Path(os.environ["SystemRoot"])/"System32"),PROGRAMFILES=str(local))
        env["PROGRAMFILES(X86)"]=str(local)
        def prepare():
            return subprocess.run(["cmd.exe","/d","/c","start-remote-prerequisites.cmd","--prepare"],
                                  cwd=app,env=env,capture_output=True,timeout=90)
        empty=prepare()
        self.assertEqual(empty.returncode,1,empty.stdout)
        self.assertIn(b"Offline preparation failed",empty.stdout)
        subprocess.run([sys.executable,"-m","pip","download","--require-hashes","--only-binary=:all:",
                        "-d",str(wheels),"-r","requirements-remote-win.lock"],check=True,cwd=app,timeout=120)
        ready=prepare()
        self.assertEqual(ready.returncode,2,(ready.stdout,ready.stderr))
        self.assertIn(b"connector was not verified",ready.stdout)
        self.assertFalse((local/"CognitiveOS-Ship-v1").exists())

    def test_existing_entry_does_not_initialize_or_install_during_inspection(self):
        from cognitive_os import existing_ship as entry
        with patch.object(entry,'prerequisites',return_value=2) as prep:
            args=['--instance',str(self.instance),'--check']
            self.assertEqual(entry.main(args),1)
            self.assertFalse(self.instance.exists())
            prep.assert_not_called()
            self.instance.mkdir()
            cfg=self.instance/'instance.toml'
            cfg.write_text('schema_version = 2')
            self.assertEqual(entry.main(args),1)
            prep.assert_not_called()
            cfg.write_text('schema_version = 1')
            self.assertEqual(entry.main(args),2)
            prep.assert_called_once_with('--check')
            self.assertEqual(list(self.instance.iterdir()),[cfg])
            self.assertFalse((self.base/'Ship.ship-versions').exists())

    def test_existing_entry_detects_selected_release_and_stops_on_change(self):
        from cognitive_os import existing_ship as entry
        from cognitive_os.ship_update import ReleaseStore
        from contextlib import closing
        store=ReleaseStore(ship.instance_config(self.instance))
        def select(value):
            with closing(store.db()) as db, db:
                db.execute("UPDATE selection SET active=?", (value,))
            return True
        select('a'*40)
        self.assertEqual(entry.inspect_instance(self.instance),'a'*40)
        with patch.object(entry,'confirm',side_effect=lambda *a:select('b'*40)), \
             patch.object(entry,'prerequisites',return_value=0), patch.object(entry.subprocess,'run') as run:
            self.assertEqual(entry.main(['--instance',str(self.instance)]),1)
            run.assert_not_called()

    def test_existing_entry_rechecks_dependencies_and_preserves_paths(self):
        from cognitive_os import existing_ship as entry
        directory=self.base/'旧版 & Space'
        ship.instance_config(directory)
        args=['--instance',str(directory),'--remote-port','51432','--software-root',str(self.base),
              '--disk',str(self.base)]
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)), patch.object(entry,'confirm',return_value=True), \
             patch.object(entry,'prerequisites',side_effect=[1,0,2,1,0,0]) as prep, \
             patch.object(entry.subprocess,'run') as run:
            self.assertEqual(entry.main(args),1)
            run.assert_not_called()
            run.return_value.returncode=27
            self.assertEqual(entry.main(args),27)
            self.assertEqual([a.args[0] for a in prep.call_args_list],['--check','--prepare','--check']*2)
            self.assertEqual(run.call_args.args[0][1:],['-m','cognitive_os.ship_update',*args,'launch'])
            self.assertNotIn('shell',run.call_args.kwargs)
        with patch.object(entry,'confirm',return_value=False),patch.object(entry,'prerequisites',return_value=0), \
             patch.object(entry.subprocess,'run') as run:
            self.assertEqual(entry.main(args),0)
            run.assert_not_called()

    def test_clean_instance_preserves_old_and_reopens(self):
        previous=self.base/"old"
        previous.mkdir()
        (previous/"asset").write_bytes(b"old-data")
        config=ship.instance_config(self.instance)
        self.assertEqual(config.read_text(),"schema_version = 1\n")
        config.write_text("schema_version = 1\n# owner setting\n")
        self.assertEqual(ship.instance_config(self.instance).read_text(),"schema_version = 1\n# owner setting\n")
        self.assertEqual((previous/"asset").read_bytes(),b"old-data")
        with self.assertRaises(ValueError):
            ship.instance_config(previous)

    def test_real_workspace_routes_and_no_implicit_model_start(self):
        source=self.base/"source.txt"
        source.write_text("original evidence",encoding="utf-8")
        with patch("cognitive_os.services.ServiceManager.start") as start:
            with ship.workspaces(self.instance) as (studio, url, control, config):
                t=Thread(target=studio.serve_forever)
                t.start()
                try:
                    addr=urlsplit(url)
                    conn=HTTPConnection(addr.hostname,addr.port,timeout=10)
                    try:
                        conn.request("GET","/")
                        resp=conn.getresponse()
                        self.assertEqual(resp.status,200)
                        self.assertIn("vaultLink",resp.read().decode())
                        conn.request("POST","/api",json.dumps({"action":"snapshot","args":{}}),
                            {"Origin":f"http://{addr.netloc}","X-Session":addr.fragment,
                             "Content-Type":"application/json"})
                        resp=conn.getresponse()
                        self.assertEqual(resp.status,200)
                        snap=json.loads(resp.read())
                        self.assertEqual(snap["companion_port"],control.server_port)
                        self.assertIn("projects",snap)
                    finally:
                        conn.close()
                    with opened(config) as vault:
                        vault.ingest("receipt","private",source)
                        vault.verify("receipt")
                    conn=HTTPConnection("127.0.0.1",control.server_port,timeout=10)
                    try:
                        conn.request("GET","/vault")
                        resp=conn.getresponse()
                        self.assertEqual(resp.status,200)
                        self.assertIn("receipt",resp.read().decode())
                    finally:
                        conn.close()
                    self.assertEqual(source.read_text(),"original evidence")
                    with self.assertRaisesRegex(ValueError,"已有工作台"):
                        with ship.workspaces(self.instance):
                            pass
                finally:
                    studio.shutdown()
                    t.join()
            self.assertFalse(start.called)
        with ship.workspaces(self.instance) as (_,_,_,config):
            with opened(config) as vault:
                self.assertTrue(vault.verify("receipt"))

    def test_offline_diagnostics_fails_fast_without_redundant_resident_probe(self):
        import socket, time
        from cognitive_os import ollama_adapter, studio_comfy, studio_tools
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()
        with patch.object(ollama_adapter, "PORT", closed_port), \
             patch.object(studio_comfy, "BASE", self.base / "missing-comfy"), \
             patch.object(studio_tools.inventory, "probe_nvidia", return_value={"status": "not_found", "devices": []}), \
             patch.object(studio_tools, "resident", side_effect=AssertionError("resident should be skipped when offline")):
            started = time.perf_counter()
            data = studio_tools.diagnostics()
            elapsed = time.perf_counter() - started
        self.assertIsNone(data["models"])
        self.assertIsNone(data["loaded"])
        self.assertLess(elapsed, 1.5)

    def test_loopback_http_timeout_preserved_after_fast_connect(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import time
        from cognitive_os import ollama_adapter, studio_tools
        class SlowHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                time.sleep(0.45)
                body = b'{"models": []}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        http = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
        t = Thread(target=http.serve_forever, daemon=True)
        t.start()
        try:
            with patch.object(ollama_adapter, "PORT", http.server_port):
                self.assertEqual(ollama_adapter.request_json("/api/tags", timeout=2), {"models": []})
                self.assertEqual(studio_tools.api("/api/ps"), {"models": []})
        finally:
            http.shutdown()
            t.join()
            http.server_close()
