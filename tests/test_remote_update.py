"""Signed release input, real disposable Ship launch and rollback evidence."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event,Thread
import time
import unittest
from zipfile import ZipFile,ZIP_DEFLATED

from cognitive_os.ship import instance_config
from cognitive_os.ship_update import ReleaseStore,canonical,REPOSITORY,managed_launch

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:Ed25519PrivateKey=None


@unittest.skipIf(Ed25519PrivateKey is None,'optional requirements-remote.txt not installed')
class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.config=instance_config(self.root/'instance')
        self.store=ReleaseStore(self.config);self.key=Ed25519PrivateKey.generate()
        self.store.trust(self.key.public_key().public_bytes_raw(),True)

    def signed(self,archive,commit):
        manifest=dict(repository=REPOSITORY,commit=commit,tree='8'*40,sha256=hashlib.sha256(archive).hexdigest(),
                      size=len(archive),state_contract='ship-v1')
        return manifest,self.key.sign(canonical(manifest)),archive

    def real_source(self):
        root=Path(__file__).resolve().parents[1];out=io.BytesIO()
        with ZipFile(out,'w',ZIP_DEFLATED) as z:
            for file in sorted([*root.glob('*.py'),*(root/'cognitive_os').rglob('*')]):
                if file.is_file() and file.suffix in ('.py','.html','.js','.css','.json'):
                    z.write(file,file.relative_to(root).as_posix())
        return out.getvalue()

    def fixture(self, commit, *, fail=False, entries=()):
        # Only these throwaway child stubs use the in-memory test key.
        code = """import sys
from pathlib import Path
if '--health-probe' in sys.argv:
    print('SHIP_HEALTH_OK')
    sys.exit(0)
folder = Path(sys.argv[sys.argv.index('--instance')+1])
with (folder/'trial-test.txt').open('a',encoding='utf8') as log:
    print(%r,file=log)
if %r:
    sys.exit(12)
print('SHIP_MANAGED_READY', flush=True)
sys.exit(0 if sys.stdin.readline().strip()=='STOP' else 1)
""" % (commit, fail)
        out=io.BytesIO()
        with ZipFile(out,'w') as z:
            z.writestr('cognitive_os/__init__.py','')
            z.writestr('cognitive_os/ship.py',code)
            for name in entries:
                z.writestr(name, entries[name] if isinstance(entries, dict) else '# synthetic distribution marker\n')
        self.store.stage(*self.signed(out.getvalue(),commit))

    def boot_and_stop(self):
        stop=Event()
        stop.set()
        self.assertEqual(managed_launch(self.store,self.config.parent,self.root,
                                        no_browser=True,stop_event=stop),0)
        self.store=ReleaseStore(self.config)
        return self.store.status()

    def test_live_core_only_candidate_cannot_drain_signed_studio(self):
        from cognitive_os.ship_update import _live_decision
        a,b,c=(ch*40 for ch in 'abc')
        self.fixture(a,entries=('studio_kit/start.py','mini_center/owner.py'))
        self.store.activate(a)
        self.boot_and_stop()
        self.fixture(b,entries=('mini_center/owner.py',))
        # Both synthetic probes return success. Even an empty directory
        # in the extracted tree does not contribute a signed entry.
        (self.store.slot(b)/'code/studio_kit').mkdir()
        self.assertIsNone(_live_decision(self.store,a,None,None,None)[0])
        s=ReleaseStore(self.config).status()
        self.assertEqual((s['active'],s['previous'],s['pending'],s['trial']),(a,None,None,None))
        self.assertEqual(s['releases'][0]['state'],'rejected')
        self.assertFalse(self.store.select_qualified(b,a))
        self.fixture(c,entries=('studio_kit/start.py','mini_center/owner.py'))
        self.assertEqual(_live_decision(self.store,a,None,None,None)[0],c)
        self.assertTrue(self.store.select_qualified(c,a))
        self.assertEqual(self.boot_and_stop()['previous'],a)

    def test_older_probe_does_not_allow_loss_of_existing_lesson_routes(self):
        from cognitive_os.ship_update import _live_decision

        old, current = "1"*40, "2"*40
        common = ("studio_kit/start.py", "project_lab/teaching.py", "media_lab/library.py",
                  "mini_center/__init__.py", "mini_center/owner.py")
        study = ("project_lab/study_console.py", "project_lab/sample_console.py",
                 "project_lab/recovery.py", "mini_center/resume.py", "project_lab/study_rebuild.py")
        self.fixture(old, entries=common)
        self.store.activate(old)
        self.boot_and_stop()
        self.fixture(current, entries=common+study)
        self.store.activate(current, automatic=True)
        self.assertEqual(self.boot_and_stop()["previous"], old)
        for index, lost in enumerate(study):
            with self.subTest(missing=lost):
                version = str(index + 3)*40
                self.fixture(version, entries=common+tuple(name for name in study if name != lost))
                # The stand-in for the old probe announces success for every candidate.
                if index % 2:
                    self.assertTrue(self.store.qualify(version))
                    self.assertFalse(self.store.select_qualified(version, current))
                else:
                    self.assertIsNone(_live_decision(self.store, current, None, None, None)[0])
                s = self.store.status()
                self.assertEqual((s["active"], s["previous"], s["pending"], s["trial"]),
                                 (current, old, None, None))
                self.assertEqual({r["commit"]: r["state"] for r in s["releases"]}[version], "rejected")
        self.assertEqual(self.store.rollback()["active"], old)
        self.assertEqual(self.boot_and_stop()["active"], old)
        self.assertEqual((self.config.parent/"trial-test.txt").read_text().splitlines(), [old,current,old])

    def test_candidate_probe_must_include_web_controls_and_installer(self):
        archive = self.real_source()
        for index, (lost, change) in enumerate((
                ("file_semantic.py", None),
                ("independent_ocr_worker.py", None),
                ("ocr_worker.py", None),
                ("worker_limits.py", b" \t\r\n"),
                ("file_stream.py", (b"def search(", b"def retired(")),
                ("butler/__main__.py", None),
                ("butler/transport.py", None),
                ("butler/lesson_evidence.py", b" \r\n"),
                ("butler/report_evidence.py", (b"def inspect(", b"def retired(")),
                ("studio.py", (b'note="", *, guard=None):', b'note="", *, retired=None):')),
                ("hub_review.py", None),
                ("hub_review.py", (b"def draft_review(", b"def obsolete_review(")),
                ("chat_page.py", (b'value="chat_run"', b'value="removed"')),
                ("model_lab.py", (b'value="model_run"', b'value="removed"')),
                ("ollama_adapter.py", (b'encoded = json.dumps(body, sort_keys=True,',
                                       b'encoded = json.dumps(body, sort_keys=False,')),
                ("model_lab.py", (b'report.get("report_sha256") != report_digest(report)', b'False')),
                ("queue.py", (b"def receipt_page(", b"def removed_receipt_page(")),
                ("model_lab.py", (b"issue=None, selected=None, queue=None", b"issue=None, selected=None")),
                ("chat_page.py", (b"answer = _read_answer(folder, identifier, data)",
                                  b"answer = dict(response='missing original')")),
                ("demand_runtime.py", (b"allowed = legacy_models(rows)", b"allowed = rows")),
                ("chat_page.py", (b"    from model_router import choose_text_model",
                                  b"    from missing_router import choose_text_model")),
                ("studio_install.py", None), ("remote_recovery.js", None),
                ("remote_tunnel.py", None),
                ("remote_tunnel.py", (b"def verify_trial_transport(remote, timeout=30):",
                                      b"def verify_trial_transport(remote, extra, timeout=30):")),
                ("ship_handoff.py", (b"def check_tools(directory, ask=input, *, delivery=False):",
                                     b"def check_tools(directory, ask=input):")),
                ("signed_feed.py", (b"    def poll(self, store):", b"    def poll(self, store, missing):")),
                ("studio_launch.py", None), ("studio_image_setup.py", None),
                ("studio_launch.py", (b"def prepare(checkout):", b"def prepare(checkout, missing):")),
                ("studio_image_setup.py", (b"def main():", b"def retired():")),
                ("studio_import.py", (b"def install(spec, authorized, managed=None):",
                                      b"def install(spec, authorized):")),
                ("model_assets.py", (b"def gguf(", b"def removed_gguf(")),
                ("model_assets.py", (b"expected_sha,*,prepare=None", b"expected_sha,*,obsolete=None")),
                ("remote_assets.py", (b"def prepare_intake(", b"def old_intake(")),
                ("instance_archive.py", (b"def compare_studio(", b"def obsolete_compare(")),
                ("instance_archive.py", (b"!= [size, sha]", b"== []")),
                ("instance_archive.py", (b"for ident, pin, role in _queued_models(studio):",
                                         b"for ident, pin, role in ():")),
                ("remote_assets.py", (b"and row['license'].strip():", b"and True:")),
                ("studio.html", (b'id="remoteAssetLicense"', b'id="removed"')),
                ("studio.html", (b'id="assetHistory"', b'id="removed"')),
                ("studio.html", (b'id="localRecovery"', b'id="removed"')),
                ("studio_install.py", (b"def fresh_install(", b"def not_an_installer(")),
                ("remote_tools.js", b"  "),
                ("remote_recovery.js", (b",observeGrants,", b",")),
                ("remote_tools.html", (b'id="reloadModels"', b'id="previousModelRefresh"')),
                ("studio.html", (b'<script ', b'<!-- <script placeholder> --><script ')),
                ("studio.html", (b'id="personalModels"', b'id="removed"')),
                ("remote_tools.html", (b'/remote-tools.js', b'/removed.js')),
                ("remote_vault.html", (b'id="upload"', b'id="removed"')))):
            with self.subTest(missing=lost):
                commit = f"{index+1:040x}"
                out = io.BytesIO()
                with ZipFile(io.BytesIO(archive)) as original, ZipFile(out, "w", ZIP_DEFLATED) as dest:
                    for name in original.namelist():
                        data = original.read(name)
                        if name == "cognitive_os/" + lost:
                            if not change:
                                continue
                            if isinstance(change, bytes):
                                data = change
                            else:
                                self.assertIn(change[0], data)
                                data = data.replace(*change)
                        dest.writestr(name, data)
                self.store.stage(*self.signed(out.getvalue(), commit))
                self.assertFalse(self.store.qualify(commit))
                self.assertIsNone(self.store.status()["active"])

    def test_signed_entries_match_windows_spelling_without_relaxing_posix(self):
        from cognitive_os.ship_update import STUDIO_ENTRIES, _entry_name
        self.assertEqual(len(STUDIO_ENTRIES), len({name.casefold() for name in STUDIO_ENTRIES}))
        for name in STUDIO_ENTRIES:
            self.assertEqual(_entry_name(name, windows=False), name)
            self.assertEqual(_entry_name(name.swapcase(), windows=True), name)
            self.assertIsNone(_entry_name(name.swapcase(), windows=False))
            self.assertIsNone(_entry_name('extra/' + name, windows=True))

    def test_legacy_paths_survive_even_when_old_probe_approves_loss(self):
        from cognitive_os.ship_update import _live_decision
        old, current = "a"*40, "b"*40
        entries = ("check_instance.py", "start-local.cmd", "launch-local.py", "start-studio.cmd",
                   "start-all.cmd", "start-existing-ship.cmd", "start-managed-ship.cmd",
                   "start-remote-prerequisites.cmd", "requirements-remote.txt",
                   "host-check/Check-PC.cmd", "studio_kit/Start.cmd",
                   "studio_kit/ship_status.py",
                   "mini_center/workspace.py", "mini_center/host.py",
                   "cognitive_os/ship_handoff.py", "cognitive_os/ship_update.py",
                   "cognitive_os/host_check.py", "cognitive_os/existing_ship.py",
                   "cognitive_os/private_state.py", "cognitive_os/vault_candidate.py",
                   "cognitive_os/signed_feed.py", "cognitive_os/remote_tunnel.py",
                   "start-ollama.cmd", "start-image.cmd", "start-image-local.cmd",
                   "cognitive_os/services.py", "cognitive_os/studio_launch.py",
                   "cognitive_os/studio_image_setup.py", "cognitive_os/studio_import.py",
                   "cognitive_os/studio_comfy.py", "cognitive_os/studio_xl.py",
                   "cognitive_os/dashboard.py", "cognitive_os/dashboard_actions.py",
                   "cognitive_os/hub_review.py", "cognitive_os/model_router.py",
                   "cognitive_os/chat_page.py", "cognitive_os/model_lab.py",
                   "cognitive_os/demand_runtime.py", "cognitive_os/cli.py",
                   "cognitive_os/model_assets.py", "cognitive_os/vault_page.py",
                   "cognitive_os/remote_assets.py", "cognitive_os/instance_archive.py",
                   "cognitive_os/butler/__init__.py", "cognitive_os/butler/__main__.py",
                   "cognitive_os/butler/owner.py", "cognitive_os/butler/contract.py",
                   "cognitive_os/butler/transport.py", "cognitive_os/butler/migration.py",
                   "cognitive_os/butler/archive_evidence.py", "cognitive_os/butler/report_evidence.py",
                   "cognitive_os/butler/lesson_evidence.py", "cognitive_os/knowledge_hybrid.py",
                   "cognitive_os/file_cli.py", "cognitive_os/file_retrieval.py", "cognitive_os/file_stream.py",
                   "cognitive_os/file_workflow.py", "cognitive_os/file_semantic.py", "cognitive_os/vault_history.py",
                   "cognitive_os/independent_ocr_worker.py", "cognitive_os/ocr_worker.py",
                   "cognitive_os/worker_transport.py", "cognitive_os/worker_limits.py",
                   "cognitive_os/linux_worker_policy.py",
                   "cognitive_os/file_ocr.py", "cognitive_os/research_agent.py")
        self.fixture(old)
        self.store.activate(old)
        self.boot_and_stop()
        self.fixture(current, entries=entries)
        self.store.activate(current)
        self.assertEqual(self.boot_and_stop()["previous"], old)
        for index, lost in enumerate(entries):
            with self.subTest(missing=lost):
                version = f"{index+1:040x}"
                incoming = {n: "# synthetic\n" for n in entries if n != lost}
                if index % 3 == 2:
                    incoming[lost] = " " * 65536 + "\r\n"
                self.fixture(version, entries=incoming)
                self.assertTrue(self.store.qualify(version))
                self.store = ReleaseStore(self.config)
                if index % 2:
                    self.assertFalse(self.store.select_qualified(version, current))
                else:
                    self.assertIsNone(_live_decision(self.store, current, None, None, None)[0])
                s = self.store.status()
                self.assertEqual((s["active"], s["previous"], s["pending"], s["trial"]),
                                 (current, old, None, None))
                self.assertEqual({r["commit"]: r["state"] for r in s["releases"]}[version], "rejected")
        # Deliberate rollback must not force today's layout onto a qualified predecessor.
        self.assertEqual(self.store.rollback()["active"], old)
        self.assertEqual(self.boot_and_stop()["active"], old)
        self.assertEqual((self.config.parent/"trial-test.txt").read_text().splitlines(), [old,current,old])

    def test_old_probe_cannot_drop_existing_web_or_model_paths(self):
        from cognitive_os.ship_update import _live_decision
        from contextlib import closing
        old = "a"*40
        entries = tuple("cognitive_os/" + n for n in (
            "studio_image_setup.py", "hub_review.py", "studio.html", "remote_tools.js", "remote_recovery.js", "studio_install.py",
            "studio_profiles.py", "remote_vault.js"))
        self.fixture(old, entries=entries)
        self.store.activate(old)
        self.boot_and_stop()
        for index, lost in enumerate(entries):
            with self.subTest(missing=lost):
                version = str(index+1)*40
                self.fixture(version, entries=tuple(n for n in entries if n != lost))
                self.assertTrue(self.store.qualify(version))
                if not index:
                    # An interrupted selection from a supervisor with an older policy.
                    with closing(self.store.db()) as db, db:
                        db.execute("UPDATE selection SET previous=active,active=?", (version,))
                        db.execute("UPDATE release_intent SET pending=NULL,trial=?", (version,))
                    self.boot_and_stop()
                elif index % 2:
                    self.assertIsNone(_live_decision(self.store, old, None, None, None)[0])
                else:
                    self.assertFalse(self.store.select_qualified(version, old))
                s = self.store.status()
                self.assertEqual((s["active"], s["pending"], s["trial"]), (old, None, None))
        self.assertEqual((self.config.parent/"trial-test.txt").read_text().splitlines(), [old,old])

    def test_old_probe_cannot_resume_trial_with_missing_reader(self):
        from contextlib import closing

        old, trial = "1"*40, "2"*40
        entries = ("cognitive_os/knowledge_vector.py", "cognitive_os/file_semantic.py")
        self.fixture(old, entries=entries)
        self.store.activate(old)
        self.boot_and_stop()
        self.fixture(trial, entries=entries[:1])
        self.assertTrue(self.store.qualify(trial))
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET previous=active,active=?", (trial,))
            db.execute("UPDATE release_intent SET pending=NULL,trial=?", (trial,))
        state = self.boot_and_stop()
        self.assertEqual((state["active"], state["previous"], state["trial"]), (old,None,None))
        self.assertEqual((self.config.parent/"trial-test.txt").read_text().splitlines(), [old, old])

    def test_interrupted_butler_downgrade_never_boots_incomplete_trial(self):
        from contextlib import closing
        from cognitive_os.ship_update import STUDIO_ENTRIES

        old, trial = "1"*40, "2"*40
        entries = {p for p in STUDIO_ENTRIES if p.startswith("cognitive_os/butler/")}
        self.fixture(old, entries=entries)
        self.store.activate(old)
        self.boot_and_stop()
        self.fixture(trial, entries=entries - {"cognitive_os/butler/transport.py"})
        self.assertTrue(self.store.qualify(trial))
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET previous=active,active=?", (trial,))
            db.execute("UPDATE release_intent SET pending=NULL,trial=?", (trial,))
        state = self.boot_and_stop()
        self.assertEqual((state["active"], state["previous"], state["trial"]), (old,None,None))
        self.assertEqual((self.config.parent/"trial-test.txt").read_text().splitlines(), [old,old])

    def test_interrupted_lesson_downgrade_never_boots_incomplete_trial(self):
        from contextlib import closing
        old, trial = "1"*40, "2"*40
        self.fixture(old, entries=("project_lab/teaching.py", "project_lab/study_console.py"))
        self.store.activate(old)
        self.boot_and_stop()
        self.fixture(trial, entries=("project_lab/teaching.py",))
        self.assertTrue(self.store.qualify(trial))
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET previous=active,active=?", (trial,))
            db.execute("UPDATE release_intent SET pending=NULL,trial=?", (trial,))
        state = self.boot_and_stop()
        self.assertEqual((state["active"], state["previous"], state["trial"]), (old,None,None))
        self.assertEqual((self.config.parent/"trial-test.txt").read_text().splitlines(), [old,old])

    def test_retention_rechecked_on_reopen_and_explicit_activation(self):
        a,b,c,d=(ch*40 for ch in 'abcd')
        self.fixture(a)
        self.store.activate(a)
        self.boot_and_stop()
        self.fixture(b,entries=('mini_center/owner.py',))
        self.store.activate(b,automatic=True)
        self.boot_and_stop()
        self.fixture(c)
        self.assertTrue(self.store.qualify(c))
        self.store=ReleaseStore(self.config)
        self.assertFalse(self.store.select_qualified(c,b))
        self.fixture(d)
        with self.assertRaises(ValueError):self.store.activate(d)
        s=self.store.status()
        self.assertEqual((s['active'],s['previous'],s['pending'],s['trial']),(b,a,None,None))
        self.assertEqual([r['state'] for r in s['releases'][:2]],['rejected','rejected'])
        self.store.rollback()
        self.assertEqual(self.boot_and_stop()['active'],a)

    def test_restart_needs_exact_qualified_slot_without_implicit_rollback(self):
        from contextlib import closing
        a,b,c=(ch*40 for ch in 'abc')
        for commit in (a,b):
            self.fixture(commit)
            self.store.activate(commit)
            self.boot_and_stop()
        self.store.trust(self.store.public_key(),False)
        self.fixture(c)
        with closing(self.store.db()) as db:
            tree,sha=db.execute("SELECT tree,sha FROM releases WHERE commit_id=?",(b,)).fetchone()
        for record in [('0'*40,sha,'qualified'),(tree,'0'*64,'qualified'),
                       (tree,sha,'rejected'),(tree,sha,'staged')]:
            with self.subTest(state=record[2]),closing(self.store.db()) as db:
                with db:
                    db.execute("UPDATE releases SET tree=?,sha=?,state=? WHERE commit_id=?",(*record,b))
                self.store=ReleaseStore(self.config)
                before=self.store.status()
                with self.assertRaises(ValueError):self.boot_and_stop()
                self.assertEqual(self.store.status(),before)
        self.assertEqual((self.config.parent/'trial-test.txt').read_text().splitlines(),[a,b])
        self.assertEqual((before['active'],before['previous'],before['pending']),(b,a,c))
        # A verified earlier slot is still available for deliberate recovery.
        self.assertEqual(self.store.rollback()['active'],a)
        self.assertEqual(self.boot_and_stop()['active'],a)

    def test_restart_rechecks_ledger_and_choice_after_archive_io(self):
        from contextlib import closing
        from unittest.mock import patch
        a,b=(ch*40 for ch in 'ab')
        self.fixture(a)
        self.store.activate(a)
        before=self.boot_and_stop()
        validate=self.store.validate
        with closing(self.store.db()) as db:
            sha=db.execute("SELECT sha FROM releases WHERE commit_id=?",(a,)).fetchone()[0]
        for statement,params in [("UPDATE releases SET sha='changed'",()),
                                 ("UPDATE releases SET commit_id=?",(b,)),
                                 ("UPDATE selection SET active=NULL",()),
                                 ("UPDATE selection SET previous=?",(b,)),
                                 ("UPDATE release_intent SET trial=?",(a,))]:
            def change(*args,**kwargs):
                code=validate(*args,**kwargs)
                with closing(self.store.db()) as db,db:
                    db.execute(statement,params)
                return code
            with self.subTest(statement=statement),patch.object(self.store,'validate',side_effect=change):
                with self.assertRaises(ValueError):self.boot_and_stop()
            with closing(self.store.db()) as db,db:
                self.assertEqual(db.execute('SELECT commit_id,state FROM runtime').fetchone(),(a,'stopped'))
                db.execute("UPDATE selection SET active=?,previous=NULL",(a,))
                db.execute("UPDATE release_intent SET trial=NULL")
                db.execute("UPDATE releases SET commit_id=?,sha=?",(a,sha))
            self.assertEqual(self.store.status(),before)
        self.assertEqual((self.config.parent/'trial-test.txt').read_text().splitlines(),[a])

    def test_legacy_restart_uses_full_history_and_keeps_new_pending(self):
        from contextlib import closing
        from unittest.mock import patch
        a,b,c=(ch*40 for ch in 'abc')
        for commit in (a,b):
            self.fixture(commit)
            self.store.activate(commit)
            self.boot_and_stop()
        with closing(self.store.db()) as db,db:
            db.execute("UPDATE releases SET state='rejected' WHERE commit_id=?",(a,))
            db.executemany("INSERT INTO releases VALUES(?,?,?,'superseded')",
                           [(f'{n:040x}','0'*40,'0'*64) for n in range(21)])
        self.assertNotIn(b,[r['commit'] for r in self.store.status()['releases']])
        validate=self.store.validate
        def stage(*args,**kwargs):
            code=validate(*args,**kwargs)
            self.fixture(c)
            return code
        with patch.object(self.store,'validate',side_effect=stage):
            state=self.boot_and_stop()
        self.assertEqual((state['active'],state['previous'],state['pending']),(b,a,c))
        self.assertEqual((self.config.parent/'trial-test.txt').read_text().splitlines(),[a,b,b])
        with self.assertRaises(ValueError):self.store.rollback()

    def test_old_selector_interrupted_before_incompatible_trial_boot(self):
        from contextlib import closing
        a,b,c=(ch*40 for ch in 'abc')
        self.fixture(a,entries=('project_lab/teaching.py','media_lab/library.py'))
        self.store.activate(a)
        self.boot_and_stop()
        self.fixture(b,entries=('project_lab/teaching.py',))
        self.assertTrue(self.store.qualify(b))
        # A previously installed supervisor had persisted its trial, but
        # was interrupted before a managed child could announce readiness.
        with closing(self.store.db()) as db,db:
            db.execute('UPDATE selection SET previous=active,active=?',(b,))
            db.execute('UPDATE release_intent SET pending=NULL,trial=?',(b,))
        self.fixture(c,entries=('project_lab/teaching.py','media_lab/library.py'))
        self.store=ReleaseStore(self.config)
        s=self.boot_and_stop()
        self.assertEqual((s['active'],s['previous'],s['pending'],s['trial']),(a,None,c,None))
        self.assertEqual(s['releases'][1]['state'],'rejected')
        self.assertEqual((self.config.parent/'trial-test.txt').read_text().splitlines(),[a,a])

    def test_interrupted_trial_with_empty_manager_entry_never_starts(self):
        from contextlib import closing
        a,b,c=(ch*40 for ch in 'abc')
        entries=('mini_center/workspace.py', 'cognitive_os/remote_tunnel.py', 'studio_kit/Start.cmd')
        self.fixture(a,entries=entries)
        self.store.activate(a)
        self.boot_and_stop()
        self.fixture(b,entries={name: " " * 65536 + "\r\n" if name.endswith("remote_tunnel.py")
                                else "# synthetic" for name in entries})
        self.assertTrue(self.store.qualify(b))
        with closing(self.store.db()) as db,db:
            db.execute('UPDATE selection SET previous=active,active=?',(b,))
            db.execute('UPDATE release_intent SET pending=NULL,trial=?',(b,))
        self.fixture(c,entries=entries)
        self.store=ReleaseStore(self.config)
        s=self.boot_and_stop()
        self.assertEqual((s['active'],s['previous'],s['pending'],s['trial']),(a,None,c,None))
        self.assertEqual({r['commit']:r['state'] for r in s['releases']}[b],'rejected')
        self.assertEqual((self.config.parent/'trial-test.txt').read_text().splitlines(),[a,a])

    def test_real_process_failure_restores_ready_version_before_waiting_successor(self):
        a,b,c=(char*40 for char in 'abc')
        self.fixture(a)
        self.store.activate(a)
        self.assertIsNone(self.boot_and_stop()['trial'])
        self.fixture(b,fail=True)
        self.store.activate(b)
        self.fixture(c)
        with self.assertRaises(ValueError):
            self.store.activate(c)
        after=self.boot_and_stop()
        self.assertEqual((after['active'],after['previous'],after['pending'],after['trial']),
                         (a,None,c,None))
        self.assertEqual({r['commit']:r['state'] for r in after['releases']},
                         {a:'qualified',b:'rejected',c:'staged'})
        self.store.activate(c)
        after=self.boot_and_stop()
        self.assertEqual((after['active'],after['previous'],after['trial']),(c,a,None))
        self.assertEqual((self.config.parent/'trial-test.txt').read_text().splitlines(),[a,b,a,c])

    def test_signed_fallback_file_and_record_checked_before_activation(self):
        from contextlib import closing
        a,b='a'*40,'b'*40
        self.fixture(a)
        self.store.activate(a)
        self.boot_and_stop()
        self.fixture(b)
        code=self.store.slot(a)/'code/cognitive_os/ship.py'
        original=code.read_bytes()
        code.write_bytes(original+b'# change')
        with self.assertRaises(ValueError):
            self.store.activate(b)
        self.assertEqual(self.store.status()['pending'],b)
        self.assertEqual(self.store.status()['active'],a)
        code.write_bytes(original)
        with closing(self.store.db()) as db,db:
            db.execute("UPDATE releases SET tree=? WHERE commit_id=?",('7'*40,a))
        with self.assertRaises(ValueError):
            self.store.activate(b)
        self.assertEqual(self.store.status()['releases'][0]['state'],'deferred')
        with closing(self.store.db()) as db,db:
            db.execute("UPDATE releases SET tree=? WHERE commit_id=?",('8'*40,a))
        self.store.activate(b)
        self.assertEqual(self.boot_and_stop()['previous'],a)

    def test_actual_staged_probe_and_atomic_code_rollback(self):
        archive=self.real_source()
        _,sig,_=self.signed(archive,'1'*40)
        with self.assertRaises(ValueError):
            self.store.stage(self.signed(archive,'2'*40)[0],sig,archive)
        self.store.stage(*self.signed(archive,'1'*40))
        self.assertIsNone(self.store.status()['active'])
        self.store.activate('1'*40,automatic=True)
        self.assertEqual(self.store.status()['active'],'1'*40)
        self.store.stage(*self.signed(archive,'2'*40))
        with self.assertRaises(ValueError):
            self.store.activate('2'*40)
        self.assertEqual(self.store.status()['trial'],'1'*40)
        self.assertEqual(self.store.status()['pending'],'2'*40)
        self.store.runtime('1'*40,'ready')
        self.store.activate('2'*40)
        self.assertEqual(self.store.status()['previous'],'1'*40)
        self.store.rollback()
        self.assertEqual(self.store.status()['active'],'1'*40)
        # Neither trial boot initialized any owner project or altered config.
        self.assertEqual(self.config.read_text(),'schema_version = 1\n')
        self.assertFalse((self.config.parent/'.cognitive-os'/'studio.sqlite3').exists())
        code=self.store.validate('1'*40)
        (code/'cognitive_os'/'ship.py').write_text('tampered',encoding='utf-8')
        with self.assertRaises(ValueError):self.store.validate('1'*40)

    def test_archive_traversal_and_failed_candidate(self):
        out=io.BytesIO()
        with ZipFile(out,'w') as z:
            z.writestr('cognitive_os/ship.py','raise SystemExit(1)')
            z.writestr('../escape.txt','no')
        with self.assertRaises(ValueError):self.store.stage(*self.signed(out.getvalue(),'3'*40))
        self.assertFalse((self.store.root/'escape.txt').exists())
        out=io.BytesIO()
        with ZipFile(out,'w') as z:z.writestr('cognitive_os/ship.py','raise SystemExit(1)')
        self.store.stage(*self.signed(out.getvalue(),'4'*40))
        with self.assertRaises(ValueError):self.store.activate('4'*40)
        self.assertIsNone(self.store.status()['active'])
        self.assertEqual(self.store.status()['releases'][0]['state'],'rejected')

    def test_actual_managed_child_graceful_restart_signal(self):
        proc=subprocess.Popen([sys.executable,'-m','cognitive_os.ship','--managed-child','--no-browser','--instance',str(self.config.parent)],stdin=subprocess.PIPE,
             stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')
        self.addCleanup(lambda:proc.kill() if proc.poll() is None else None)
        lines=[]
        def output():
            for line in proc.stdout:
                lines.append(line)
                if line.strip()=='SHIP_MANAGED_READY':
                    proc.stdin.write('UPDATE\n');proc.stdin.flush()
        reader=Thread(target=output);reader.start()
        try:
            self.assertEqual(proc.wait(timeout=30),75,lines)
            reader.join(timeout=5)
            self.assertTrue(any('SHIP_MANAGED_READY' in line for line in lines))
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            reader.join(timeout=5);proc.stdin.close();proc.stdout.close();proc.stderr.close()

    def test_automatic_signed_live_restart(self):
        stop=Event();out=[]
        def run():
            try:out.append(managed_launch(self.store,self.config.parent,Path(__file__).resolve().parents[1],
                                          stop_event=stop,no_browser=True))
            except Exception as e:out.append(e)
        t=Thread(target=run);t.start()
        def await_ready(commit):
            until=time.monotonic()+30
            while time.monotonic()<until:
                if self.store.status()['last_supervised_start']==dict(commit=commit,state='ready'):return
                if out:self.fail(str(out))
                time.sleep(.1)
            self.fail('Managed startup not confirmed')
        try:
            await_ready(None)
            self.store.stage(*self.signed(self.real_source(),'6'*40))
            await_ready('6'*40)
            self.assertEqual(self.store.status()['active'],'6'*40)
        finally:
            stop.set();t.join(timeout=30)
        self.assertFalse(t.is_alive())
        self.assertEqual(out,[0])

    def test_multiple_releases_do_not_cycle_and_rollback_discards_pending(self):
        archive=self.real_source()
        commits=[c*40 for c in '1234']
        for commit in commits[:3]:
            self.store.stage(*self.signed(archive,commit))
            self.store.activate(commit,automatic=True)
            self.store.runtime(commit,'ready')
        reopened=ReleaseStore(self.config)
        self.assertIsNone(reopened.status()['pending'])
        self.assertFalse(reopened.qualify(commits[0]))
        stop=Event();stop.set()
        self.assertEqual(managed_launch(reopened,self.config.parent,Path(__file__).resolve().parents[1],
                                       stop_event=stop,no_browser=True),0)
        self.assertEqual(reopened.status()['active'],commits[2])
        reopened.stage(*self.signed(archive,commits[3]))
        reopened.rollback()
        fresh=ReleaseStore(self.config).status()
        self.assertIsNone(fresh['pending'])
        self.assertEqual(fresh['active'],commits[1])

    def test_superseded_interrupted_and_revoked_automatic_deployment(self):
        archive=self.real_source()
        first,second='a'*40,'b'*40
        self.store.stage(*self.signed(archive,first))
        self.assertTrue(self.store.qualify(first))
        self.assertEqual(ReleaseStore(self.config).status()['pending'],first)
        self.store.stage(*self.signed(archive,second))
        self.assertFalse(self.store.select_qualified(first,None))
        self.assertTrue(self.store.qualify(second))
        self.store.trust(self.key.public_key().public_bytes_raw(),False)
        self.assertFalse(self.store.select_qualified(second,None))
        self.assertIsNone(self.store.status()['active'])
        self.store.stage(*self.signed(archive,first))
        self.assertEqual(self.store.status()['pending'],second)
        self.store.activate(second)
        self.assertEqual(self.store.status()['trial'],second)
        # Simulate a restart before the supervised process signalled readiness.
        code=self.store.validate(second)
        (code/'cognitive_os'/'ship.py').write_text('damaged',encoding='utf-8')
        stop=Event();stop.set()
        self.assertEqual(managed_launch(ReleaseStore(self.config),self.config.parent,
                                       Path(__file__).resolve().parents[1],stop_event=stop,no_browser=True),0)
        self.assertIsNone(self.store.status()['active'])
        self.assertIsNone(self.store.status()['trial'])

    def test_managed_local_paths_do_not_follow_version_slots(self):
        from cognitive_os.ship_update import launch_options
        base=self.root/'Projects'/'CognitiveOS'
        options=launch_options(base,disks=[self.root],remote_port=51234)
        self.assertEqual(options,['--remote-port','51234','--software-root',str(self.root.resolve()),
                                  '--disk',str(self.root)])
        self.assertEqual(launch_options(base,self.root/'external'),['--software-root',str(self.root/'external')])
        with self.assertRaises(ValueError):launch_options(base,remote_port=0)

    def test_changed_qualified_slot_and_supervisor_exclusion(self):
        import sqlite3
        from cognitive_os.ship_update import supervisor_lease
        from cognitive_os.private_state import state_database
        from contextlib import closing
        with supervisor_lease(self.store):
            with self.assertRaises(sqlite3.OperationalError):
                with supervisor_lease(self.store):self.fail('duplicate control')
        with closing(sqlite3.connect(state_database(self.config,'studio-session.sqlite3'))) as active:
            active.execute('BEGIN IMMEDIATE')
            with self.assertRaises(sqlite3.OperationalError):
                with supervisor_lease(self.store):self.fail('live workbench')
        candidate='d'*40
        self.store.stage(*self.signed(self.real_source(),candidate))
        self.assertTrue(self.store.qualify(candidate))
        (self.store.slot(candidate)/'manifest.json').write_text('{}',encoding='utf-8')
        self.assertFalse(self.store.select_qualified(candidate,None))
        self.assertIsNone(self.store.status()['pending'])
        self.assertEqual(self.store.status()['releases'][0]['state'],'rejected')
