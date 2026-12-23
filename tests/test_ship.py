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
        self.assertEqual(run("start-managed-ship.cmd","--help"),0)
        self.assertNotEqual(run("start-managed-ship.cmd","--invalid-option"),0)
        runtime=local/"CognitiveOS-Runtime"/"remote-v1"
        self.assertFalse(runtime.exists())
        runtime.mkdir(parents=True)
        self.assertEqual(run("start-managed-ship.cmd","--help"),1)
        self.assertFalse((local/"CognitiveOS-Ship-v1").exists())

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
