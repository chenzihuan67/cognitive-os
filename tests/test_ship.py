"""Actual loopback launch and shared private-instance continuity, no model inference."""
from contextlib import closing, redirect_stderr, redirect_stdout
from http.client import HTTPConnection
import io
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


class ExistingSelectionTests(unittest.TestCase):
    """Only disposable ledgers, never a real installer or supervisor."""

    def setUp(self):
        from cognitive_os import existing_ship, ship_update
        self.entry = existing_ship
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "本机 # 100% &"
        self.store = ship_update.ReleaseStore(ship.instance_config(self.root))
        self.args = ["--instance", str(self.root)]
        self.active = "a" * 40
        self.write("UPDATE selection SET active=?", (self.active,))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.err = self.enterContext(redirect_stderr(io.StringIO()))
        self.prep = self.enterContext(patch.object(existing_ship, "prerequisites", return_value=0))
        self.ask = self.enterContext(patch.object(existing_ship, "confirm", return_value=True))
        self.start = self.enterContext(patch.object(existing_ship.subprocess, "run"))
        self.start.return_value.returncode = 27
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root.parent)))
        for method in ("__init__", "validate", "public_key", "status"):
            self.enterContext(patch.object(ship_update.ReleaseStore, method, side_effect=AssertionError))

    def write(self, sql, args=()):
        with closing(self.store.db()) as db, db:
            db.execute(sql, args)

    def register(self, commit=None):
        self.write("INSERT INTO releases VALUES(?,?,?,'qualified')",
                   (commit or self.active, "b"*40, "c"*64))

    def refused(self):
        self.assertEqual(self.entry.main(self.args + ["--check"]), 1)
        self.assertEqual(self.entry.main(self.args), 1)
        self.prep.assert_not_called()
        self.ask.assert_not_called()
        self.start.assert_not_called()

    def test_qualified_record_is_neither_signature_nor_runtime_evidence(self):
        self.register()
        self.write("UPDATE runtime SET commit_id=?,state='ready'", (self.active,))
        self.write("UPDATE selection SET previous=?", ("b"*40,))
        before = self.store.database.read_bytes()
        self.assertEqual(self.entry.main(self.args + ["--check"]), 0)
        self.assertEqual(self.store.database.read_bytes(), before)
        self.prep.assert_called_once_with("--check")
        self.ask.assert_not_called()
        self.start.assert_not_called()
        self.assertEqual(self.entry.main(self.args), 27)
        self.start.assert_called_once()
        for notice in (self.out.getvalue(), self.ask.call_args.args[1]):
            self.assertIn("未验签", notice)
            self.assertIn("未确认当前运行版本", notice)
            self.assertIn("上一版的合格登记未确认", notice)
            self.assertNotIn("选定的签名版本", notice)
            self.assertNotIn(self.active, notice)

    def test_missing_or_rejected_active_registration_is_not_an_ordinary_restart(self):
        self.register(self.active[:8] + "b"*32)
        self.refused()
        self.assertIn("未确认所选版本的合格登记", self.out.getvalue())
        self.assertIn("已停止检查", self.err.getvalue())
        self.register()
        self.write("UPDATE releases SET state='rejected'")
        self.refused()

    def test_failed_trial_can_still_reach_supervisor_for_recovery(self):
        self.write("UPDATE release_intent SET trial=?", (self.active,))
        before = self.store.database.read_bytes()
        self.assertEqual(self.entry.main(self.args), 27)
        self.assertIn("可能回退", self.ask.call_args.args[1])
        self.assertEqual(self.start.call_args.args[0][-1], "launch")
        self.assertEqual(self.store.database.read_bytes(), before)

    def test_invalid_selection_is_not_an_unselected_instance(self):
        for value in ("", "sensitive-text", "A"*40, 0, b"a"*40):
            with self.subTest(value=value):
                self.write("UPDATE selection SET active=?", (value,))
                self.refused()
        self.assertNotIn("sensitive-text", self.err.getvalue() + self.out.getvalue())
        self.assertIn("无法核实原版本记录", self.err.getvalue())
        self.write("DELETE FROM selection")
        self.refused()

    def test_empty_intent_row_is_not_a_legacy_format(self):
        self.register()
        self.write("DELETE FROM release_intent")
        self.refused()

    def test_multiple_selection_rows_cannot_mask_the_actual_state(self):
        self.register()
        self.write("ALTER TABLE selection RENAME TO original_selection")
        self.write("CREATE TABLE selection AS SELECT * FROM original_selection")
        self.write("INSERT INTO selection VALUES(2,NULL,NULL,0)")
        self.refused()
        from cognitive_os import ship_handoff
        with self.assertRaises(ValueError):
            ship_handoff.selection_metadata(self.root)

    def test_no_ledger_recreation_or_journal_recovery(self):
        self.register()
        journal = self.store.database.with_suffix(".sqlite3-journal")
        journal.write_bytes(b"synthetic")
        with patch.object(self.entry.sqlite3, "connect", side_effect=AssertionError):
            self.refused()
            self.assertEqual(journal.read_bytes(), b"synthetic")
            self.store.database.rename(self.root.parent / "saved.sqlite3")
            self.refused()
            self.assertFalse(self.store.database.exists())

    def test_legacy_request_checked_without_import_and_changed_id_invalidates_confirmation(self):
        self.register()
        self.write("ALTER TABLE release_intent RENAME TO old_fixture")
        self.write("INSERT INTO releases VALUES(?,?,?,'staged')", ("d"*40, "a"*40, "b"*64))
        before = self.store.database.read_bytes()
        self.assertEqual(self.entry.main(self.args + ["--check"]), 0)
        self.assertIn("待处理的更新", self.out.getvalue())
        self.assertEqual(before, self.store.database.read_bytes())

        def change(*_):
            self.write("UPDATE releases SET commit_id=? WHERE state='staged'", ("d"*39+"e",))
            return True
        self.ask.side_effect = change
        self.assertEqual(self.entry.main(self.args), 1)
        self.ask.assert_called_once()
        self.start.assert_not_called()

    def test_selection_changes_during_dependency_check_invalidate_result(self):
        self.register()
        def change(_):
            self.write("UPDATE selection SET automatic=1")
            return 0
        self.prep.side_effect = change
        self.assertEqual(self.entry.main(self.args + ["--check"]), 1)
        self.assertIn("记录已变化", self.err.getvalue())

    def test_recheck_before_preparation_and_launch(self):
        self.register()
        self.prep.return_value = 2
        def change(*_):
            self.write("UPDATE release_intent SET pending=?", ("e"*40,))
            return True
        self.ask.side_effect = change
        self.assertEqual(self.entry.main(self.args), 1)
        self.prep.assert_called_once_with("--check")
        self.prep.return_value = 0
        def withdraw(*_):
            self.write("UPDATE releases SET state='rejected'")
            return True
        self.ask.side_effect = withdraw
        self.assertEqual(self.entry.main(self.args), 1)
        self.assertIn("待处理的更新", self.ask.call_args.args[1])
        self.start.assert_not_called()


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
        store=ReleaseStore(ship.instance_config(self.instance))
        def select(value):
            with closing(store.db()) as db, db:
                db.execute("UPDATE selection SET active=?", (value,))
            return True
        select('a'*40)
        self.assertEqual(entry.inspect_instance(self.instance),'a'*40)
        with closing(store.db()) as db, db:
            for letter in "ab":
                db.execute("INSERT INTO releases VALUES(?,?,?,'qualified')",(letter*40,'c'*40,'d'*64))
        with patch.object(entry,'confirm',side_effect=lambda *a:select('b'*40)) as confirm, \
             patch.object(entry,'prerequisites',return_value=0), patch.object(entry.subprocess,'run') as run:
            self.assertEqual(entry.main(['--instance',str(self.instance)]),1)
            confirm.assert_called_once()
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
