"""Original Studio with a disposable local catalog, synthetic layers and no external requests."""
import base64
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from cognitive_os import ship, studio_import, studio_install, studio_profiles, studio_tools, studio_server
from cognitive_os.remote_access import ApprovalRefused, Denied
from cognitive_os import instance_archive, existing_ship, ship_update
from cognitive_os.studio import Studio
from init_instance import initialize


ORIGINAL_PULL = studio_install.pull

def sha(data):
    return hashlib.sha256(data).hexdigest()


class LocalModels(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base=self.root/"Resources/Models/Ollama"
        self.blobs=self.base/"blobs"
        self.blobs.mkdir(parents=True)
        self.app,_,control,_=self.enterContext(ship.workspaces(self.root/"fixture",self.root,remote_port=0))
        self.a=self.app.remote_access
        self.install=self.a.owner
        self.status=lambda:self.install("personalModelStatus")
        self.original={"personal":{"original:latest":"a"*64},"test":{"fixture:latest":"b"*64}}
        with self.a.db() as db:
            db.execute("UPDATE settings SET models=?",(json.dumps(self.original),))
        self.start=self.a.config()
        self.catalog=[]
        self.pinData={}
        self.requests=[]
        self.models=list(studio_profiles.LOCAL_TEXT)
        self.model=self.models[0]
        fixture={}
        for name, preset in studio_profiles.LOCAL_TEXT.items():
            source=name.encode()
            config=b"{}"
            raw=json.dumps(dict(config={"size":2,"digest":"sha256:"+sha(config)},layers=[
                {"mediaType":"application/vnd.ollama.image.model","size":len(source),"digest":"sha256:"+sha(source)}])).encode()
            self.pinData[name]=raw
            fixture[name]=replace(preset,digest=sha(raw),size=len(source)+2)
        self.enterContext(patch.dict(studio_profiles.LOCAL_TEXT,fixture))
        self.owned=self.enterContext(patch.object(control.services,"status",return_value=dict(owned=True,pid=32)))
        self.enterContext(patch.object(studio_install,"supported",return_value=True))
        self.enterContext(patch.object(studio_tools,"resident",return_value={}))
        self.enterContext(patch.object(studio_install.ollama_adapter,"request_json",side_effect=self.tags))
        self.enterContext(patch.object(studio_tools,"api",side_effect=self.engine))
        self.registry=self.enterContext(patch.object(studio_install,"registry",side_effect=self.pinData.__getitem__))
        self.pull=self.enterContext(patch.object(studio_install,"pull",side_effect=self.download))
        self.gpu=dict(status="ok",devices=[{"memory_free_mib":23000}])
        self.enterContext(patch.object(studio_tools.inventory,"probe_nvidia",return_value=self.gpu))
        self.enterContext(patch.object(studio_tools.comfy,"discover",return_value=([], "")))
        self.enterContext(patch.object(studio_install.shutil,"disk_usage",return_value=SimpleNamespace(free=1<<36)))

    def queue_status(self):
        return self.install("personalModelQueueStatus")

    def enqueue_model(self,name):
        return self.install("personalModelEnqueue",name=name,pin=sha(self.pinData[name]),confirmed=True)

    def wait_queue(self,predicate):
        import time
        end=time.monotonic()+10
        while time.monotonic()<end:
            current=self.queue_status()
            if predicate(current):
                # A paused row is visible before _run releases management. Wait for
                # the fixture worker to exit before the next nonblocking owner call.
                if current["paused"]:
                    queue = self.a.model_install_queue
                    with queue.guard:
                        worker = queue.thread
                    if worker is not None:
                        worker.join(max(0, end-time.monotonic()))
                        self.assertFalse(worker.is_alive(), "paused queue did not stop")
                return current
            time.sleep(.01)
        self.fail("queue state did not arrive: "+repr(current))

    def test_queue_starts_only_the_configured_stopped_engine(self):
        first,second=self.models[:2]
        services=self.a.control.services
        self.owned.return_value=dict(installed=True,state="stopped",owned=False,pid=None,port_busy=False)
        def started():
            self.owned.return_value=dict(installed=True,state="starting",owned=True,pid=32,port_busy=True)
        with patch.object(services,"start",side_effect=started) as start,patch.object(services,"stop") as stop:
            self.enqueue_model(first);self.enqueue_model(second)
            result=self.wait_queue(lambda q:len(q["items"])==2 and all(i["state"]=="complete" for i in q["items"]))
            start.assert_called_once_with();stop.assert_not_called();self.assertFalse(result["paused"])
            self.assertEqual([a.args[0] for a in self.pull.call_args_list],[first,second])
            self.assertTrue(self.a.control.runtime.automatic)

    def test_stopped_unconfirmed_recovery_requires_closure_before_managed_restart(self):
        name=self.model;services=self.a.control.services
        def lost(n):self.download(n);raise TimeoutError('fixture lost response')
        self.pull.side_effect=lost;self.enqueue_model(name)
        row=self.wait_queue(lambda q:q['paused'] and q['items'][0]['state']=='needs_review')['items'][0]
        args=dict(id=row['id'],name=name,pin=sha(self.pinData[name]),confirmed=True)
        self.owned.return_value=dict(installed=True,state='stopped',owned=False,pid=None,port_busy=False)
        with patch.object(services,'start') as start:
            self.install('personalModelQueueRecover',**args)
            self.wait_queue(lambda q:q['paused'] and q['items'][0]['phase']=='waiting_engine')
            start.assert_not_called();self.assertEqual(self.pull.call_count,1)
        self.install('personalModelClose',name=name,pin=args['pin'],confirmed=True)
        def started():self.owned.return_value=dict(owned=True,pid=32)
        with patch.object(services,'start',side_effect=started) as start:
            self.install('personalModelQueueRecover',**args)
            self.wait_queue(lambda q:q['items'][0]['state']=='complete')
            start.assert_called_once_with();self.assertEqual(self.pull.call_count,1)

    def test_failed_queue_engine_start_pauses_without_marking_failed_or_retrying(self):
        first,second=self.models[:2];services=self.a.control.services
        self.owned.return_value=dict(installed=True,state="exited",owned=False,pid=None,port_busy=False)
        with patch.object(services,"start",side_effect=ValueError("fixture failed")) as start:
            self.enqueue_model(first)
            self.wait_queue(lambda q:q["paused"] and q["items"][0]["phase"]=="waiting_engine")
            self.enqueue_model(second)
            self.assertEqual([r["state"] for r in self.queue_status()["items"]],["queued","queued"])
            self.assertEqual(self.queue_status()["items"][0]["progress"]["reason"],"start_failed")
            start.assert_called_once_with();self.pull.assert_not_called()
            self.assertTrue(all(r["installation"] is None for r in self.status()))
        self.owned.return_value=dict(owned=True,pid=32)
        self.install("personalModelQueueResume",confirmed=True)
        self.wait_queue(lambda q:all(r["state"]=="complete" for r in q["items"]))
        self.assertEqual([a.args[0] for a in self.pull.call_args_list],[first,second])

    def test_queue_never_adopts_external_engine_even_if_catalog_responds(self):
        self.owned.return_value=dict(installed=True,state="external",owned=False,pid=None,port_busy=True)
        services=self.a.control.services
        with patch.object(services,"start") as start,patch.object(services,"stop") as stop:
            self.enqueue_model(self.model)
            self.wait_queue(lambda q:q["paused"] and q["items"][0]["phase"]=="waiting_engine")
            start.assert_not_called();stop.assert_not_called();self.pull.assert_not_called()
            self.assertEqual(self.queue_status()["items"][0]["progress"]["reason"],"external")
            self.assertIsNone(self.status()[0]["installation"])

    def test_model_queue_serial_download_and_waiting_cancel(self):
        first,second,third=self.models[:3]
        entered,release=Event(),Event()
        requests=[]
        def blocked(name):
            requests.append(name)
            if name==first:
                studio_install.report("downloading",3,10)
                entered.set()
                self.assertTrue(release.wait(5))
            self.download(name)
        self.pull.side_effect=blocked
        try:
            self.enqueue_model(first)
            self.assertTrue(entered.wait(4))
            second_id=self.enqueue_model(second)["items"][-1]["id"]
            self.enqueue_model(third)
            with self.assertRaises(Denied):
                self.enqueue_model(third)
            rows=self.queue_status()["items"]
            self.assertEqual([i["state"] for i in rows],["running","queued","queued"])
            self.assertEqual(rows[0]["phase"],"downloading")
            self.assertEqual(rows[0]["progress"]["completed"],3)
            self.assertEqual(rows[0]["progress"]["total"],10)
            self.install("personalModelQueueCancel",id=second_id)
            self.assertEqual(requests,[first])
        finally:
            release.set()
        result=self.wait_queue(lambda q:[i["state"] for i in q["items"]]==["complete","cancelled","complete"])
        self.assertEqual(requests,[first,third])
        self.assertEqual(set(self.a.pins("personal"))-set(self.original["personal"]),{first,third})
        self.assertFalse(result["paused"])

    def test_model_queue_uncertain_install_blocks_later_jobs(self):
        first,second=self.models[:2]
        entered,release=Event(),Event()
        def fail(name):
            entered.set()
            release.wait(5)
            raise ValueError("unknown transfer result")
        self.pull.side_effect=fail
        try:
            self.enqueue_model(first)
            self.assertTrue(entered.wait(4))
            self.enqueue_model(second)
        finally:
            release.set()
        result=self.wait_queue(lambda q:q["paused"] and q["items"][0]["state"]=="needs_review")
        self.assertEqual(result["items"][1]["state"],"queued")
        self.assertEqual(self.pull.call_count,1)
        with self.assertRaises(Denied):
            self.install("personalModelQueueResume",confirmed=True)
        self.assertNotIn(first,self.a.pins("personal"))

    def test_model_queue_restart_is_explicit_and_never_replays_old_running(self):
        from cognitive_os.model_install_queue import ModelInstallQueue
        first,second=self.models[:2]
        now=1.0
        with self.a.db() as db:
            for n,state in [(first,"running"),(second,"queued")]:
                db.execute("INSERT INTO personal_model_queue(id,name,pin,state,phase,created,updated) VALUES(?,?,?,?,?,?,?)",
                           (uuid4().hex,n,sha(self.pinData[n]),state,"downloading",now,now))
        self.a.model_install_queue=ModelInstallQueue(self.a)
        result=self.queue_status()
        self.assertTrue(result["paused"])
        self.assertEqual([i["state"] for i in result["items"]],["needs_review","queued"])
        self.assertEqual(self.pull.call_count,0)
        self.install("personalModelQueueResume",confirmed=True)
        result=self.wait_queue(lambda q:[i["state"] for i in q["items"]]==["failed","complete"])
        self.assertEqual(result["items"][0]["phase"],"interrupted_not_replayed")
        self.pull.assert_called_once_with(second)

    def test_clean_retry_preserves_history_and_refuses_any_residue(self):
        name=self.model;services=self.a.control.services
        def lost(n):self.download(n);raise TimeoutError('fixture lost response')
        self.pull.side_effect=lost
        self.enqueue_model(name)
        original=self.wait_queue(lambda q:q['paused'] and q['items'][0]['state']=='needs_review')['items'][0]
        args=dict(id=original['id'],name=name,pin=sha(self.pinData[name]),confirmed=True)
        self.owned.return_value=dict(installed=True,state='stopped',owned=False,pid=None,port_busy=False)
        self.install('personalModelClose',name=name,pin=args['pin'],confirmed=True)
        weight=self.blobs/('sha256-'+sha(name.encode()))
        manifest=studio_install.manifest_path(self.base,name)
        for invalid in (dict(confirmed=False),dict(id='wrong'),dict(pin='0'*64)):
            with self.assertRaises(Denied):self.install('personalModelQueueRetryClean',**(args|invalid))
        with self.assertRaisesRegex(ValueError,'同名模型'):self.install('personalModelQueueRetryClean',**args)
        self.assertTrue(weight.is_file());self.assertTrue(manifest.is_file())
        manifest.unlink();weight.unlink() # simulated owner cleanup, never done by the operation
        self.catalog[:]=[row for row in self.catalog if row.get("name")!=name]
        partial=weight.with_name(weight.name+'-partial-0');partial.write_bytes(b'fixture')
        with self.assertRaisesRegex(ValueError,'下载残留'):self.install('personalModelQueueRetryClean',**args)
        self.assertEqual(partial.read_bytes(),b'fixture');partial.unlink()
        raw_manifest=self.blobs/('sha256-'+args['pin']);raw_manifest.write_bytes(self.pinData[name])
        with self.assertRaisesRegex(ValueError,'清单摘要'):self.install('personalModelQueueRetryClean',**args)
        self.assertTrue(raw_manifest.is_file());raw_manifest.unlink()
        unrelated=self.blobs/('sha256-'+'f'*64);unrelated.write_bytes(b'unrelated fixture')
        import sqlite3
        # Failed insertion rolls the ledger retirement back; no new pull.
        with patch('cognitive_os.model_install_queue.uuid4',return_value=SimpleNamespace(hex=original['id'])):
            with self.assertRaises(sqlite3.IntegrityError):self.install('personalModelQueueRetryClean',**args)
        self.assertEqual(self.status()[0]['installation'],'closed_unapproved')
        self.assertEqual(self.queue_status()['items'][0]['state'],'needs_review')
        self.assertEqual(self.pull.call_count,1)
        before=self.owned.return_value
        def raced(n):
            self.owned.return_value=dict(installed=True,state='external',owned=False,pid=None,port_busy=True)
            return self.pinData[n]
        self.registry.side_effect=raced
        with self.assertRaisesRegex(ValueError,'引擎状态已变化'):self.install('personalModelQueueRetryClean',**args)
        self.owned.return_value=before;self.registry.side_effect=self.pinData.__getitem__
        self.assertEqual(self.status()[0]['installation'],'closed_unapproved')
        self.assertEqual(len(self.queue_status()['items']),1)
        self.pull.side_effect=self.download
        def started():self.owned.return_value=dict(owned=True,pid=32)
        with patch.object(services,'start',side_effect=started) as start:
            self.install('personalModelQueueRetryClean',**args)
            q=self.wait_queue(lambda q:len(q['items'])==2 and q['items'][1]['state']=='complete')
            start.assert_called_once_with()
        self.assertEqual(q['items'][0]['id'],original['id'])
        self.assertEqual(q['items'][0]['phase'],'clean_retry_replaced')
        self.assertNotEqual(q['items'][1]['id'],original['id'])
        self.assertEqual(self.pull.call_count,2)
        self.assertEqual(unrelated.read_bytes(),b'unrelated fixture')
        with self.a.db() as db:
            self.assertEqual(db.execute('SELECT original_id,new_id,name,pin FROM personal_model_clean_retries').fetchone(),(original['id'],q['items'][1]['id'],name,args['pin']))
        with self.assertRaises((Denied,ValueError)):self.install('personalModelQueueRetryClean',**args)
        self.assertEqual(self.pull.call_count,2)

    def closed_named_fixture(self):
        from cognitive_os import model_cleanup
        name=self.model
        def lost(n):self.download(n);self.downgrade_anchor(n);raise TimeoutError('fixture lost response')
        self.pull.side_effect=lost;self.enqueue_model(name)
        row=self.wait_queue(lambda q:q['paused'] and q['items'][0]['state']=='needs_review')['items'][0]
        args=dict(id=row['id'],name=name,pin=sha(self.pinData[name]),confirmed=True)
        self.owned.return_value=dict(installed=True,state='stopped',owned=False,pid=None,port_busy=False)
        self.install('personalModelClose',name=name,pin=args['pin'],confirmed=True)
        self.owned.return_value=dict(owned=True,pid=32)
        return args

    def test_named_discard_calls_official_delete_and_verifies_old_attempt(self):
        from cognitive_os import model_cleanup
        args=self.closed_named_fixture();name=args['name']
        other=self.blobs/('sha256-'+'f'*64);other.write_bytes(b'shared fixture')
        def deleted(n):
            self.assertEqual(n,name)
            self.assertEqual(ship_update.update_hold(self.a.instance),'model_install_pending')
            primary,extra=studio_install._manifest_files(self.base,name)
            for path in (primary,*extra,self.blobs/('sha256-'+sha(name.encode()))):path.unlink()
            self.catalog[:]=[r for r in self.catalog if r['name']!=name]
        with patch.object(model_cleanup,'_delete',side_effect=deleted) as delete:
            rows=self.install('personalModelDiscardNamed',**args)
            delete.assert_called_once_with(name)
            self.assertEqual(rows[0]['cleanup']['phase'],'cleaned')
            self.assertEqual(rows[0]['installation'],'closed_unapproved')
            self.assertEqual(other.read_bytes(),b'shared fixture')
            self.assertIsNone(ship_update.update_hold(self.a.instance))
            self.assertEqual(self.pull.call_count,1)
        self.assertNotIn(name,self.a.pins('personal'))
        # The verified idle managed engine can be reused directly; no extra
        # stop/start or re-installation of the software is necessary.
        self.pull.side_effect=self.download
        with patch.object(self.a.control.services,'start') as start:
            self.install('personalModelQueueRetryClean',**args)
            self.wait_queue(lambda q:len(q['items'])==2 and q['items'][1]['state']=='complete')
            start.assert_not_called()
        self.assertEqual(self.pull.call_count,2)

    def test_named_discard_lost_reply_holds_restart_then_read_only_reconciles(self):
        from cognitive_os import model_cleanup
        args=self.closed_named_fixture();name=args['name']
        def lost(n):
            primary,extra=studio_install._manifest_files(self.base,name)
            for path in (primary,*extra,self.blobs/('sha256-'+sha(name.encode()))):path.unlink()
            self.catalog[:]=[r for r in self.catalog if r['name']!=name]
            raise TimeoutError('lost delete receipt')
        with patch.object(model_cleanup,'_delete',side_effect=lost) as delete:
            with self.assertRaisesRegex(ValueError,'待核对|未核实'):self.install('personalModelDiscardNamed',**args)
            record=self.status()[0]
            self.assertEqual(record['cleanup']['phase'],'requesting')
            self.assertEqual(ship_update.update_hold(self.a.instance),'model_install_pending')
            with self.assertRaises(Denied):self.install('personalModelDiscardNamed',**args)
            check=args|dict(id=record['cleanup']['id'])
            with self.assertRaises(Denied):self.install('personalModelDiscardCheck',**check)
            self.owned.return_value=dict(installed=True,state='stopped',owned=False,pid=None,port_busy=False)
            rows=self.install('personalModelDiscardCheck',**check)
            self.assertEqual(rows[0]['cleanup']['phase'],'cleaned')
            self.assertIsNone(ship_update.update_hold(self.a.instance))
            delete.assert_called_once_with(name)
        self.assertEqual(self.pull.call_count,1)

    def test_named_discard_shared_residue_does_not_claim_clean(self):
        from cognitive_os import model_cleanup
        args=self.closed_named_fixture();name=args['name']
        weight=self.blobs/('sha256-'+sha(name.encode()))
        def deleted(n):
            primary,extra=studio_install._manifest_files(self.base,name)
            for path in (primary,*extra):path.unlink()
            self.catalog[:]=[]
        with patch.object(model_cleanup,'_delete',side_effect=deleted):
            rows=self.install('personalModelDiscardNamed',**args)
        self.assertEqual(rows[0]['cleanup']['phase'],'named_removed_residue')
        self.assertTrue(weight.is_file())
        with self.assertRaises((Denied,ValueError)):
            self.install('personalModelQueueRetryClean',**args)
        self.assertEqual(self.pull.call_count,1)

    def test_named_discard_never_uses_alias_or_granted_name(self):
        from cognitive_os import model_cleanup
        args=self.closed_named_fixture();name=args['name']
        alias=dict(name='alias:latest',digest=args['pin'],size=20)
        with patch.object(model_cleanup,'_delete') as delete:
            self.catalog.append(alias)
            with self.assertRaises(Denied):self.install('personalModelDiscardNamed',**args)
            self.catalog.remove(alias)
            with self.a.db() as db:
                saved=json.loads(db.execute('SELECT models FROM settings').fetchone()[0]);saved['test']['alias:latest']=args['pin'];db.execute('UPDATE settings SET models=?',(json.dumps(saved),))
            with self.assertRaises(Denied):self.install('personalModelDiscardNamed',**args)
            delete.assert_not_called()
        self.assertTrue(studio_install.manifest_path(self.base,name).is_file())
        self.assertIsNone(ship_update.update_hold(self.a.instance))

    def test_empty_orphan_cleanup_removes_only_exact_failed_target(self):
        args=self.closed_named_fixture();name=args['name']
        self.owned.return_value=dict(installed=True,state='stopped',owned=False,pid=None,port_busy=False)
        primary,extra=studio_install._manifest_files(self.base,name)
        # Simulate a failed cache before/after removal of its named pointers,
        # retaining the raw-addressed manifest and the full model weight.
        primary.unlink();extra[0].unlink();self.catalog[:]=[]
        weight=self.blobs/('sha256-'+sha(name.encode()));partial=weight.with_name(weight.name+'-partial-7');partial.write_bytes(b'fixture')
        unrelated=self.blobs/('sha256-'+'f'*64);unrelated.write_bytes(b'keep fixture')
        with self.assertRaises(Denied):self.install('personalModelDiscardEmptyOrphans',**args)
        with self.a.db() as db:db.execute("UPDATE settings SET models=?",(json.dumps({'personal':{},'test':{}}),))
        other=primary.with_name('other-fixture');other.write_bytes(b'fixture')
        with self.assertRaises(Denied):self.install('personalModelDiscardEmptyOrphans',**args)
        self.assertTrue(weight.is_file());other.unlink()
        rows=self.install('personalModelDiscardEmptyOrphans',**args)
        self.assertEqual(rows[0]['cleanup']['phase'],'cleaned')
        self.assertEqual(rows[0]['cleanup']['kind'],'empty_orphans')
        self.assertFalse(weight.exists());self.assertFalse(partial.exists());self.assertFalse(extra[1].exists())
        self.assertEqual(unrelated.read_bytes(),b'keep fixture')
        self.assertIsNone(ship_update.update_hold(self.a.instance));self.assertEqual(self.pull.call_count,1)

    def test_empty_orphan_cleanup_interruption_holds_then_reconciles_without_second_delete(self):
        args=self.closed_named_fixture();name=args['name']
        self.owned.return_value=dict(installed=True,state='stopped',owned=False,pid=None,port_busy=False)
        primary,extra=studio_install._manifest_files(self.base,name);primary.unlink();extra[0].unlink();self.catalog[:]=[]
        with self.a.db() as db:db.execute("UPDATE settings SET models=?",(json.dumps({'personal':{},'test':{}}),))
        weight=self.blobs/('sha256-'+sha(name.encode()));original_unlink=Path.unlink
        def interrupted(path,*a,**kw):
            if path==weight:raise OSError('fixture cannot delete')
            return original_unlink(path,*a,**kw)
        with patch.object(Path,'unlink',interrupted):
            with self.assertRaisesRegex(ValueError,'结果未核实'):self.install('personalModelDiscardEmptyOrphans',**args)
        record=self.status()[0]
        self.assertEqual(record['cleanup']['phase'],'requesting')
        self.assertEqual(ship_update.update_hold(self.a.instance),'model_install_pending')
        self.assertTrue(weight.is_file())
        with patch.object(Path,'unlink') as unlink:
            rows=self.install('personalModelDiscardCheck',**(args|dict(id=record['cleanup']['id'])))
            unlink.assert_not_called()
        self.assertEqual(rows[0]['cleanup']['phase'],'named_removed_residue')
        self.assertIsNone(ship_update.update_hold(self.a.instance));self.assertTrue(weight.is_file())

    def test_fresh_install_does_not_adopt_unknown_partial_weight(self):
        prefix='sha256-'+sha(self.model.encode())
        partial=self.blobs/(prefix+'-partial-0');partial.write_bytes(b'fixture')
        with self.assertRaisesRegex(ValueError,'下载残留'):self.change(self.model)
        self.pull.assert_not_called();self.assertEqual(self.a.config(),self.start)
        self.assertEqual(partial.read_bytes(),b'fixture')
        self.assertIsNone(self.status()[0]['installation'])

    def test_pull_progress_accepts_only_pinned_manifest_layers(self):
        import io
        from unittest.mock import MagicMock
        sizes={"sha256:"+"a"*64:100,"sha256:"+"b"*64:10}
        a,b=sizes
        rows=[
            dict(status="pullingError",digest=a,total=100,completed=81),
            dict(status="pulling bbbbbbbbbbbb",digest=a,total=100,completed=72),
            dict(status="pulling aaaaaaaaaaaa",digest=a,total=100,completed=10),
            dict(status="pulling",digest=a,total=100,completed=8),
            dict(status="pulling",digest=a,total=101,completed=101),
            dict(status="pulling",digest="sha256:"+"c"*64,total=1000,completed=999),
            dict(status="pulling",digest=b,total=10,completed=True),
            dict(status="pulling",digest=b,total=10,completed=10),
            dict(status="verifying sha256 digest"),
            dict(status="success")]
        stream=io.BytesIO(b"".join(json.dumps(r).encode()+b"\n" for r in rows))
        stream.status=200
        connection=MagicMock()
        connection.getresponse.return_value=stream
        events=[]
        token=studio_install._sizes.set(sizes)
        try:
            with patch.object(studio_install,"HTTPConnection",return_value=connection), \
                 studio_install.reporting(lambda *v:events.append(v)):
                ORIGINAL_PULL(self.model)
        finally:
            studio_install._sizes.reset(token)
        self.assertEqual(events,[("downloading",10,110),("downloading",10,110),
                                 ("downloading",20,110),("engine_verifying",None,None)])

    def downgrade_anchor(self, name):
        """Ollama v0.40.18 Windows pull: v2 regular file + manifest blob + legacy anchor."""
        raw=self.pinData[name]
        legacy=self.base/"manifests/registry.ollama.ai/library"
        anchor=legacy.joinpath(*name.split(":"))
        anchor.parent.mkdir(parents=True,exist_ok=True)
        manifest=json.loads(raw)
        manifest["layers"].append(dict(mediaType="application/vnd.docker.distribution.manifest.v2+json",
                                       digest="sha256:"+sha(raw),size=len(raw)))
        anchor.write_text(json.dumps(manifest,separators=(",",":")))
        (self.blobs/("sha256-"+sha(raw))).write_bytes(raw)
        return anchor

    def test_ollama_windows_dual_manifest_all_five_presets(self):
        def complete(name):
            self.download(name)
            self.downgrade_anchor(name)
        self.pull.side_effect=complete
        for name in self.models:
            self.enqueue_model(name)
        result=self.wait_queue(lambda q:len(q["items"])==len(self.models) and
                               all(i["state"]=="complete" for i in q["items"]))
        self.assertFalse(result["paused"])
        self.assertEqual([r["name"] for r in result["items"]],self.models)
        self.assertEqual(self.pull.call_count,len(self.models))

    def test_corrupt_or_unrelated_legacy_anchor_never_accepted(self):
        self.download(self.model)
        anchor=self.downgrade_anchor(self.model)
        raw,items=studio_install._local_manifest(self.base,self.model)
        self.assertTrue(studio_install.verify_files(self.base,self.model,raw,items))
        original=anchor.read_bytes()
        wrong=json.loads(original);wrong["layers"][0]["size"]+=1
        anchor.write_text(json.dumps(wrong))
        with self.assertRaisesRegex(ValueError,"兼容清单"):
            studio_install.verify_files(self.base,self.model,raw,items)
        anchor.write_bytes(original)
        blob=self.blobs/("sha256-"+sha(raw));blob.write_bytes(b"x"*len(raw))
        with self.assertRaisesRegex(ValueError,"官方摘要"):
            studio_install.verify_files(self.base,self.model,raw,items)
        blob.write_bytes(raw)
        alias=self.base/"manifests/ollama.com/library"
        duplicate=alias.joinpath(*self.model.split(":"));duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(raw)
        with self.assertRaisesRegex(ValueError,"不兼容"):
            studio_install.verify_files(self.base,self.model,raw,items)

    def test_recover_original_queue_after_pull_without_second_download(self):
        first,second=self.models[:2]
        def lost(name):
            self.download(name);self.downgrade_anchor(name)
            raise TimeoutError("lost response")
        self.pull.side_effect=lost
        self.enqueue_model(first)
        review=self.wait_queue(lambda q:q["paused"] and q["items"][0]["state"]=="needs_review")
        self.enqueue_model(second)
        row=review["items"][0]
        args=dict(id=row["id"],name=first,pin=sha(self.pinData[first]),confirmed=True)
        for changed in (dict(confirmed=False),dict(id="wrong"),dict(pin="0"*64)):
            with self.assertRaises(Denied):
                self.install("personalModelQueueRecover",**(args|changed))
        self.pull.side_effect=lambda n:(self.download(n),self.downgrade_anchor(n))
        self.install("personalModelQueueRecover",**args)
        result=self.wait_queue(lambda q:all(i["state"]=="complete" for i in q["items"]))
        self.assertFalse(result["paused"])
        self.assertEqual([a.args[0] for a in self.pull.call_args_list],[first,second])
        self.assertIn(first,self.a.pins("personal"))

    def test_recover_closed_original_queue_only_after_verified_bytes(self):
        first,second=self.models[:2]
        def lost(name):
            self.download(name);self.downgrade_anchor(name)
            raise TimeoutError
        self.pull.side_effect=lost
        self.enqueue_model(first)
        review=self.wait_queue(lambda q:q["paused"] and q["items"][0]["state"]=="needs_review")
        self.enqueue_model(second)
        row=review["items"][0];args=dict(id=row["id"],name=first,pin=sha(self.pinData[first]),confirmed=True)
        self.owned.return_value=dict(state="stopped",owned=False,pid=None,port_busy=False)
        self.install("personalModelClose",name=first,pin=args["pin"],confirmed=True)
        self.owned.return_value=dict(owned=True,pid=32)
        b=self.blobs/("sha256-"+sha(first.encode()))
        b.write_bytes(b"!"*len(first))
        self.install("personalModelQueueRecover",**args)
        result=self.wait_queue(lambda q:q["paused"] and q["items"][0]["state"]=="needs_review")
        self.assertEqual(result["items"][0]["progress"]["last_phase"],"verifying")
        self.assertEqual(result["items"][1]["state"],"queued")
        self.assertNotIn(first,self.a.pins("personal"))
        self.assertEqual(self.pull.call_count,1)
        b.write_bytes(first.encode())
        self.pull.side_effect=self.download
        self.install("personalModelQueueRecover",**args)
        self.wait_queue(lambda q:all(i["state"]=="complete" for i in q["items"]))
        self.assertEqual(self.pull.call_count,2)

    def test_model_queue_requires_exact_owner_confirmation(self):
        with self.assertRaises(Denied):
            self.install("personalModelEnqueue",name=self.model,pin=sha(self.pinData[self.model]),confirmed=False)
        with self.assertRaises(Denied):
            self.install("personalModelEnqueue",name=self.model,pin="a"*64,confirmed=True)
        self.assertEqual(self.queue_status()["items"],[])
        self.assertEqual(self.pull.call_count,0)

    def tags(self,path):
        self.assertEqual(path,"/api/tags")
        return {"models":self.catalog}

    def engine(self,path,data=None):
        if path=="/api/show":return {"capabilities":["completion"],"license":"fixture"}
        if path=="/api/version":return {"version":"0.40.18"}
        self.assertEqual(path,"/api/generate")
        self.requests.append(data)
        return dict(response="合成回答",done=True,model=data["model"],done_reason="stop")

    def download(self,name):
        path=self.base/"manifests-v2/ollama.com/library"
        manifest=path.joinpath(*name.split(":"))
        manifest.parent.mkdir(parents=True,exist_ok=True)
        manifest.write_bytes(self.pinData[name])
        for raw in (name.encode(),b"{}"):
            path=self.blobs/("sha256-"+sha(raw))
            if not path.exists():path.write_bytes(raw)
        self.catalog.append(dict(name=name,digest="sha256:"+sha(self.pinData[name]),size=100))

    def change(self,name,approve=True):
        pin=sha(self.pinData[name])
        return self.install("personalModel",name=name,pin=pin if approve else "sha256:"+pin,approve=approve,
                            revision=None if approve else self.a.grant_revision(name))

    def import_fixture(self, *, change=None, managed=False):
        from tests.test_model_assets import wait
        from cognitive_os import model_assets
        app=self.a.app
        ident=uuid4().hex
        name="studio-"+ident+":latest"
        payload=b"GGUF"+bytes([3])+bytes(30)
        pin=sha(payload)
        selected=self.root/"example.gguf"
        selected.write_bytes(payload)
        asset=""
        if managed:
            model_assets.shutil.disk_usage.return_value.total=1<<38
            with patch.object(model_assets,"pick",return_value=[selected]):
                app.assets.start("files")
                job=wait(app.assets)
                self.assertEqual(job["state"],"ready")
                app.assets.start("import",token=job["token"],source="fixture",license="sample")
                self.assertEqual(wait(app.assets)["state"],"done")
            asset=app.assets.page()["items"][0]["id"]
            self.a.register("asset",asset)
            self.a.register("task",ident)
        task=app.submit(app.project("fixture"),ident,"import",b"",source="fixture",
                        license_note="sample",pin=pin,asset=asset)
        path=(self.base/"manifests-v2/ollama.com/library").joinpath(*name.split(":"))
        layer=dict(mediaType="application/vnd.ollama.image.model",size=len(payload),digest="sha256:"+pin)
        raw=json.dumps(dict(layers=[layer])).encode()
        path.parent.mkdir(parents=True)
        if change=="stale":
            path.write_bytes(raw)
        def create(route,args):
            self.assertEqual(route,"/api/create")
            self.assertEqual(args["model"],name)
            path.write_bytes(raw)
            (self.blobs/("sha256-"+pin)).write_bytes(payload if change!="corrupt" else b"!"*len(payload))
            self.catalog.append(dict(name=name,size=len(payload),digest=sha(raw)))
            if change=="pid":
                self.owned.return_value=dict(owned=True,pid=47)
            if change=="version":
                self.catalog[-1]["digest"]="e"*64
            return {"status":"success"}
        with patch.object(studio_import,"choose",return_value=selected) as picker, \
             patch.object(studio_import,"upload") as send,patch.object(studio_import,"api",side_effect=create) as call:
            if change:
                with self.assertRaises(ValueError):
                    app.run(task)
                self.assertEqual(app.snapshot()["tasks"][0]["state"],"failed" if change=="stale" else "unknown")
                with self.assertRaises(ValueError):
                    app.run(task)
                with self.assertRaises(ValueError):
                    app.result(task,True)
            else:
                app.run(task)
            self.assertEqual(picker.call_count,0 if managed else 1)
            self.assertEqual((send.call_count,call.call_count),(0,0) if change=="stale" else (1,1))
            self.pull.assert_not_called()
            self.registry.assert_not_called()
            self.assertFalse(self.requests)
        return task,name,pin,sha(raw)

    def test_import_verifies_selected_weight_and_persists_only_receipt(self):
        task,name,pin,manifest=self.import_fixture()
        body=Studio(self.a.instance).result(task,True)[1]
        self.assertNotIn(str(self.root).encode(),body)
        self.assertNotIn(b"example.gguf",body)
        r=json.loads(body)
        self.assertTrue(studio_import.checked_weight(r,name,pin))
        self.assertEqual(r["weight_check"],dict(kind="gguf-sha256-v1",source=pin,manifest=manifest,bytes=35))
        for bad in (dict(kind="other"),dict(source="e"*64),dict(manifest=pin),dict(bytes=True),dict(bytes=0)):
            altered=dict(r,weight_check={**r["weight_check"],**bad})
            self.assertFalse(studio_import.checked_weight(altered,name,pin))
        self.assertEqual(self.a.config(),self.start)

    def test_import_verified_binding_still_needs_separate_permission(self):
        task,name,pin,manifest=self.import_fixture(managed=True)
        self.assertNotIn(name,self.a.pins("test"))
        with self.a.db() as db:
            db.execute("UPDATE settings SET self_models=1")
        self.assertEqual(self.a.pins("test")[name],manifest)
        for reserved in (name,"library/"+name.split(":")[0].upper()):
            roles={"personal":{},"test":{reserved:"e"*64}}
            with self.a.db() as db:
                db.execute("UPDATE settings SET models=?",(json.dumps(roles),))
            self.assertEqual(self.a.pins("test"),roles["test"])
            with self.assertRaises(Denied):
                self.a.approved("test",name,manifest)
        self.assertEqual(self.a.pins("personal"),{})

    def import_use(self, name, manifest, kind="text"):
        app=self.a.app
        return app.submit(app.project("fixture use"),uuid4().hex,kind,b"synthetic" if kind=="text" else b"",
                          name=name,pin=manifest,minimum=1,source="fixture",license_note="fixture")

    def replace_weight(self, source):
        replacement=self.root/"replacement"
        replacement.write_bytes(b"!"*35)
        replacement.replace(self.blobs/("sha256-"+source))

    def test_import_current_keeps_answer_and_exact_unload_after_replacement(self):
        task,name,source,manifest=self.import_fixture()
        app=self.a.app
        receipt=app.result(task,True)[1]
        app.decide(task,"accept",sha(receipt))
        original=Path.open
        def without_blob(path,*args,**kwargs):
            self.assertNotEqual(path.parent,self.blobs)
            return original(path,*args,**kwargs)
        with patch.object(Path,"open",without_blob):
            self.assertEqual(app.import_receipt(name,manifest),sha(receipt))
            answered=self.import_use(name,manifest)
            app.run(answered)
            old=app.result(answered,True)[1]
            app.decide(answered,"accept",sha(old))
            queued=self.import_use(name,manifest)
            with app.transaction(False) as db:
                spec=json.loads(db.execute("SELECT spec FROM tasks WHERE id=?",(queued,)).fetchone()[0])
            self.assertEqual(spec["model"]["import_receipt"],sha(receipt))
            with self.assertRaisesRegex(ValueError,"模型或引擎变化"):
                studio_tools.preflight(spec)  # rollback reader cannot unwrap the new descriptor
        self.replace_weight(source)
        with self.assertRaisesRegex(ValueError,"原导入"):
            app.run(queued)
        with self.assertRaisesRegex(ValueError,"原导入"):
            studio_server.inspect_model(app,name)
        for kind in ("load","embedding","text"):
            with self.assertRaisesRegex(ValueError,"原导入"):
                self.import_use(name,manifest,kind)
        row,=studio_server._local_dispatch(app,"diagnostics",{})["models"]
        self.assertEqual((row["studio_origin"],row["import_hold"]),("unverified",True))
        self.assertEqual(len(self.requests),1)
        self.assertEqual(Studio(self.a.instance).result(answered)[1],old)
        self.assertEqual(Studio(self.a.instance).result(task)[1],receipt)
        self.assertEqual(next(t for t in app.snapshot()["tasks"] if t["id"]==queued)["state"],"queued")
        release=self.import_use(name,manifest,"unload")
        live={name:dict(digest=manifest,bytes=35)}
        with patch.object(studio_tools,"resident",side_effect=[live,live,{}]):
            app.run(release)
        self.assertEqual(len(self.requests),2)
        self.assertEqual(self.requests[-1],dict(model=name,stream=False,keep_alive=0))

    def test_import_current_scopes_checks_before_remote_catalog_read(self):
        task,name,source,manifest=self.import_fixture(managed=True)
        with patch.object(studio_import,"check_current",side_effect=AssertionError):
            for role in ("personal","test"):
                self.assertEqual(self.a.dispatch(role,"diagnostics",{})["models"],[])
        with self.a.db() as db:
            db.execute("UPDATE settings SET self_models=1")
        self.assertNotIn("import_hold",self.a.dispatch("test","diagnostics",{})["models"][0])
        self.replace_weight(source)
        row,=self.a.dispatch("test","diagnostics",{})["models"]
        self.assertTrue(row["import_hold"] and row["file_hold"])
        self.assertNotIn("file_binding",str(row))
        self.assertEqual(self.a.pins("test")[name],manifest)
        self.assertNotIn(name,self.a.pins("personal"))
        self.assertFalse(self.requests)

    def test_import_current_refuses_alias_tag_change_manifest_edit_or_lost_owner(self):
        task,name,source,manifest=self.import_fixture()
        app=self.a.app
        for alias,digest in (("library/"+name,manifest),(name.upper(),manifest),
                             (name,"e"*64),("studio-"+uuid4().hex+":latest",manifest)):
            with self.assertRaisesRegex(ValueError,"原导入"):
                app.import_receipt(alias,digest)
        self.owned.return_value=dict(owned=False,pid=32)
        with self.assertRaisesRegex(ValueError,"原导入"):
            app.import_receipt(name,manifest)
        self.owned.return_value=dict(owned=True,pid=57)
        self.assertTrue(app.import_receipt(name,manifest))
        path=(self.base/"manifests-v2/ollama.com/library").joinpath(*name.split(":"))
        path.write_bytes(path.read_bytes().replace(source.encode(),b"0"*64))
        with self.assertRaisesRegex(ValueError,"原导入"):
            app.import_receipt(name,manifest)
        self.assertFalse(self.requests)

    def test_import_current_rechecks_after_final_preflight(self):
        task,name,source,manifest=self.import_fixture()
        app=self.a.app
        queued=self.import_use(name,manifest)
        preflight=studio_tools.preflight
        def final(spec):
            preflight(spec)
            if check.call_count==2:
                self.replace_weight(source)
        with patch.object(studio_tools,"preflight",side_effect=final) as check:
            with self.assertRaisesRegex(ValueError,"原导入"):
                app.run(queued)
        self.assertEqual(app.snapshot()["tasks"][0]["state"],"failed")
        self.assertFalse(self.requests)

    def test_import_current_keeps_older_catalog_receipts_distinct(self):
        task,name,source,manifest=self.import_fixture()
        app=self.a.app
        receipt=json.loads(app.result(task,True)[1])
        spec=dict(request=task,name=name,pin=source)
        receipt.pop("file_binding")
        self.assertTrue(studio_import.checked_weight(receipt,name,source))
        with self.assertRaises(ValueError):
            studio_import.check_current(self.a,receipt,spec,manifest)
        receipt.pop("weight_check")
        self.assertFalse(studio_import.check_current(None,receipt,spec,manifest))
        with self.assertRaises(ValueError):
            studio_import.check_current(None,receipt,spec,"d"*64)
        app.decide(task,"revoke")
        with self.assertRaisesRegex(ValueError,"原导入"):
            self.import_use(name,manifest)
        self.assertFalse(self.requests)

    def test_embedding_rechecks_original_import_after_engine_metadata_before_send(self):
        _,name,source,manifest=self.import_fixture()
        app=self.a.app
        reads=[]
        def metadata(path,data=None,**kwargs):
            if path=="/api/tags":return self.tags(path)
            if path=="/api/version":return dict(version="0.40.18")
            if path=="/api/show":
                if "timeout" in kwargs:
                    reads.append(path)
                    self.replace_weight(source)
                return dict(capabilities=["embedding"],license="fixture")
            if path=="/api/ps":return dict(models=[])
            self.fail("Unexpected model operation "+path)
        with patch.object(studio_tools,"api",side_effect=metadata), \
                patch.object(studio_tools.ollama_adapter,"request_json",side_effect=metadata):
            queued=self.import_use(name,manifest,"embedding")
            with self.assertRaisesRegex(ValueError,"原导入"):
                app.run(queued)
            self.assertEqual(reads,["/api/show"])
            self.assertEqual(self.queue_page()[queued]["state"],"failed")
            with self.assertRaises(ValueError):
                app.run(queued)
            self.assertFalse(self.requests)

    def test_import_current_holds_load_and_embedding_results_after_change(self):
        task,name,source,manifest=self.import_fixture()
        app=self.a.app
        def metadata(route,data=None):
            if route=="/api/show":
                return dict(capabilities=["completion","embedding"],license="fixture")
            return self.engine(route,data)
        with patch.object(studio_tools,"api",side_effect=metadata):
            for kind in ("load","embedding"):
                self.owned.return_value=dict(owned=True,pid=32)
                queued=self.import_use(name,manifest,kind)
                def complete(spec,raw,*,before_embed=None):
                    if kind=="embedding":
                        before_embed()
                    self.assertNotIn("import_receipt",spec["model"])
                    self.owned.return_value=dict(owned=False,pid=None)
                    return b"synthetic"
                with patch.object(studio_tools,"execute",side_effect=complete):
                    app.run(queued)
                with app.transaction(False) as db:
                    self.assertEqual(tuple(db.execute("SELECT state,output FROM tasks WHERE id=?",
                                                       (queued,)).fetchone()),("cancelled",None))

    def test_import_current_discards_response_when_file_changes_during_use(self):
        task,name,source,manifest=self.import_fixture()
        app=self.a.app
        queued=self.import_use(name,manifest)
        def change(route,data=None):
            result=self.engine(route,data)
            if route=="/api/generate":
                self.replace_weight(source)
            return result
        with patch.object(studio_tools,"api",side_effect=change):
            app.run(queued)
        with app.transaction(False) as db:
            self.assertEqual(tuple(db.execute("SELECT state,output,revoked FROM tasks WHERE id=?",
                                              (queued,)).fetchone()),("cancelled",None,1))
        for f in (lambda:app.result(queued,True),lambda:app.run(queued)):
            with self.assertRaises(ValueError):
                f()
        self.assertEqual(len(self.requests),1)

    def import_permissions(self):
        task,name,source,pin=self.import_fixture(managed=True)
        with self.a.db() as db:
            db.execute("INSERT INTO accounts VALUES('fixture',x'00',x'00',3000000000,1,'test','email:fixture@example.invalid')")
        self.enterContext(patch.object(self.a,"start_listener"))
        self.enterContext(patch("cognitive_os.remote_access.AccessVerifier"))
        def allow(personal=True,test=None,own=True,extra=None):
            page=self.install("status")
            models=dict(personal={name:pin} if personal else {},test=test or {})
            if extra:
                models['personal'].update(extra)
            return self.settings(models,self_models=own,models_revision=page["models_revision"])
        allow()
        projects={role:self.a.dispatch(role,"project",dict(title=role)) for role in ("test","personal")}
        def submit(role,kind="text",**extra):
            args=dict(project=projects[role],request=uuid4().hex,kind=kind,name=name,pin=pin,
                      minimum=1,source="fixture",license_note="fixture",
                      data=base64.b64encode(b"sample").decode() if kind=="text" else "")
            args.update(extra)
            return self.a.dispatch(role,"submit",args)
        return name,pin,allow,submit

    def test_import_grant_self_withdrawal_does_not_borrow_personal_or_revive_test_tasks(self):
        name,pin,allow,submit=self.import_permissions()
        task=submit("test")
        personal=submit("personal")
        owner=self.import_use(name,pin)
        self.assertEqual(self.queue_page("personal")[owner]["run_hold"],"owner_only")
        with self.assertRaises(Denied):
            self.a.dispatch("personal","run",dict(ident=owner))
        allow(own=False)
        self.assertNotIn(name,self.a.pins("test"))
        with self.assertRaises(ValueError):
            self.a.app.run(task)
        allow()
        self.assertEqual(self.a.pins("test")[name],pin)
        with patch.object(studio_install,"manifest_path",side_effect=AssertionError):
            for role in (None,"test","personal"):
                self.assertEqual(self.queue_page(role)[task]["run_hold"],"original_role")
        for role in ("personal","test"):
            with self.assertRaises(ValueError):
                self.a.dispatch(role,"run",dict(ident=task))
        with self.assertRaises(ValueError):
            self.a.app.run(task)
        self.assertFalse(self.requests)
        self.a.dispatch("test","run",dict(ident=submit("test")))
        self.a.dispatch("personal","run",dict(ident=personal))
        self.a.app.run(owner)
        self.assertEqual(len(self.requests),3)

    def test_import_grant_personal_version_rejects_stale_page_and_keeps_history(self):
        name,pin,allow,submit=self.import_permissions()
        version=lambda:self.a.dispatch("personal","diagnostics",{})["models"][0]["approval_version"]
        before=version()
        answered=submit("personal",approval_version=before)
        self.a.app.run(answered)
        body=self.a.app.result(answered,True)[1]
        self.a.app.decide(answered,"accept",sha(body))
        old=submit("personal",approval_version=before)
        allow(extra={"another:latest":"f"*64})
        self.assertEqual(before,version())
        self.assertNotIn("run_hold",self.queue_page()[old])
        allow(personal=False)
        allow()
        self.assertNotEqual(before,version())
        page=self.queue_page("personal")
        self.assertEqual(page[old]["approval_version"],before)
        self.assertEqual(page[old]["run_hold"],"grant_changed")
        self.assertEqual(self.queue_page()[old]["run_hold"],"original_role")
        with self.assertRaises(ValueError):
            self.a.app.run(old)
        with self.assertRaises(ApprovalRefused):
            submit("personal",approval_version=before)
        with self.assertRaises(Denied) as existing:
            submit("personal",approval_version=before,request=old)
        self.assertNotIsInstance(existing.exception,ApprovalRefused)
        self.assertEqual(set(page),set(self.queue_page("personal")))
        self.assertEqual(Studio(self.a.instance).result(answered)[1],body)
        self.a.app.run(submit("personal",approval_version=version()))
        self.assertEqual(len(self.requests),2)

    def chat_ref(self, task):
        row=self.queue_page("personal")[task]
        return dict(task=task,hash=row["hash"],input_hash=json.loads(row["spec"])["input_hash"])

    def unified_prompt(self, refs, *, question="sample", prior_question="sample", corrupt_answer=False):
        from cognitive_os.studio import CHAT_HEADER,CHAT_CURRENT
        history=[dict(user=prior_question,assistant=("fake answer" if corrupt_answer else self.a.app.result(r["task"],True)[1].decode())) for r in refs]
        return (CHAT_HEADER+"\n"+json.dumps(history,ensure_ascii=False)+"\n"+CHAT_CURRENT+question).encode() if refs else question.encode()

    def test_unified_conversation_binds_first_turn_and_exact_thread_for_remote(self):
        name,pin,_,submit=self.import_permissions()
        thread=uuid4().hex
        first=submit("personal",chat_thread=thread,chat_receipts=[])
        self.a.dispatch("personal","run",dict(ident=first))
        ref=self.chat_ref(first)
        first_spec=json.loads(self.queue_page("personal")[first]["spec"])
        self.assertEqual(first_spec["model"]["chat_receipts"],dict(version=2,role="personal",thread=thread,turns=[],question_hash=sha(b"sample")))
        encoded=base64.b64encode(self.unified_prompt([ref])).decode()
        child=submit("personal",chat_thread=thread,chat_receipts=[ref],data=encoded)
        self.a.dispatch("personal","run",dict(ident=child))
        self.assertEqual(self.queue_page("personal")[child]["state"],"review")
        self.assertNotIn(thread,json.dumps(self.requests))
        for altered in (self.unified_prompt([ref],prior_question="changed"),self.unified_prompt([ref],corrupt_answer=True)):
            with self.assertRaises((ValueError,Denied)):
                submit("personal",chat_thread=thread,chat_receipts=[ref],data=base64.b64encode(altered).decode())
        with self.assertRaises((ValueError,Denied)):
            submit("personal",chat_thread=uuid4().hex,chat_receipts=[ref],data=encoded)
        with self.assertRaises((ValueError,Denied)):
            submit("personal",chat_receipts=[ref]) # v1 cannot adopt v2
        with self.assertRaises((ValueError,Denied)):
            submit("test",chat_thread=thread,chat_receipts=[ref],data=encoded)
        legacy=submit("personal");self.a.dispatch("personal","run",dict(ident=legacy))
        old_ref=self.chat_ref(legacy)
        with self.assertRaises((ValueError,Denied)):
            submit("personal",chat_thread=thread,chat_receipts=[old_ref],data=base64.b64encode(self.unified_prompt([old_ref])).decode())
        pending=submit("personal",chat_thread=thread,chat_receipts=[ref],data=encoded)
        self.a.app.decide(first,"revoke")
        self.assertEqual(self.queue_page("personal")[pending]["run_hold"],"context_changed")
        with self.assertRaises((ValueError,Denied)):
            self.a.dispatch("personal","run",dict(ident=pending))

    def test_unified_local_owner_conversation_cannot_use_remote_turns(self):
        name,pin,_,remote_submit=self.import_permissions()
        project=self.a.app.project("local conversation");thread=uuid4().hex
        def submit(**extra):
            args=dict(project=project,request=uuid4().hex,kind="text",raw=b"sample",
                      name=name,pin=pin,minimum=1,source="fixture",license_note="fixture",
                      chat_thread=thread,chat_receipts=[])
            args.update(extra);return self.a.app.submit(**args)
        first=submit();self.a.app.run(first)
        ref=self.chat_ref(first)
        child=submit(chat_receipts=[ref],raw=self.unified_prompt([ref]));self.a.app.run(child)
        self.assertEqual(self.queue_page()[child]["state"],"review")
        with self.assertRaises(Denied):
            self.a.dispatch("personal","run",dict(ident=child))
        remote=remote_submit("personal",project=project,chat_thread=thread,chat_receipts=[])
        self.a.dispatch("personal","run",dict(ident=remote))
        remote_ref=self.chat_ref(remote)
        with self.assertRaises(ValueError):submit(chat_receipts=[remote_ref],raw=self.unified_prompt([remote_ref]))
        with self.assertRaises((ValueError,Denied)):
            remote_submit("personal",project=project,chat_thread=thread,chat_receipts=[ref],data=base64.b64encode(self.unified_prompt([ref])).decode())
        self.assertNotIn(thread,json.dumps(self.requests))

    def test_unified_failed_draft_recovers_only_new_question_without_revoked_history(self):
        _,_,_,submit=self.import_permissions()
        thread=uuid4().hex
        first=submit("personal",chat_thread=thread,chat_receipts=[])
        self.a.app.run(first);ref=self.chat_ref(first)
        raw=self.unified_prompt([ref],question="new question only")
        child=submit("personal",chat_thread=thread,chat_receipts=[ref],data=base64.b64encode(raw).decode())
        with patch.object(studio_tools,"execute",side_effect=ValueError("fixture failure")):
            with self.assertRaises(ValueError):self.a.app.run(child)
        if self.queue_page("personal")[child]["state"]=="unknown":
            self.a.app.decide(child,"stopped","fixture confirmed stopped")
        self.a.app.decide(first,"revoke")
        project=self.queue_page("personal")[child]["project"]
        self.assertEqual(self.a.app.draft(child,project),"new question only")

    def test_explicit_conversation_read_recovers_only_same_role_and_bounded_turns(self):
        _,_,_,submit=self.import_permissions();thread=uuid4().hex
        p=submit("personal",chat_thread=thread,chat_receipts=[])
        self.a.app.run(p);ref=self.chat_ref(p)
        q=submit("personal",chat_thread=thread,chat_receipts=[ref],data=base64.b64encode(self.unified_prompt([ref],question="new question")).decode())
        self.a.app.run(q);project=self.queue_page("personal")[q]["project"]
        current_version=self.a.dispatch("personal","diagnostics",{})["models"][0]["approval_version"]
        self.assertEqual(self.queue_page("personal")[q]["approval_version"],current_version)
        before=self.a.app.snapshot()
        reply=self.a.dispatch("personal","conversationRead",dict(project=project,anchor=q))
        self.assertEqual(reply["thread"],thread)
        self.assertEqual([t["user"] for t in reply["turns"]],["sample","new question"])
        self.assertEqual([t["task"] for t in reply["turns"]],[p,q])
        self.assertEqual(self.a.app.snapshot(),before)
        self.assertEqual(len(self.requests),2)
        with self.assertRaises((Denied,ValueError)):self.a.dispatch("test","conversationRead",dict(project=project,anchor=q))
        with self.assertRaises(ValueError):self.a.app.conversation_read(project,q)
        with self.assertRaises((Denied,ValueError)):self.a.dispatch("personal","conversationRead",dict(project=self.a.app.project("other"),anchor=q))
        self.a.app.decide(p,"revoke")
        with self.assertRaises(ValueError):self.a.dispatch("personal","conversationRead",dict(project=project,anchor=q))
        self.assertEqual(len(self.requests),2)

    def test_chat_receipts_role_and_shape_are_bound_before_registration(self):
        _,_,_,submit=self.import_permissions()
        original=submit("personal")
        self.a.app.run(original)
        ref=self.chat_ref(original)
        before=set(self.queue_page())
        for refs in ([],[ref,ref],[ref]*5,[dict(ref,hash="e"*64)],[dict(ref,input_hash="f"*64)],
                     [dict(ref,role="personal")],[dict(ref,task=uuid4().hex)]):
            with self.subTest(refs=refs),self.assertRaises((ValueError,Denied)):
                submit("personal",chat_receipts=refs)
        with self.assertRaises(Denied):
            submit("test",chat_receipts=[ref])
        with self.assertRaises(Denied):
            submit("personal","load",chat_receipts=[ref])
        with self.assertRaises(ValueError):
            submit("personal",project=self.a.app.project("other"),chat_receipts=[ref])
        self.assertEqual(before,set(self.queue_page()))
        self.assertEqual(len(self.requests),1)

    def test_chat_receipts_same_role_follows_review_and_accepted_but_never_passes_ids_to_engine(self):
        _,_,_,submit=self.import_permissions()
        for role in ("personal","test"):
            original=submit(role)
            run=lambda task:self.a.dispatch(role,"run",dict(ident=task))
            run(original)
            ref=self.chat_ref(original)
            child=submit(role,chat_receipts=[ref])
            self.a.app.decide(original,"accept",ref["hash"])
            run(child)
            refs=[ref,self.chat_ref(child)]
            third=submit(role,chat_receipts=refs)
            self.assertEqual(submit(role,chat_receipts=refs,request=third),third)
            if role=="test":
                with self.assertRaises(Denied):
                    self.a.dispatch("personal","run",dict(ident=third))
            run(third)
            self.assertEqual(self.queue_page(role)[third]["state"],"review")
            self.assertNotIn(original,json.dumps(self.requests))
        self.assertEqual(len(self.requests),6)

    def test_chat_receipts_source_withdrawal_holds_queue_even_after_reopening(self):
        _,_,allow,submit=self.import_permissions()
        original=submit("personal")
        self.a.app.run(original)
        ref=self.chat_ref(original)
        child=submit("personal",chat_receipts=[ref])
        self.a.app.decide(original,"revoke")
        for role in (None,"personal"):
            self.assertEqual(self.queue_page(role)[child]["run_hold"],"context_changed")
        with self.assertRaisesRegex(ValueError,"追问原回答"):
            submit("personal",chat_receipts=[ref])
        with patch.object(studio_tools,"preflight",side_effect=AssertionError):
            for app in (self.a.app,Studio(self.a.instance)):
                with self.assertRaisesRegex(ValueError,"追问原回答"):
                    app.run(child)
        self.assertEqual(self.queue_page()[child]["state"],"queued")
        allow(personal=False)
        allow()
        self.assertEqual(self.queue_page("personal")[child]["run_hold"],"context_changed")
        self.assertEqual(len(self.requests),1)

    def test_chat_receipts_test_first_turn_is_not_a_personal_source(self):
        _,_,_,submit=self.import_permissions()
        original=submit("test")
        self.a.dispatch("test","run",dict(ident=original))
        row=self.queue_page("personal")[original]
        with self.assertRaises(Denied):
            submit("personal",project=row["project"],chat_receipts=[self.chat_ref(original)])

    def test_chat_receipts_withdrawal_during_preflight_and_execution(self):
        _,_,_,submit=self.import_permissions()
        for phase in ("preflight","response"):
            original=submit("personal")
            self.a.app.run(original)
            child=submit("personal",chat_receipts=[self.chat_ref(original)])
            preflight=studio_tools.preflight
            def withdraw(*args,**kw):
                result=preflight(*args,**kw)
                if gate.call_count==2:
                    self.a.app.decide(original,"revoke")
                return result
            if phase=="preflight":
                with patch.object(studio_tools,"preflight",side_effect=withdraw) as gate:
                    with self.assertRaisesRegex(ValueError,"追问原回答"):
                        self.a.app.run(child)
                self.assertEqual(len(self.requests),1)
                self.assertEqual(self.queue_page()[child]["state"],"failed")
                with self.assertRaises(ValueError):
                    self.a.app.draft(child,self.queue_page()[child]["project"])
            else:
                def revoke_at_return(path,data=None):
                    result=self.engine(path,data)
                    if path=="/api/generate":
                        self.a.app.decide(original,"revoke")
                    return result
                with patch.object(studio_tools,"api",side_effect=revoke_at_return):
                    self.a.app.run(child)
                self.assertEqual(len(self.requests),3)
                row=self.queue_page()[child]
                self.assertEqual((row["state"],row["revoked"],row["hash"]),("cancelled",1,None))
                with self.assertRaises(ValueError):
                    self.a.app.result(child,True)

    def test_chat_receipts_import_reapproval_cannot_reuse_old_conversation(self):
        _,_,allow,submit=self.import_permissions()
        original=submit("personal")
        self.a.app.run(original)
        ref=self.chat_ref(original)
        allow(personal=False)
        allow()
        with self.assertRaisesRegex(ValueError,"追问原任务"):
            submit("personal",chat_receipts=[ref])
        self.assertTrue(self.a.app.result(original,True)[1])
        self.assertEqual(len(self.requests),1)

    def test_import_grant_explicit_and_derived_permissions_are_distinct(self):
        name,pin,allow,submit=self.import_permissions()
        masked=submit("test")
        allow(test={"library/"+name.upper():"f"*64})
        self.assertNotIn(name,self.a.pins("test"))
        allow()
        with self.assertRaises(ValueError):
            self.a.app.run(masked)
        derived=submit("test")
        allow(test={name:pin})
        with self.assertRaises(ValueError):
            self.a.app.run(derived)
        explicit,second=submit("test"),submit("test","load")
        allow(personal=False,test={name:pin},own=False)
        self.a.app.run(explicit)
        allow()
        with self.assertRaises(ValueError):
            self.a.app.run(second)
        self.assertEqual(len(self.requests),1)

    def test_import_grant_changed_during_engine_call_discards_output(self):
        name,pin,allow,submit=self.import_permissions()
        pending=submit("personal")
        def change(route,data=None):
            result=self.engine(route,data)
            if route=="/api/generate":
                allow(personal=False)
                allow()
            return result
        with patch.object(studio_tools,"api",side_effect=change):
            self.a.app.run(pending)
        self.assertEqual(self.queue_page()[pending]["state"],"cancelled")
        with self.assertRaises(ValueError):
            self.a.app.result(pending,True)
        self.assertEqual(len(self.requests),1)

    def test_import_grant_withdrawal_at_final_preflight_never_sends(self):
        name,pin,allow,submit=self.import_permissions()
        pending=submit("test")
        preflight=studio_tools.preflight
        def change(spec):
            preflight(spec)
            if check.call_count==2:
                allow(own=False)
        with patch.object(studio_tools,"preflight",side_effect=change) as check:
            with self.assertRaises(ValueError):
                self.a.app.run(pending)
        self.assertEqual(self.queue_page()[pending]["state"],"failed")
        self.assertFalse(self.requests)

    def test_import_grant_old_clients_and_failed_edits_do_not_rotate_or_reopen(self):
        name,pin,allow,submit=self.import_permissions()
        pending=submit("test")
        stale=self.install("status")
        with self.assertRaises(Denied):
            self.settings(stale["models"],self_models=False)
        with patch("cognitive_os.remote_access.AccessVerifier",side_effect=ImportError),self.assertRaises(Denied):
            self.settings(stale["models"],models_revision=stale["models_revision"],self_models=False)
        self.assertEqual(stale["models_revision"],self.install("status")["models_revision"])
        self.assertNotIn("run_hold",self.queue_page()[pending])
        allow(own=False)
        allow()
        with self.assertRaises(Denied):
            self.settings(stale["models"],models_revision=stale["models_revision"],self_models=True)
        self.assertEqual(self.queue_page()[pending]["run_hold"],"original_role")

    def test_import_stale_manifest_prevents_both_writes(self):
        self.import_fixture(change="stale")

    def test_import_tag_digest_must_hash_original_manifest(self):
        self.import_fixture(change="version")

    def test_import_tampered_model_layer_cannot_produce_receipt(self):
        self.import_fixture(change="corrupt")

    def test_import_owned_engine_cannot_be_replaced_by_another_owned_process(self):
        self.import_fixture(change="pid")

    def test_import_never_follows_other_weight_or_duplicate_manifest_fields(self):
        source="d"*64
        layer=dict(size=35,digest="sha256:"+source,mediaType="application/vnd.ollama.image.model")
        name="studio-"+uuid4().hex+":latest"
        path=(self.base/"manifests/registry.ollama.ai/library").joinpath(*name.split(":"))
        path.parent.mkdir(parents=True)
        values=[json.dumps(dict(layers=layers)).encode() for layers in
                ([],[layer,layer],[dict(layer,digest="sha256:"+"b"*64)],[dict(layer,size=True)],
                 [dict(layer,size=34)],[dict(layer,mediaType="invalid")],[None])]
        values.append(b'{"layers":[],"layers":['+json.dumps(layer).encode()+b']}')
        for raw in values:
            with self.subTest(raw=raw),patch.object(studio_install,"verify_files",side_effect=AssertionError):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    studio_import._verify_weight(self.base,dict(name=name,digest=sha(raw)),source,35,lambda:None)

    def test_ambiguous_inventory_is_filtered_before_grants_and_unload(self):
        model=dict(name="original:latest",digest="a"*64,size=100)
        other=dict(name="fixture:latest",digest="b"*64,size=50)
        for shadow in (model,dict(model,digest="c"*64),dict(name=model["name"],size=9),
                       dict(model,name="registry.ollama.ai/library/ORIGINAL",size=0),
                       dict(model,remote_model="other"),dict(model,model="wrong")):
            self.catalog[:]=[model,shadow,other]
            with self.subTest(shadow=shadow), patch.object(studio_tools,"api",side_effect=AssertionError):
                report={}
                self.assertEqual([r["name"] for r in studio_tools.catalog(report=report)],[other["name"]])
                self.assertEqual(report,dict(catalog_incomplete=True))
                self.assertEqual(self.a.dispatch("personal","diagnostics",{})["models"],[])
                self.assertEqual(self.a.dispatch("personal","engineStart",{})["approved"],0)
                with self.assertRaises(ValueError):studio_tools.catalog(import_target=model["name"])
                for kind in ("text","load","unload"):
                    with self.assertRaises(ValueError):studio_tools.describe(kind,model["name"])
        self.catalog[:]=[model,other]
        self.assertEqual(self.a.dispatch("personal","engineStart",{})["approved"],1)
        self.assertEqual(studio_tools.describe("unload",model["name"])["digest"],model["digest"])
        self.assertEqual(self.requests,[])
        self.pull.assert_not_called()

    def test_owner_install_check_uses_one_raw_read_without_disclosing_hidden_rows(self):
        for name in self.models:
            pin = sha(self.pinData[name])
            qualified = " REGISTRY.OLLAMA.AI/LIBRARY/" + name.upper() + ":latest "
            hidden = dict(name="fixture-hidden", size=9, remote_host="fixture-remote",
                          digest=" SHA256:" + pin.upper() + " ")
            for rows, verdict in (([dict(name=qualified, size=0)], "name"),
                                  ([dict(hidden, name=name)], "name"),
                                  ([dict(name=name, size=2), dict(name=qualified)], "name"),
                                  ([hidden], "alias"), ([dict(hidden, digest="a"*64)], "absent"),
                                  ([hidden, dict(name=qualified)], "name"), ([], "absent")):
                with self.subTest(name=name, verdict=verdict):
                    self.catalog[:] = rows
                    reader = studio_install.ollama_adapter.request_json
                    reader.reset_mock()
                    info = studio_server._local_dispatch(self.a.app, "diagnostics", {})
                    reader.assert_called_once_with("/api/tags")
                    self.assertEqual(info["install_checks"], {**dict.fromkeys(self.models,"absent"),name:verdict})
                    self.assertEqual(info["models"], [])
                    for marker in ("fixture-hidden", "fixture-remote", pin.upper(), qualified):
                        self.assertNotIn(marker, json.dumps(info))
                    for role in ("personal", "test"):
                        self.assertNotIn("install_checks", self.a.dispatch(role, "diagnostics", {}))
                    if verdict != "absent":
                        with self.assertRaisesRegex(ValueError, "同一版本" if verdict == "alias" else "同名"):
                            self.change(name)
        self.assertNotIn("install_checks", self.a.dispatch("personal", "engineStart", {}))
        self.registry.assert_not_called()
        self.pull.assert_not_called()
        self.assertEqual(self.a.config(), self.start)
        self.assertFalse(self.requests)

    def test_weight_arriving_during_final_catalog_check_is_not_an_install(self):
        for name in self.models:
            with self.subTest(name=name):
                weight = self.blobs / ("sha256-" + sha(name.encode()))
                probes = []
                def late_weight(route):
                    probes.append(route)
                    if len(probes) == 2:
                        with weight.open("xb") as stream:
                            stream.write(name.encode())
                    return self.tags(route)
                with patch.object(studio_install.ollama_adapter, "request_json", side_effect=late_weight):
                    with self.assertRaisesRegex(ValueError, "相同权重"):
                        self.change(name)
                self.assertEqual(probes, ["/api/tags"]*2)
                self.assertEqual(weight.read_bytes(), name.encode())
                self.assertIsNone(studio_install.manifest_path(self.base, name))
        self.pull.assert_not_called()
        self.assertIsNone(ship_update.model_install_hold(self.a.instance, integrated=True))
        self.assertTrue(all(r["installation"] is None and r["current"] is None for r in self.status()))
        self.assertEqual(self.a.config(), self.start)

    def test_last_install_reservation_checks_the_local_manifest_and_weights(self):
        original = studio_install._check_available
        for i, name in enumerate(self.models):
            with self.subTest(name=name):
                seen = []
                def at_reservation(db, model):
                    original(db, model)
                    seen.append(model)
                    if len(seen) == 2:
                        if i == 0:
                            file = self.blobs / ("sha256-" + sha(model.encode()))
                        else:
                            file = self.base.joinpath("manifests-v2", "ollama.com", "library", *model.split(":"))
                            file.parent.mkdir(parents=True, exist_ok=True)
                        with file.open("xb") as stream:
                            stream.write(b"unclaimed")
                with patch.object(studio_install, "_check_available", side_effect=at_reservation):
                    with self.assertRaisesRegex(ValueError, "同名|相同权重"):
                        self.change(name)
                self.assertEqual(seen, [name, name])
        self.pull.assert_not_called()
        self.assertTrue(all(r["installation"] is None for r in self.status()))
        self.assertEqual(self.a.config(), self.start)

    def after_reservation(self, change):
        from contextlib import contextmanager

        original = self.a.db
        fired = False

        @contextmanager
        def concurrent_change():
            nonlocal fired
            with original() as db:
                yield db
                reserved = db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_model_install'").fetchone()
            if reserved and not fired:
                fired = True
                change()

        return patch.object(self.a, "db", concurrent_change)

    def test_conflict_while_committing_install_keeps_the_hold_without_pull(self):
        target = self.blobs / ("sha256-" + sha(self.model.encode()))
        def materialize():
            with target.open("xb") as stream:
                stream.write(b"unclaimed")
        with self.after_reservation(materialize):
            with self.assertRaisesRegex(studio_tools.InstallNotStarted, "未请求下载"):
                self.change(self.model)
        self.assertEqual(target.read_bytes(), b"unclaimed")
        self.assertEqual(self.a.config(), self.start)
        self.assertEqual(self.status()[0]["installation"], "unconfirmed")
        self.assertEqual(ship_update.update_hold(self.a.instance), "model_install_pending")
        with self.assertRaisesRegex(ValueError, "待核对"):
            self.change(self.models[1])
        self.pull.assert_not_called()

    def check_reservation_guard(self, change, state="unconfirmed"):
        with self.after_reservation(change):
            with self.assertRaisesRegex(studio_tools.InstallNotStarted, "未请求下载") as rejected:
                self.change(self.model)
        self.assertNotIn("internal error", str(rejected.exception))
        self.assertEqual(self.status()[0]["installation"], state)
        self.assertEqual(self.a.config(), self.start)
        self.registry.assert_called_once_with(self.model)
        self.pull.assert_not_called()

    def test_reservation_does_not_rebind_to_a_new_engine(self):
        self.check_reservation_guard(lambda: setattr(self.owned, "return_value", dict(owned=True, pid=288)))

    def test_reservation_rejects_recycled_pid(self):
        def change_process():
            self.enterContext(patch.object(self.a.control.services, "process", object()))
        self.check_reservation_guard(change_process)

    def test_engine_restarts_during_final_residency_read(self):
        def restart():
            self.owned.return_value = dict(owned=True, pid=288)
            return {}
        def arm():
            self.enterContext(patch.object(studio_tools, "resident", side_effect=restart))
            return "model_install_pending"
        def changed():
            self.enterContext(patch.object(self.a.control.runtime, "shared_hold", side_effect=arm))
        self.check_reservation_guard(changed)

    def test_reservation_rechecks_owner_revision(self):
        self.check_reservation_guard(lambda: self.enterContext(patch.object(self.a.app, "policy", return_value="new")))

    def test_reservation_rechecks_gpu_and_residency(self):
        self.check_reservation_guard(lambda: self.enterContext(patch.object(studio_tools, "resident", return_value={"other":{}})))

    def test_reservation_rechecks_unresolved_control_work(self):
        def hold():
            self.enterContext(patch.object(self.a.control.runtime, "shared_hold", return_value="unresolved_tasks"))
        self.check_reservation_guard(hold)

    def test_reservation_rechecks_disk(self):
        def low_space():
            self.enterContext(patch.object(studio_install.shutil, "disk_usage", return_value=SimpleNamespace(free=1)))
        self.check_reservation_guard(low_space)

    def test_reservation_rechecks_version_under_other_tag(self):
        version = sha(self.pinData[self.model])
        self.check_reservation_guard(lambda: self.catalog.append(dict(name="other", size=10, digest=version)))

    def test_reservation_lost_probe_cannot_leak_engine_details(self):
        def disconnect():
            self.enterContext(patch.object(studio_install.ollama_adapter, "request_json", side_effect=OSError("internal error")))
        self.check_reservation_guard(disconnect)

    def test_reservation_cannot_pull_after_closure(self):
        def close():
            with self.a.db() as db:
                db.execute("UPDATE personal_model_install SET state='closed_unapproved'")
        self.check_reservation_guard(close, "closed_unapproved")

    def test_malformed_catalog_cannot_offer_a_download_or_reuse_old_verdicts(self):
        for row in (None, {}, dict(name=" "), dict(name="fixture", model=self.model),
                    dict(name="fixture", model=None)):
            with self.subTest(row=row):
                self.catalog[:] = [row]
                info = studio_server._local_dispatch(self.a.app, "diagnostics", {})
                self.assertEqual(info["install_checks"], dict.fromkeys(self.models, "unconfirmed"))
                with self.assertRaisesRegex(ValueError, "目录不完整"):
                    self.change(self.model)
        for invalid in ({"models":[], "error":"fixture"}, {"models":None}, {}):
            with patch.object(studio_install.ollama_adapter, "request_json", return_value=invalid):
                info = studio_server._local_dispatch(self.a.app, "diagnostics", {})
                self.assertIsNone(info["models"])
                self.assertNotIn("install_checks", info)
                with self.assertRaisesRegex(ValueError, "目录不完整"):
                    self.change(self.model)
        self.registry.assert_not_called()
        self.pull.assert_not_called()
        self.assertEqual(self.a.config(), self.start)

    def test_reserved_tag_variants_are_not_ordinary_models_or_proof_of_a_grant(self):
        other = "e"*64
        for name in self.models:
            for suffix in (":latest", "@sha256:"+"b"*64, ":LATEST@sha256:"+"b"*64):
                tag = "library/"+name.upper()+suffix
                with self.subTest(name=name,suffix=suffix):
                    self.catalog[:] = [dict(name=tag, digest=other, size=9)]
                    info = studio_server._local_dispatch(self.a.app, "diagnostics", {})
                    item, = info["models"]
                    self.assertEqual(item["studio_origin"], "unverified")
                    self.assertEqual(info["install_checks"][name], "name")
                    self.assertNotIn("official_source", item)
                    self.assertIsNone(studio_profiles.profile(tag, sha(self.pinData[name])))
                    self.assertEqual(bool(studio_profiles.legacy_models([item])), name != self.model)
                    with self.assertRaisesRegex(ValueError, "同名"):
                        self.change(name)
                    for kind in ("text", "load", "embedding"):
                        with self.assertRaisesRegex(ValueError, "未核实工作台"):
                            self.a.app.check_model_origin(kind, tag, other)
                    self.a.app.check_model_origin("unload", tag, other)
        for tag in ("gemma4:26b", "gpt-oss:120b", self.model+"-custom", "other:latest"):
            self.catalog[:] = [dict(name=tag, digest=other, size=9)]
            info = studio_server._local_dispatch(self.a.app, "diagnostics", {})
            self.assertNotIn("studio_origin", info["models"][0])
            self.assertEqual(info["install_checks"], dict.fromkeys(self.models, "absent"))
            self.assertEqual(studio_profiles.legacy_models(info["models"]), info["models"])
        self.assertEqual(self.a.config(), self.start)
        self.registry.assert_not_called()
        self.pull.assert_not_called()
        self.assertFalse(self.requests)

    def test_existing_qualified_name_cannot_be_treated_as_a_free_destination(self):
        for item in (dict(name="registry.ollama.ai/library/"+self.model.upper()),
                     dict(name="unrelated", model=self.model)):
            self.catalog[:]=[item]
            with self.assertRaises(ValueError):self.change(self.model)
        self.registry.assert_not_called()
        self.pull.assert_not_called()

    def test_details_use_reported_capabilities_without_changing_queued_models(self):
        run=lambda action,**args:self.a.dispatch("personal",action,args)
        name="original:latest"
        pin="a"*64
        self.catalog.append(dict(name=name,digest=pin,size=100))
        args=dict(name=name,kind="text")
        project=run("project",title="synthetic")
        ident=run("submit",**args,project=project,request=uuid4().hex,
                  data=base64.b64encode(b"synthetic").decode(),source="fixture",license_note="fixture",
                  minimum=4096,pin=pin)
        queued=self.a.task_spec("personal",ident)["model"]
        self.assertNotIn("capabilities",queued)
        meta=dict(capabilities=["vision","tools","completion","embedding","vision"],license="fixture")
        def engine(path,data=None):
            return meta if path=="/api/show" else self.engine(path,data)
        with patch.object(studio_tools,"api",side_effect=engine):
            expected=dict(queued,capabilities=["completion","embedding","vision"])
            self.assertEqual(run("describe",**args),expected)
            self.assertEqual(studio_server._local_dispatch(self.a.app,"describe",args),expected)
            self.assertEqual(studio_tools.describe("text",name),queued)
            self.assertFalse(self.requests)
            self.assertEqual(self.a.task_spec("personal",ident)["model"],queued)
            run("run",ident=ident)
            self.assertEqual(len(self.requests),1)
            meta["capabilities"]=["embedding"]
            self.assertEqual(run("describe",**args)["capabilities"],["embedding"])
            for kind in ("text","load"):
                with self.assertRaises(ValueError):studio_tools.describe(kind,name)
            self.assertEqual(studio_tools.describe("unload",name),queued)
            self.assertEqual(studio_tools.describe("embedding",name),queued)
            for invalid in (dict(capabilities=["completion",1]),dict(capabilities=["vision"]),
                            dict(capabilities=["completion"],remote_host="unusable.invalid")):
                meta.clear()
                meta.update(invalid)
                with self.assertRaises(ValueError):run("describe",**args)
        self.assertEqual(self.a.config(),self.start)
        self.assertFalse(self.pull.called)

    def test_details_deny_swaps_and_unverified_install_before_show(self):
        name="original:latest"
        self.catalog.append(dict(name=name,digest="e"*64,size=100))
        self.download(self.model)  # synthetic files only, never granted
        with patch.object(studio_tools,"api",side_effect=AssertionError("unexpected model query")) as api:
            for role in ("test","personal"):
                with self.assertRaises(Denied):
                    self.a.dispatch(role,"describe",dict(name=name,kind="text"))
            for kind in ("text","load","unload","embedding"):
                with self.assertRaisesRegex(ValueError,"未核实工作台安装"):
                    studio_server._local_dispatch(self.a.app,"describe",dict(name=self.model,kind=kind))
            with self.assertRaisesRegex(ValueError,"模型详情参数不符"):
                studio_server._local_dispatch(self.a.app,"describe",dict(name=self.model,kind="inspect"))
            api.assert_not_called()
        self.assertFalse(self.pull.called)

    def test_details_require_the_selected_digest_before_reading_metadata(self):
        from tests.test_studio_recovery import local_api
        name="original:latest"
        self.catalog.append(dict(name=name,digest="a"*64,size=100))
        local=lambda q:studio_server._local_dispatch(self.a.app,"describe",q)
        remote=lambda q:self.a.dispatch("personal","describe",q)
        with patch.object(studio_tools,"api",side_effect=AssertionError("unexpected model query")) as api:
            for read in (local,remote):
                for kind in ("text","load","unload","embedding"):
                    with self.assertRaisesRegex(ValueError,"模型目录有变"):
                        read(dict(kind=kind,name=name,pin="b"*64))
                for bad in (None,False,["a"*64],""):
                    with self.assertRaises((Denied,ValueError)):
                        read(dict(kind="text",name=name,pin=bad))
            for extras in (dict(approval_version="1"*64),dict(pin="a"*64,lora="")):
                with self.assertRaises(Denied):
                    remote(dict(kind="text",name=name,**extras))
            with local_api(self.a.app) as post:
                self.assertEqual(post("describe",400,kind="text",name=name,pin="b"*64),
                                 {"error":"模型目录有变，请刷新设备后重新选择模型。"})
            api.assert_not_called()
        for read in (local,remote):
            for extra in ({},{"pin":"a"*64}):
                self.assertEqual(read(dict(kind="text",name=name,**extra))["digest"],"a"*64)
        self.assertFalse(self.pull.called)

    def test_details_refuse_reapproved_weights_on_old_page_and_during_read(self):
        call=lambda action,**args:self.a.dispatch("personal",action,args)
        self.change(self.model)
        digest=self.status()[0]["current"]
        version=lambda:call("diagnostics")["models"][0]["approval_version"]
        query=dict(kind="text",name=self.model,pin=digest,approval_version=version())
        self.assertEqual(call("describe",**query)["digest"],digest)
        changed=False
        def renew(path,data=None):
            nonlocal changed
            if path=="/api/show" and not changed:
                changed=True
                self.change(self.model,False)
                stopped=self.status()[0]
                self.install("personalModelReapprove",name=self.model,pin=stopped["expected"],
                             revision=stopped["revision"],confirmed=True)
            return self.engine(path,data)
        with patch.object(studio_tools,"api",side_effect=renew),self.assertRaises(Denied):
            call("describe",**query)
        with patch.object(studio_tools,"api",side_effect=AssertionError("unexpected model query")) as api:
            with self.assertRaises(Denied):call("describe",**query)
            with self.assertRaises(Denied):call("describe",kind="text",name=self.model,pin=digest)
            api.assert_not_called()
        latest=version()
        self.assertNotEqual(latest,query["approval_version"])
        self.assertEqual(call("describe",**dict(query,approval_version=latest))["digest"],digest)
        self.assertEqual(self.pull.call_count,1)
        self.assertFalse(self.requests)

    def test_details_discard_report_when_version_changes_during_read(self):
        name="original:latest"
        self.catalog.append(dict(name=name,digest="a"*64,size=100))
        def swap(path,data=None):
            if path=="/api/show":
                self.catalog[0]=dict(name=name,digest="c"*64,size=100)
            return self.engine(path,data)
        with patch.object(studio_tools,"api",side_effect=swap),self.assertRaisesRegex(ValueError,"模型目录有变"):
            self.a.dispatch("personal","describe",dict(kind="text",name=name))
        self.assertFalse(self.requests)
        self.assertFalse(self.pull.called)

    def test_registration_reads_only_selected_version_and_discards_late_metadata(self):
        app = self.a.app
        name, pin = "original:latest", "a"*64
        project = app.project("synthetic")
        self.catalog.append(dict(name=name, digest=pin, size=100))
        for kind in ("text", "load", "embedding", "unload"):
            with self.subTest(kind=kind):
                ident = uuid4().hex
                def submit():
                    return app.submit(project, ident, kind, b"fixture" if kind=="text" else b"",
                                      name, 4096, "fixture", "terms", pin)
                seen = []
                def info(path, data=None):
                    seen.append(path)
                    if path == swap:
                        self.catalog[0]["digest"] = "b"*64
                    if path == "/api/show":
                        return dict(capabilities=["completion","embedding"], license="fixture")
                    return self.engine(path, data)
                with patch.object(studio_tools, "api", side_effect=info):
                    for swap in ("before", "/api/show", "/api/version"):
                        self.catalog[0]["digest"] = "b"*64 if swap=="before" else pin
                        with self.assertRaisesRegex(ValueError, "模型目录有变"):
                            submit()
                        if swap=="before":
                            self.assertFalse(seen)
                        self.assertNotIn(ident, self.queue_page())
                    swap = None
                    self.catalog[0]["digest"] = pin
                    self.assertEqual(submit(), ident)
                    queued = self.queue_page()[ident]
                    swap = "/api/show"
                    with self.assertRaisesRegex(ValueError, "核对原任务"):
                        submit()
                    self.assertEqual(self.queue_page()[ident], queued)
                    swap = None
                    self.catalog[0]["digest"] = pin
                    self.assertEqual(submit(), ident)
                    self.assertEqual(self.queue_page()[ident], queued)
        self.assertEqual(len(self.queue_page()), 4)
        self.assertFalse(self.requests)
        self.assertFalse(self.pull.called)

    def test_model_swap_during_last_read_never_reaches_generation(self):
        app = self.a.app
        name, pin = "original:latest", "a"*64
        project = app.project("synthetic")
        for kind, phase in (("load", "gpu"), ("load", "runner"), ("text", "runner")):
            with self.subTest(kind=kind, phase=phase):
                self.catalog[:] = [dict(name=name, digest=pin, size=100)]
                ident = app.submit(project, uuid4().hex, kind, b"" if kind == "load" else b"fixture",
                                   name, 4096, "fixture", "terms", pin=pin)
                def read(stage, value):
                    if stage == phase and app.gpu_busy():
                        self.catalog[0]["digest"] = "b"*64
                    return value
                with patch.object(studio_tools.inventory, "probe_nvidia", side_effect=lambda: read("gpu", self.gpu)), \
                     patch.object(studio_tools, "resident", side_effect=lambda: read("runner", {})):
                    with self.assertRaises(ValueError):
                        app.run(ident)
                self.assertNotEqual(self.catalog[0]["digest"], pin)
                self.assertFalse(self.requests)
                self.assertEqual(self.queue_page()[ident]["state"], "failed")
                self.assertFalse(app.gpu_busy())

    def test_unload_rechecks_catalog_after_final_runner_query(self):
        name = self.model
        self.change(name)
        pin = self.status()[0]["current"]
        app = self.a.app
        ident = app.submit(app.project("synthetic"),uuid4().hex,"unload",b"",name,pin=pin)
        reads = []
        def resident():
            reads.append(name)
            if len(reads) == 2:
                self.catalog[0]["digest"] = "b"*64
            return {name: dict(digest=pin,bytes=1)}
        with patch.object(studio_tools,"resident",side_effect=resident):
            with self.assertRaisesRegex(ValueError,"目录有变"):
                app.run(ident)
        self.assertEqual(len(reads),2)
        self.assertFalse(self.requests)
        self.assertEqual(self.queue_page()[ident]["state"],"failed")

    def test_original_personal_account_only_and_text_task(self):
        run=lambda action,**args:self.a.dispatch("personal",action,args)
        project=run("project",title="synthetic")
        for name in self.models:
            self.change(name)
            self.assertEqual(self.a.pins("test"),self.original["test"])
            self.assertEqual(self.a.pins("personal")["original:latest"],"a"*64)
            self.assertEqual(self.a.dispatch("test","diagnostics",{})["models"],[])
            info=run("diagnostics")
            model=next(m for m in info["models"] if m["name"]==name)
            self.assertIn(name,model["official_source"])
            preset=studio_profiles.LOCAL_TEXT[name]
            self.assertEqual(model["official_minimum"],preset.minimum)
            self.assertIn(preset.license_name, model["official_license"])
            record=next(r for r in self.status() if r["name"]==name)
            self.assertEqual(record["license_name"],preset.license_name)
            self.assertEqual(record["suggested_free_mib"],preset.minimum)
            request=dict(project=project,kind="text",data=base64.b64encode(b"example").decode(),name=name,
                minimum=preset.minimum,source=model["official_source"],license_note=model["official_license"],pin=model["digest"])
            ident=run("submit",request=uuid4().hex,**request)
            self.gpu["devices"][0]["memory_free_mib"]=1024
            with self.assertRaises(studio_tools.ResourceUnavailable):run("run",ident=ident)
            self.gpu["devices"][0]["memory_free_mib"]=23000
            run("run",ident=ident)
            self.assertEqual(self.requests[-1]["think"],preset.think)
            self.assertEqual(self.requests[-1]["keep_alive"],0)
            self.assertEqual(base64.b64decode(run("result",ident=ident,preview=True)["data"]).decode(),"合成回答")
            waiting=run("submit",request=uuid4().hex,**request)
            self.change(name,False)
            with self.assertRaises(Denied):run("run",ident=waiting)
            with self.assertRaises(ValueError):self.change(name)
        self.assertEqual(self.a.config(),self.start)
        self.assertEqual(self.pull.call_count,len(self.models))
        self.assertEqual(len(self.requests),len(self.models))

    def test_replaced_personal_grant_after_reply_does_not_release_old_answer(self):
        self.change(self.model)
        run = lambda action, **args: self.a.dispatch("personal", action, args)
        project = run("project", title="synthetic")
        spec = dict(project=project, kind="text", data=base64.b64encode(b"example").decode(),
                    name=self.model, minimum=20480, source="fixture", license_note="fixture",
                    pin=self.status()[0]["current"])
        first = run("submit", request=uuid4().hex, **spec)
        def replace(path, data=None):
            response = self.engine(path, data)
            if path == "/api/generate":
                with self.a.db() as db:
                    db.execute("UPDATE personal_model_grants SET revision=? WHERE name=?", (uuid4().hex,self.model))
            return response
        with patch.object(studio_tools, "api", side_effect=replace):
            run("run", ident=first)
        self.assertFalse(self.a.app.gpu_busy())
        with self.a.app.transaction(False) as db:
            row = db.execute("SELECT state,revoked,output,hash FROM tasks WHERE id=?", (first,)).fetchone()
            self.assertEqual(tuple(row), ("cancelled", 1, None, None))
        with self.assertRaises(ValueError):
            self.a.app.result(first, True)
        with self.assertRaises(ValueError):
            self.a.app.run(first)
        self.assertEqual(len(self.requests), 1)
        fresh = run("submit", request=uuid4().hex, **spec)
        run("run", ident=fresh)
        self.assertEqual(self.a.app.result(fresh, True)[1], "合成回答".encode())
        self.assertEqual(len(self.requests), 2)

    def test_existing_tags_and_older_blobs_never_adopted(self):
        self.download(self.model)
        with self.assertRaises(ValueError):self.change(self.model)
        self.registry.assert_not_called()
        name=self.models[1]
        (self.blobs/("sha256-"+sha(name.encode()))).write_bytes(name.encode())
        with self.assertRaises(ValueError):self.change(name)
        self.assertEqual(self.a.config(),self.start)
        self.pull.assert_not_called()
        self.assertFalse(self.requests)

    def test_alias_of_expected_manifest_stops_before_registry_or_new_grant(self):
        for name in self.models:
            pin = sha(self.pinData[name])
            for digest in (pin, "sha256:"+pin.upper()):
                with self.subTest(name=name, digest=digest):
                    self.catalog[:] = [dict(name="fixture-alias:latest",digest=digest,size=1)]
                    with self.assertRaisesRegex(ValueError,"同一版本"):
                        self.change(name)
        self.registry.assert_not_called()
        self.pull.assert_not_called()
        self.assertEqual(self.a.config(),self.start)
        self.assertTrue(all(not row["installation"] for row in self.status()))
        self.assertFalse(self.requests)

    def test_alias_appearing_during_manifest_check_stops_before_pull(self):
        def appear(name):
            self.catalog.append(dict(name="alias:latest",digest=sha(self.pinData[name]),size=1))
            return self.pinData[name]
        self.registry.side_effect = appear
        with self.assertRaisesRegex(ValueError,"同一版本"):
            self.change(self.model)
        self.registry.assert_called_once_with(self.model)
        self.pull.assert_not_called()
        self.assertEqual(self.a.config(),self.start)
        self.assertIsNone(self.status()[0]["installation"])
        # A different version under a different name remains independent.
        self.registry.side_effect = self.pinData.__getitem__
        self.change(self.models[1])
        self.pull.assert_called_once_with(self.models[1])

    def test_conflicts_and_scope_are_rejected_without_download(self):
        for role in ("personal","test"):
            for operation in ("personalModelStatus","personalModel","personalModelClose","personalModelReapprove","personalModelEnqueue","personalModelQueueStatus","personalModelQueueCancel","personalModelQueueResume","personalModelQueueRetryClean","personalModelDiscardNamed","personalModelDiscardCheck","personalModelDiscardEmptyOrphans"):
                with self.assertRaises(Denied):self.a.dispatch(role,"remoteOwner",dict(operation=operation))
        with self.assertRaises(Denied):
            self.install("personalModel",name=self.model,pin="a"*64,approve=True)
        with self.assertRaises(Denied):
            self.install("personalModel",name=self.model,pin=sha(self.pinData[self.model]),approve=1)
        self.owned.return_value={"owned":False}
        with self.assertRaises(ValueError):self.change(self.model)
        self.owned.return_value={"owned":True,"pid":42}
        with patch.object(self.a.app,"policy",side_effect=ValueError):
            with self.assertRaises(ValueError):self.change(self.model)
        self.registry.side_effect=lambda n:b"replaced"
        with self.assertRaises(ValueError):self.change(self.model)
        self.pull.assert_not_called()
        self.assertEqual(self.a.config(),self.start)

    def test_unconfirmed_transfer_is_not_replayed_after_recheck(self):
        self.pull.side_effect=TimeoutError
        for _ in range(2):
            with self.assertRaises(ValueError) as error:self.change(self.model)
            self.assertNotIsInstance(error.exception, studio_tools.InstallNotStarted)
        self.assertEqual(self.pull.call_count,1)
        self.assertEqual(self.registry.call_count,1)
        self.assertEqual(self.status()[0]["installation"],"unconfirmed")
        self.assertEqual(self.a.config(),self.start)

    def test_unconfirmed_probe_blocks_closure_and_another_launch(self):
        from cognitive_os.services import ServiceManager
        self.pull.side_effect=TimeoutError
        with self.assertRaises(ValueError):self.change(self.model)
        control=self.a.control
        self.owned.side_effect=lambda *a,**k:ServiceManager.status(control.services,*a,**k)
        def close():
            self.install("personalModelClose",name=self.model,pin=sha(self.pinData[self.model]),confirmed=True)
        with patch("cognitive_os.services.socket.create_connection") as connect, \
             patch.object(control.services,"stop") as stop, patch("subprocess.Popen") as start:
            with control.action_lock:
                self.assertEqual(self.status()[0]["engine_check"],"busy")
            connect.assert_not_called()
            connect.side_effect=ConnectionRefusedError
            self.assertEqual(self.status()[0]["engine_check"],"stopped")
            for error in (TimeoutError,PermissionError,ConnectionResetError,OSError):
                connect.side_effect=error
                self.assertEqual(self.status()[0]["engine_check"],"unknown")
                self.assertIsNone(control.services.status()["port_busy"])
                self.assertFalse(self.a.engine_readiness(None,{})["can_start"])
                with self.assertRaisesRegex(ValueError,"cannot verify"):control.services.start()
                with self.assertRaisesRegex(ValueError,"未确认"):close()
                self.assertEqual(control.runtime.shared_hold(),"model_install_pending")
            connect.side_effect=None
            self.assertEqual(self.status()[0]["engine_check"],"occupied")
            with self.assertRaises(ValueError):close()
            connect.side_effect=ConnectionRefusedError
            close()
            self.assertIsNone(control.runtime.shared_hold())
            self.assertNotIn("engine_check",self.status()[0])
            stop.assert_not_called()
            start.assert_not_called()
        self.assertEqual(self.pull.call_count,1)
        self.assertEqual(self.a.config(),self.start)

    def test_interrupted_other_install_reports_hold_without_changing_the_question(self):
        self.model="gpt-oss:20b"
        ident=self.queued_text()
        before=self.queue_page()[ident]
        other=next(name for name in self.models if name!=self.model)
        def snapshot(role):
            if role:return self.a.dispatch(role,"snapshot",{})
            return studio_server._local_dispatch(self.a.app,"snapshot",{})
        during=[]
        def interrupted(name):
            during.append(snapshot(None).get("install_hold"))
            raise TimeoutError
        self.pull.side_effect=interrupted
        with self.assertRaises(ValueError):self.change(other)
        self.pull.assert_called_with(other)
        self.assertEqual(during,["model_install_pending"])
        with patch.object(self.a,"_install_engine_state",side_effect=AssertionError("no engine probe")):
            for role in (None,"personal"):
                snap=snapshot(role)
                self.assertEqual(snap["install_hold"],"model_install_pending")
                self.assertNotIn(other,str(snap))
            self.assertNotIn("install_hold",snapshot("test"))
        with patch.object(studio_tools,"diagnostics",return_value=dict(models=[],gpu=self.gpu,loaded={})):
            for response in (self.a.dispatch("personal","diagnostics",{}),
                             studio_server._local_dispatch(self.a.app,"diagnostics",{}),
                             self.a.dispatch("personal","engineSetupStatus",{})):
                self.assertEqual(response["install_hold"],"model_install_pending")
                self.assertNotIn(other,str(response))
            self.assertNotIn("install_hold",self.a.dispatch("test","diagnostics",{}))
        self.assertEqual(self.queue_page()[ident],before)
        self.assertFalse(self.requests)
        running=self.owned.return_value
        self.owned.return_value=dict(state="stopped",owned=False,pid=None,port_busy=False)
        self.install("personalModelClose",name=other,pin=sha(self.pinData[other]),confirmed=True)
        self.owned.return_value=running
        for role in (None,"personal","test"):
            self.assertNotIn("install_hold",snapshot(role))
        self.assertNotIn(other,self.a.pins("personal"))
        self.assertEqual(self.queue_page()[ident],before)
        self.assertFalse(self.requests)
        studio_server._local_dispatch(self.a.app,"run",dict(ident=ident))
        self.assertEqual(self.a.app.result(ident,True)[1],"合成回答".encode())
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.pull.call_count,2)

    def test_pending_install_defers_idle_and_both_gpu_queues_not_revocation(self):
        from cognitive_os.dashboard_actions import enqueue_chat
        ident=self.queued_text()
        control=self.a.control
        worker=control.worker
        runtime=control.runtime
        job=enqueue_chat(worker.queue.instance,worker.queue,"original:latest","synthetic",defer_validation=True)
        self.pull.side_effect=TimeoutError
        with self.assertRaises(ValueError):self.change(self.models[1])
        runtime.automatic=True
        with patch.object(runtime,"schedule") as later, patch.object(control.services,"stop") as stop, \
             patch("cognitive_os.demand_runtime.request_json") as resident:
            runtime.idle_check()
            later.assert_called_once()
            resident.assert_not_called()
            stop.assert_not_called()
            with control.action_lock:
                worker.approved.add(job)
                self.assertIsNone(worker.claim_next(manual=True))
                self.assertIsNone(worker.claim_next())
                self.assertIn(job,worker.approved)
            self.assertEqual(worker.queue.jobs()[0]["state"],"pending")
            with self.assertRaisesRegex(ValueError,"本次未执行"):
                studio_server._local_dispatch(self.a.app,"run",dict(ident=ident))
            self.assertEqual(self.queue_page()[ident]["state"],"queued")
            self.change(self.model,False)
            self.assertNotIn(self.model,self.a.pins("personal"))
            self.assertEqual(runtime.shared_hold(),"model_install_pending")
            with patch.object(runtime,"studio_busy",return_value=True):
                self.assertEqual(runtime.shared_hold(),"unresolved_tasks")
            with self.a.db() as db:
                db.execute("INSERT INTO personal_model_install VALUES('old:other','invalid')")
            self.assertEqual(runtime.shared_hold(),"state_unavailable")
            self.assertEqual(self.a.dispatch("personal","snapshot",{})["install_hold"],"state_unavailable")
            self.assertNotIn("install_hold",self.a.dispatch("test","snapshot",{}))
            self.assertEqual(self.requests,[])

    def test_worker_keeps_image_pending_and_cannot_substitute_for_cpu_job(self):
        worker=self.a.control.worker
        cpu=dict(project="local_report",id="stable",state="pending")
        image=dict(project="sd_sample",id="blocked",state="pending")
        with self.a.control.action_lock, patch.object(worker.queue,"jobs",return_value=[cpu,image]) as jobs, \
             patch.object(worker.queue,"claim",return_value=None) as claim, \
             patch.object(worker.runtime,"shared_busy",return_value=True):
            self.assertIsNone(worker.claim_next(manual=True))
            claim.assert_called_once_with(cpu["id"])
            jobs.return_value=[image]
            worker.approved.add(image["id"])
            self.assertIsNone(worker.claim_next(manual=True))
            self.assertIsNone(worker.claim_next())
            claim.assert_called_once()
            self.assertIn(image["id"],worker.approved)

    def test_old_unlisted_attempt_does_not_leak_its_name(self):
        with self.a.db() as db:
            db.execute("CREATE TABLE personal_model_install(name TEXT PRIMARY KEY,state TEXT)")
            db.execute("INSERT INTO personal_model_install VALUES('removed:synthetic','unconfirmed')")
        rows=self.status()
        self.assertTrue(all(row["other_pending"] for row in rows))
        self.assertNotIn("removed:synthetic",str(rows))
        self.assertEqual(self.a.control.runtime.shared_hold(),"model_install_pending")
        with self.assertRaisesRegex(ValueError,"待核对"):self.change(self.model)
        self.registry.assert_not_called()
        self.pull.assert_not_called()

    def test_transfer_blocks_switch_even_without_live_listener(self):
        def during(name):
            self.assertEqual(ship_update.task_hold(self.a.instance),"model_install_pending")
            self.assertEqual(ship_update.update_hold(self.a.instance),"model_install_pending")
            self.assertEqual(self.a.dispatch("personal","updateStatus",{})["restart_hold"],"model_install_pending")
            self.download(name)
        self.pull.side_effect=during
        self.change(self.model)
        self.assertEqual(self.status()[0]["installation"],"verified")
        self.assertIsNone(ship_update.update_hold(self.a.instance))

    def test_interrupted_download_requires_explicit_stopped_owner_closure(self):
        def lost_response(name):
            self.download(name)
            raise TimeoutError
        self.pull.side_effect=lost_response
        with self.assertRaises(ValueError):self.change(self.model)
        other=self.models[1]
        with self.assertRaisesRegex(ValueError,"待核对"):self.change(other)
        self.assertEqual(self.registry.call_count,1)
        params=dict(name=self.model,pin=sha(self.pinData[self.model]),confirmed=True)
        def close(**extra):
            self.install("personalModelClose",**(params|extra))
        stopped=dict(state="stopped",owned=False,pid=None,port_busy=False)
        running=self.owned.return_value
        for status in (running,stopped|dict(owned=True),stopped|dict(port_busy=True),
                       stopped|dict(state="external"),stopped|dict(pid=1),{}):
            self.owned.return_value=status
            with self.assertRaises(ValueError):close()
        self.owned.return_value=stopped
        for change in (dict(confirmed=1),dict(confirmed=False),dict(pin="a"*64),
                       dict(name=other,pin=sha(self.pinData[other]))):
            with self.assertRaises(Denied):close(**change)
        with patch.object(studio_install,"supported",return_value=False),self.assertRaises(Denied):close()
        self.assertEqual(ship_update.update_hold(self.a.instance),"model_install_pending")
        close()
        self.assertIsNone(ship_update.update_hold(self.a.instance))
        self.assertEqual(self.status()[0]["installation"],"closed_unapproved")
        with self.assertRaises(Denied):close()
        with self.a.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE status='closed_unapproved'").fetchone()[0],1)
        self.owned.return_value=running
        with self.assertRaisesRegex(ValueError,"已有下载记录"):self.change(self.model)
        self.assertEqual(self.a.config(),self.start)
        self.assertEqual((self.blobs/("sha256-"+sha(self.model.encode()))).read_bytes(),self.model.encode())
        self.assertEqual(self.pull.call_count,1)
        self.assertFalse(self.requests)
        self.pull.side_effect=self.download
        self.change(other)
        self.assertEqual(self.status()[1]["installation"],"verified")
        self.assertIsNone(self.status()[0]["current"])

    def test_management_busy_is_not_a_delayed_approval(self):
        busy,done=Event(),Event()
        def hold():
            with self.a.management:
                busy.set()
                done.wait(5)
        worker=Thread(target=hold)
        worker.start()
        try:
            self.assertTrue(busy.wait(3))
            with self.assertRaisesRegex(ValueError,"未排队"):self.change(self.model)
            with self.assertRaisesRegex(ValueError,"未排队"):
                self.install("personalModelClose",name=self.model,pin=sha(self.pinData[self.model]),confirmed=True)
            self.assertIsNone(self.status()[0]["installation"])
        finally:
            done.set()
            worker.join(5)
        self.pull.assert_not_called()
        self.registry.assert_not_called()

    def settings(self, models, **extra):
        return self.install("enable",host="fixture.example.invalid",hours=1,team="fixture",
                            audience="a"*64,protected_transport=True,resume=False,models=models,**extra)

    def test_old_owner_page_cannot_drop_grant_or_restore_revoked_grant(self):
        stale=self.install("status")
        self.change(self.model)
        granted=self.install("status")
        self.assertNotEqual(stale["models_revision"],granted["models_revision"])
        with patch.object(self.a,"start_listener") as start,patch.object(self.a,"invalidate") as invalidate,\
                patch("cognitive_os.remote_access.AccessVerifier") as verifier:
            for extra in ({},{"models_revision":stale["models_revision"]}):
                with self.assertRaisesRegex(Denied,"permissions changed"):
                    self.settings(stale["models"],**extra)
            self.assertEqual(self.a.config()[2],granted["models"])
            self.change(self.model,False)
            with self.assertRaisesRegex(Denied,"permissions changed"):
                self.settings(granted["models"],models_revision=granted["models_revision"])
            self.assertEqual(self.a.config(),self.start)
            verifier.assert_not_called()
            invalidate.assert_not_called()
            start.assert_not_called()

    def test_settings_do_not_adopt_alias_digest_or_mirror_a_grant(self):
        self.change(self.model)
        status=self.install("status")
        self.assertEqual(status["managed_models"][self.model],sha(self.pinData[self.model]))
        personal=status["models"]["personal"]
        with patch.object(self.a,"start_listener") as start,patch("cognitive_os.remote_access.AccessVerifier") as verifier:
            for role,name,value in (("test",self.model,personal[self.model]),
                                    ("personal",self.model,"a"*64),
                                    ("personal",self.models[1],"b"*64),
                                    ("test","library/"+self.models[1].upper(),"c"*64),
                                    ("personal",self.model+":latest","d"*64),
                                    ("test",self.model+"@sha256:"+"b"*64,"c"*64),
                                    ("personal","alias",personal[self.model].upper().removeprefix("SHA256:")),
                                    ("test","alias","sha256:"+sha(self.pinData[self.models[1]]))):
                altered=deepcopy(status["models"])
                altered[role][name]=value
                with self.assertRaisesRegex(Denied,"verified local install"):
                    self.settings(altered,models_revision=status["models_revision"])
            self.assertEqual(self.a.config()[2],status["models"])
            start.assert_not_called()
            verifier.assert_not_called()
        self.assertEqual(self.pull.call_count,1)

    def test_current_ordinary_edit_preserves_existing_models_and_legacy_readback(self):
        with self.a.db() as db:
            db.execute("INSERT INTO accounts VALUES('fixture',x'00',x'00',3000000000,1,'personal','email:fixture@example.invalid')")
        self.change(self.model)
        page=self.install("status")
        pins=deepcopy(page["models"])
        pins["personal"]["other:latest"]="e"*64
        with patch.object(self.a,"start_listener"),patch("cognitive_os.remote_access.AccessVerifier"):
            updated=self.settings(pins,models_revision=page["models_revision"])
            self.assertEqual(updated["models"],pins)
            self.assertEqual(self.settings(pins)["models"],pins)
            with self.assertRaisesRegex(Denied,"permissions changed"):
                self.settings(page["models"],models_revision=page["models_revision"])
            self.assertEqual(self.a.config()[2],pins)
            del pins["personal"][self.model]
            revoked=self.settings(pins,models_revision=updated["models_revision"])
            self.assertEqual(revoked["models"],pins)
            self.assertEqual(self.status()[0]["installation"],"verified")
            self.assertIsNone(self.status()[0]["current"])
        self.assertEqual(self.pull.call_count,1)

    def test_first_test_never_zeros_prior_pins(self):
        with patch.object(self.a,"start_listener") as start, self.assertRaisesRegex(Denied,"permissions changed"):
            self.install("firstTest",host="fixture.example.invalid",hours=1,team="fixture",audience="a"*64,
                         protected_transport=True,password="synthetic-fixture-only",identity="email:fixture@example.invalid")
        start.assert_not_called()
        self.assertEqual(self.a.config(),self.start)
        self.assertEqual(self.install("status")["accounts"],[])

    def local_model(self):
        return studio_server._local_dispatch(self.a.app,"diagnostics",{})["models"][0]

    def queued_text(self):
        app = self.a.app
        self.change(self.model)
        row = self.local_model()
        return app.submit(app.project("synthetic"), uuid4().hex, "text", b"synthetic",
                          name=self.model, pin=row["digest"], source=row["official_source"],
                          license_note=row["official_license"], minimum=row["official_minimum"])

    def reference_example(self):
        self.model = "gpt-oss:20b"
        app = self.a.app
        first = self.queued_text()
        app.run(first)
        row = self.queue_page()[first]
        spec = json.loads(row["spec"])
        return dict(request=uuid4().hex, project=row["project"], kind="text", raw=b"follow",
                    answer_reference=dict(task=first, hash=row["hash"]),
                    **{k:spec[k] for k in ("name","minimum","pin","source","license_note")})

    def test_pending_quote_rechecks_accepted_parent_after_device_probe(self):
        args = self.reference_example()
        app, ref = self.a.app, args["answer_reference"]
        app.decide(ref["task"], "accept", ref["hash"])
        child = app.submit(**args)
        def probe():
            if app.gpu_busy():
                with app.transaction() as db:
                    db.execute("UPDATE tasks SET output=? WHERE id=?", (b"other",ref["task"]))
            return self.gpu
        with patch.object(studio_tools.inventory, "probe_nvidia", side_effect=probe):
            with self.assertRaises(ValueError):
                app.run(child)
        self.assertEqual(len(self.requests),1)
        self.assertFalse(app.gpu_busy())
        self.assertEqual(self.queue_page()[child]["state"], "failed")

    def test_personal_late_digest_switch_low_vram_and_revocation_never_send(self):
        run=lambda action,**args:self.a.dispatch("personal",action,args)
        project=run("project",title="synthetic")
        self.change(self.model)
        row=run("diagnostics")["models"][0]
        for mode in ("memory","version","slow_probe","resident","revoked"):
            key=run("submit",project=project,request=uuid4().hex,kind="text",name=self.model,
                    data=base64.b64encode(b"draft").decode(),minimum=row["official_minimum"],
                    source=row["official_source"],license_note=row["official_license"],pin=row["digest"])
            def meta(path,data=None):
                if path=="/api/show" and mode=="version" and self.a.app.gpu_busy():
                    self.catalog[0]["digest"]="d"*64
                return self.engine(path,data)
            def probe():
                if self.a.app.gpu_busy():
                    if mode=="memory":return dict(status="ok",devices=[{"memory_free_mib":1}])
                    if mode=="slow_probe":self.catalog[0]["digest"]="e"*64
                    if mode=="revoked":self.change(self.model,False)
                return self.gpu
            def live():
                if mode=="resident" and self.a.app.gpu_busy():
                    return {self.model:dict(digest="c"*64,bytes=8)}
                return {}
            with self.subTest(mode=mode),patch.object(studio_tools,"api",side_effect=meta), \
                    patch.object(studio_tools,"resident",side_effect=live), \
                    patch.object(studio_tools.inventory,"probe_nvidia",side_effect=probe):
                with self.assertRaises((Denied,ValueError)) as failed:
                    run("run",ident=key)
                self.assertNotIsInstance(failed.exception,studio_tools.ResourceUnavailable)
            self.catalog[0]["digest"]=row["digest"]
            app=Studio(self.a.instance)
            self.assertEqual(app.draft(key, project),"draft")
            self.assertFalse(app.gpu_busy())
            event=next(e for e in app.snapshot()["events"] if e["task"]==key)
            self.assertEqual(event["action"],"failed")
            self.assertIn("未发送问题",event["note"])
            with self.assertRaises(ValueError):app.run(key)
            self.assertFalse(self.requests)

    def test_answer_reference_survives_reopen_without_duplicating_the_parent(self):
        args = self.reference_example()
        app, ref = self.a.app, args["answer_reference"]
        with self.assertRaises(ValueError): app.submit(**args)
        app.decide(ref["task"], "accept", ref["hash"])
        child = app.submit(**args)
        self.assertEqual(app.submit(**args),child)
        with self.assertRaises(ValueError): app.submit(**dict(args,raw=b"changed"))
        with app.transaction(False) as db:
            row = db.execute("SELECT input,spec FROM tasks WHERE id=?", (child,)).fetchone()
            self.assertEqual(row["input"], b"follow")
            self.assertNotIn("合成回答",row["spec"])
        registered = json.loads(row["spec"])
        self.assertEqual(registered["model"]["answer_reference"], dict(ref,version=1))
        # The unchanged preflight used by earlier runners rejects this descriptor.
        with self.assertRaisesRegex(ValueError,"模型或引擎变化"):
            studio_tools.preflight(registered)
        self.assertEqual(len(self.requests),1)
        reopened=Studio(app.root/"instance.toml")
        reopened.remote_access=self.a
        reopened.run(child)
        self.assertEqual(len(self.requests),2)
        prompt=self.requests[-1]["prompt"]
        self.assertNotIn("synthetic",prompt)
        self.assertIn('{"assistant":"合成回答"}',prompt)
        self.assertTrue(prompt.endswith("当前问题：follow"))
        self.assertEqual(self.requests[-1]["keep_alive"],0)
        with self.assertRaises(ValueError): app.run(child)
        app.decide(child,"accept",sha("合成回答".encode()))
        app.close_project(args["project"])
        self.assertEqual(app.result(child),("txt","合成回答".encode()))
        with app.transaction(False) as db:
            self.assertEqual(db.execute("SELECT count(input) FROM tasks").fetchone()[0],0)
        with self.assertRaises(ValueError): app.submit(**dict(args,request=uuid4().hex))

    def test_answer_reference_scope_and_receipts(self):
        args=self.reference_example()
        app,ref=self.a.app,args["answer_reference"]
        app.decide(ref["task"],"accept",ref["hash"])
        remote=dict(args)
        remote["data"]=base64.b64encode(remote.pop("raw")).decode()
        for role in ("personal","test"):
            with self.assertRaises(Denied): self.a.dispatch(role,"submit",dict(remote))
        for fields in (dict(project=app.project("other")),dict(raw=b"x"*65536),
                       dict(request_role="personal"),dict(answer_reference=dict(ref,version=0)),
                       dict(answer_reference=dict(ref,hash="e"*64)),dict(answer_reference={}),
                       dict(answer_reference=dict(ref,task=args["request"]))):
            with self.assertRaises(ValueError): app.submit(**dict(args,**fields))
        self.assertEqual(set(self.queue_page()),{ref["task"]})
        child=app.submit(**args)
        self.assertEqual(self.queue_page("personal")[child]["run_hold"],"owner_only")
        with self.assertRaises(Denied): self.a.dispatch("personal","run",dict(ident=child))
        with app.transaction() as db:
            db.execute("UPDATE events SET note='changed' WHERE task=? AND action='accept'",(ref["task"],))
        with self.assertRaises(ValueError): app.run(child)
        self.assertEqual(self.queue_page()[child]["state"],"queued")
        self.assertEqual(len(self.requests),1)

    def test_answer_reference_never_walks_earlier_turns_or_reuses_modified_output(self):
        args=self.reference_example()
        app,ref=self.a.app,args["answer_reference"]
        app.decide(ref["task"],"accept",ref["hash"])
        child=app.submit(**args)
        with patch.object(studio_tools,"execute",return_value=b"second answer"):
            app.run(child)
        second=dict(task=child,hash=sha(b"second answer"))
        app.decide(child,"accept",second["hash"])
        args.update(answer_reference=second,request=uuid4().hex,raw=b"next")
        app.run(app.submit(**args))
        self.assertIn("second answer",self.requests[-1]["prompt"])
        self.assertNotIn("合成回答",self.requests[-1]["prompt"])
        self.assertNotIn("follow",self.requests[-1]["prompt"])
        held=app.submit(**dict(args,request=uuid4().hex))
        with app.transaction() as db:
            db.execute("UPDATE tasks SET output=? WHERE id=?", (b"modified",child))
        with self.assertRaises(ValueError): app.run(held)
        self.assertEqual(len(self.requests),2)

    def test_answer_reference_failed_draft_is_only_the_bound_question(self):
        args=self.reference_example()
        app,ref=self.a.app,args["answer_reference"]
        app.decide(ref["task"],"accept",ref["hash"])
        child=app.submit(**args)
        with patch.object(studio_tools,"execute",side_effect=studio_tools.FinishedTextError("interrupted")):
            with self.assertRaises(studio_tools.FinishedTextError): app.run(child)
        self.assertEqual(app.draft(child,args["project"]),"follow")
        with self.assertRaises(Denied):
            self.a.dispatch("personal","draft",dict(ident=child,project=args["project"]))
        with app.transaction() as db:
            db.execute("UPDATE tasks SET hash=? WHERE id=?",("a"*64,ref["task"]))
        with self.assertRaises(ValueError): app.draft(child,args["project"])
        self.assertEqual(len(self.requests),1)

    def test_answer_reference_orphan_blocks_cold_copy_and_run(self):
        args=self.reference_example()
        app,ref=self.a.app,args["answer_reference"]
        app.decide(ref["task"],"accept",ref["hash"])
        child=app.submit(**args)
        from cognitive_os.studio import verify_database
        with app.transaction() as db:
            verify_database(db,full=True)
            db.execute("UPDATE tasks SET state='review' WHERE id=?",(ref["task"],))
            db.execute("DELETE FROM events WHERE task=? AND action='accept'",(ref["task"],))
            with self.assertRaisesRegex(ValueError,"原回答未验收"):
                verify_database(db,full=True)
        with self.assertRaisesRegex(ValueError,"原回答未验收"): app.run(child)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.queue_page()[child]["state"],"queued")

    def test_local_dispatch_shares_control_guard_and_keeps_cpu_available(self):
        app, control = self.a.app, self.a.control
        ident = self.queued_text()
        def run(key):
            studio_server._local_dispatch(app, "run", {"ident": key})
        with control.action_lock:
            with self.assertRaisesRegex(ValueError, "本次未执行"):run(ident)
            with self.assertRaisesRegex(ValueError, "本次未执行"):
                studio_server._local_dispatch(app, "freeComfy", {})
            with self.assertRaises(ValueError):
                studio_server._local_dispatch(app, "run", dict(ident=ident, lane="cpu"))
            cpu = app.submit(app.project("cpu"), uuid4().hex, "report", b"id,amount\n1,2")
            run(cpu)
        with patch.object(control.worker, "thread", object()):
            with self.assertRaisesRegex(ValueError, "本次未执行"):run(ident)
        self.assertEqual(self.queue_page()[ident]["state"], "queued")
        self.assertEqual(self.queue_page()[cpu]["state"], "review")
        self.assertEqual(self.requests, [])
        original = studio_tools.execute
        def checked(spec, data):
            self.assertTrue(control.action_lock.locked())
            return original(spec, data)
        with patch.object(studio_tools, "execute", side_effect=checked):
            run(ident)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(control.action_lock.locked())

    def test_interrupted_control_job_blocks_run_and_download_until_stopped(self):
        from cognitive_os.dashboard_actions import enqueue_chat
        app, control = self.a.app, self.a.control
        ident = self.queued_text()
        queue = control.worker.queue
        old = enqueue_chat(queue.instance, queue, "original:latest", "synthetic", defer_validation=True)
        queue.claim(old)
        for state in ("running", "interrupted"):
            if state == "interrupted":
                queue.finish(old, state)
            with self.assertRaisesRegex(ValueError, "本次未执行"):
                studio_server._local_dispatch(app, "run", {"ident": ident})
            with self.assertRaises(Denied):
                self.change(self.models[1])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.pull.call_count, 1)
        queue.confirm_stopped(old)
        studio_server._local_dispatch(app, "run", {"ident": ident})
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(control.runtime.shared_busy())

    def test_unknown_studio_job_defers_control_idle_stop_but_not_revocation(self):
        app, control = self.a.app, self.a.control
        ident = self.queued_text()
        with patch.object(studio_tools, "execute", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                studio_server._local_dispatch(app, "run", {"ident": ident})
        self.assertEqual(self.queue_page()[ident]["state"], "unknown")
        self.assertFalse(control.action_lock.locked())
        runtime = control.runtime
        runtime.automatic = True
        with patch.object(runtime, "schedule") as later, patch.object(control.services, "stop") as stop, \
                patch("cognitive_os.demand_runtime.request_json", return_value={"models":[]}) as read:
            runtime.idle_check()
            later.assert_called_once()
            read.assert_not_called()
            stop.assert_not_called()
            self.change(self.model, False)
            self.assertNotIn(self.model, self.a.pins("personal"))
            self.assertTrue(runtime.shared_busy())
            app.decide(ident, "stopped", "synthetic confirmation")
            self.assertFalse(runtime.shared_busy())
            runtime.idle_check()
            stop.assert_called_once()

    def test_unreadable_companion_state_cannot_be_used_as_idle(self):
        runtime = self.a.control.runtime
        with patch.object(runtime, "studio_busy", side_effect=OSError):
            self.assertTrue(runtime.shared_busy())
            with self.assertRaises(Denied):self.change(self.model)
        self.pull.assert_not_called()

    def test_unrecorded_catalog_match_is_not_an_install_or_a_text_choice(self):
        self.download(self.model)
        row=self.local_model()
        self.assertEqual(row["studio_origin"],"unverified")
        self.assertNotIn("official_source",row)
        self.assertNotIn("official_license",row)
        self.assertNotIn("official_source",studio_profiles.annotate(self.catalog)[0])
        self.assertEqual(self.a.dispatch("personal","diagnostics",{})["models"],[])
        app=self.a.app
        project=app.project("synthetic")
        for kind in ("text","load","embedding"):
            for name,pin in ((self.model,row["digest"]),("alias",row["digest"]),
                             ("library/"+self.model.upper(),"c"*64)):
                with patch.object(studio_tools,"describe",side_effect=AssertionError),self.assertRaisesRegex(ValueError,"未核实工作台"):
                    app.submit(project,uuid4().hex,kind,b"hello" if kind=="text" else b"",name=name,
                               pin=pin,source="fixture",license_note="fixture",minimum=1)
        self.assertFalse(app.snapshot()["tasks"])
        self.assertFalse(self.requests)
        self.pull.assert_not_called()

    def test_verified_origin_is_pinned_and_distinct_from_personal_permission(self):
        self.change(self.model)
        self.assertEqual(self.local_model()["studio_origin"],"verified")
        self.change(self.model,False)
        self.assertEqual(self.local_model()["studio_origin"],"verified")
        self.assertEqual(self.a.dispatch("personal","diagnostics",{})["models"],[])
        with self.a.db() as db:
            db.execute("UPDATE personal_model_receipts SET pin=?",("c"*64,))
        row=self.local_model()
        self.assertEqual(row["studio_origin"],"unverified")
        self.assertNotIn("official_minimum",row)
        self.assertEqual(self.a.config(),self.start)
        self.assertFalse(self.requests)

    def test_prior_exact_authorization_preserved_but_not_an_install_receipt(self):
        self.download(self.model)
        pin=self.catalog[0]["digest"]
        existing=deepcopy(self.original)
        existing["personal"][self.model]=pin
        with self.a.db() as db:db.execute("UPDATE settings SET models=?",(json.dumps(existing),))
        row=self.local_model()
        self.assertEqual(row["studio_origin"],"existing")
        self.assertNotIn("official_source",row)
        self.assertEqual(self.a.dispatch("personal","diagnostics",{})["models"],[row])
        self.assertEqual(self.a.dispatch("test","diagnostics",{})["models"],[])
        app=self.a.app
        project=app.project("synthetic")
        ident=app.submit(project,uuid4().hex,"text",b"fixture",name=self.model,
                         minimum=20480,pin=pin,source="fixture",license_note="fixture")
        self.change(self.model,False)
        with patch.object(studio_tools,"preflight",side_effect=AssertionError),self.assertRaisesRegex(ValueError,"未核实工作台"):
            app.run(ident)
        self.assertEqual(app.snapshot()["tasks"][0]["state"],"queued")
        self.assertEqual(self.local_model()["studio_origin"],"unverified")
        self.assertFalse(self.requests)

    def prior_roles(self):
        self.download(self.model)
        pin = self.catalog[0]["digest"]
        maps = deepcopy(self.original)
        for role in ("test", "personal"):
            maps[role][self.model] = pin
        with self.a.db() as db:
            db.execute("UPDATE settings SET models=?", (json.dumps(maps),))
        def submit(role):
            project = self.a.dispatch(role, "project", {"title": "synthetic"})
            args = dict(project=project, request=uuid4().hex, kind="text", name=self.model,
                        minimum=20480, pin=pin, source="fixture", license_note="fixture",
                        data=base64.b64encode(b"fixture").decode())
            ident = self.a.dispatch(role, "submit", args)
            self.assertEqual(self.a.dispatch(role, "submit", args), ident)
            return ident
        return submit, maps

    def test_existing_personal_queue_cannot_borrow_test_permission_after_reopen(self):
        submit, maps = self.prior_roles()
        first, second = submit("personal"), submit("test")
        self.change(self.model,False)
        app = Studio(self.a.instance)
        app.remote_access = self.a
        self.assertEqual(self.queue_page()[first]["run_hold"], "original_role")
        self.assertNotIn("run_hold", self.queue_page("test")[second])
        with patch.object(studio_tools,"preflight",side_effect=AssertionError), self.assertRaises(Denied):
            studio_server._local_dispatch(app,"run",{"ident":first})
        self.assertEqual(self.queue_page()[first]["state"], "queued")
        self.a.dispatch("test","run",{"ident":second})
        self.assertEqual(self.a.pins("test"),maps["test"])
        self.assertEqual(len(self.requests),1)
        self.pull.assert_not_called()

    def test_existing_test_queue_keeps_its_own_role_when_private_pin_remains(self):
        submit, maps = self.prior_roles()
        first, second = submit("personal"), submit("test")
        del maps["test"][self.model]
        with self.a.db() as db:
            db.execute("UPDATE settings SET models=?", (json.dumps(maps),))
        for role in (None, "personal", "test"):
            self.assertEqual(self.queue_page(role)[second]["run_hold"], "original_role")
        with patch.object(studio_tools,"preflight",side_effect=AssertionError):
            with self.assertRaises(Denied):
                self.a.app.run(second)
            with self.assertRaises(Denied):
                self.a.dispatch("personal","run",{"ident":second})
        self.a.dispatch("personal","run",{"ident":first})
        self.assertEqual(len(self.requests),1)

    def test_existing_local_follow_up_remains_local_after_reopen(self):
        _, maps = self.prior_roles()
        app = self.a.app
        project = app.project("synthetic")
        args = dict(project=project,kind="text",name=self.model,pin=maps["personal"][self.model],
                    minimum=20480,source="fixture",license_note="fixture")
        parent = app.submit(**args,request=uuid4().hex,raw=b"first")
        self.assertEqual(self.queue_page("personal")[parent]["run_hold"], "owner_only")
        with self.assertRaises(Denied):
            self.a.dispatch("personal","run",{"ident":parent})
        app.run(parent)
        receipt = self.queue_page()[parent]["hash"]
        app.decide(parent, "accept", receipt)
        child = app.submit(**args,request=uuid4().hex,raw=b"follow",
                           answer_reference=dict(task=parent,hash=receipt))
        app = Studio(self.a.instance)
        app.remote_access = self.a
        app.run(child)
        self.assertIn('{"assistant":"合成回答"}',self.requests[-1]["prompt"])
        self.assertEqual(len(self.requests),2)

    def test_existing_pin_revoked_at_preflight_does_not_send(self):
        submit, _ = self.prior_roles()
        task = submit("personal")
        with patch.object(studio_tools,"preflight",side_effect=lambda *_: self.change(self.model,False)), \
             self.assertRaises(Denied):
            self.a.app.run(task)
        self.assertFalse(self.requests)
        self.assertEqual(self.queue_page()[task]["state"], "failed")
        self.assertFalse(self.a.app.gpu_busy())

    def test_existing_pin_revoked_before_readback_discards_finished_text(self):
        submit, maps = self.prior_roles()
        task = submit("personal")
        def respond(path, data=None):
            result = self.engine(path,data)
            if path == "/api/generate":
                del maps["personal"][self.model]
                with self.a.db() as db:
                    db.execute("UPDATE settings SET models=?", (json.dumps(maps),))
            return result
        with patch.object(studio_tools, "api", side_effect=respond):
            self.a.dispatch("personal","run",{"ident":task})
        with self.a.app.transaction(False) as db:
            row = db.execute("SELECT state,revoked,output,hash FROM tasks WHERE id=?", (task,)).fetchone()
            self.assertEqual(tuple(row), ("cancelled", 1, None, None))
        self.assertEqual(len(self.requests),1)
        with self.assertRaises(ValueError):
            self.a.app.run(task)

    def test_interrupted_and_closed_install_never_become_a_preset(self):
        def interrupt(name):
            self.download(name)
            raise TimeoutError
        self.pull.side_effect=interrupt
        with self.assertRaises(ValueError):self.change(self.model)
        self.assertEqual(self.local_model()["studio_origin"],"unverified")
        self.owned.return_value=dict(state="stopped",owned=False,pid=None,port_busy=False)
        self.install("personalModelClose",name=self.model,pin=sha(self.pinData[self.model]),confirmed=True)
        self.assertEqual(self.local_model()["studio_origin"],"unverified")
        self.assertEqual(self.pull.call_count,1)
        self.assertFalse(self.requests)

    def revoke_formal(self):
        self.change(self.model)
        self.change(self.model,False)
        entry=self.status()[0]
        self.assertTrue(entry["recheck"])
        return dict(name=self.model,pin=entry["expected"],confirmed=True,revision=entry["revision"])

    def check_declined_grant(self, restore, change, *, at_commit=False):
        form = self.revoke_formal() if restore else None
        original = self.status()[0]
        with self.a.db() as db:
            prior = db.execute("SELECT COUNT(*) FROM audit").fetchone()
        method = "check_current_files" if at_commit else "recheck_install" if restore else "fresh_install"
        verify = getattr(studio_install, method)
        events = []
        def inject(*args, **kwargs):
            if not at_commit:
                result = verify(*args, **kwargs)
            events.append(change)
            if change == "engine":
                self.owned.return_value = dict(owned=True, pid=97)
            elif change == "process":
                self.enterContext(patch.object(self.a.control.services, "process", object()))
            elif change == "policy":
                self.enterContext(patch.object(self.a.app, "policy", return_value="different"))
            elif change == "file":
                self.replace_copy(self.blobs / ("sha256-" + sha(self.model.encode())))
            elif change == "resident":
                self.enterContext(patch.object(studio_tools, "resident", return_value={"other": {}}))
            else:
                self.fail("unknown fixture")
            return verify(*args, **kwargs) if at_commit else result
        with patch.object(studio_install, method, side_effect=inject):
            with self.assertRaisesRegex(studio_tools.GrantNotIssued, "本次未授权"):
                if restore:
                    self.install("personalModelReapprove", **form)
                else:
                    self.change(self.model)
        self.assertEqual(events, [change])
        self.assertEqual(self.a.config(), self.start)
        with self.a.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit").fetchone(), prior)
            if not restore:
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name IN "
                                            "('personal_model_receipts','personal_model_grants')").fetchone())
        row = self.status()[0]
        self.assertEqual(row["revision"], original["revision"])
        self.assertIsNone(row["current"])
        self.assertEqual(row["installation"], "verified" if restore else "unconfirmed")
        self.assertEqual(self.a.control.runtime.shared_hold(), None if restore else "model_install_pending")
        self.assertEqual((self.registry.call_count, self.pull.call_count, len(self.requests)), (1, 1, 0))

    def test_grant_after_download_rejects_new_engine(self):
        self.check_declined_grant(False, "engine")

    def test_grant_after_recheck_rejects_new_owner_policy(self):
        self.check_declined_grant(True, "policy")

    def test_grant_after_download_rejects_new_residency(self):
        self.check_declined_grant(False, "resident")

    def test_grant_commit_rolls_back_receipt_after_process_replacement(self):
        self.check_declined_grant(False, "process", at_commit=True)

    def test_grant_commit_rolls_back_on_policy_change(self):
        self.check_declined_grant(False, "policy", at_commit=True)

    def test_grant_commit_rolls_back_reapproval_after_restart(self):
        self.check_declined_grant(True, "engine", at_commit=True)

    def test_grant_commit_keeps_revocation_after_file_change(self):
        self.check_declined_grant(True, "file", at_commit=True)

    def test_grant_ownership_probe_uses_no_connection(self):
        from cognitive_os.services import ServiceManager
        service = self.a.control.services
        with patch("cognitive_os.services.port_open", side_effect=AssertionError) as port:
            state = ServiceManager.status(service, probe_port=False)
            self.assertIsNone(state["port_busy"])
            self.assertFalse(state["owned"])
            self.assertNotEqual(state["state"], "ready")
            port.assert_not_called()

    def test_catalog_drops_legacy_label_when_last_exact_grant_disappears(self):
        _, maps = self.prior_roles()
        name = self.model
        pin = maps["test"][name]
        self.change(name,False)
        self.assertEqual(self.local_model()["studio_origin"],"existing")
        check = self.a._catalog_checks
        def changed(models,pins=None):
            self.assertEqual(models[0]["studio_origin"],"existing")
            maps["personal"].pop(name)
            maps["test"][name]="c"*64
            with self.a.db() as db:
                db.execute("UPDATE settings SET models=?",(json.dumps(maps),))
            return check(models,pins)
        with patch.object(self.a,"_catalog_checks",side_effect=changed):
            row=self.local_model()
        self.assertEqual(row["studio_origin"],"unverified")
        self.assertEqual(row["digest"],pin)
        self.assertNotIn("official_source",row)
        self.assertNotIn("approval_version",row)
        self.assertEqual(self.local_model(),row)
        self.assertFalse(self.requests)

    def test_catalog_test_scope_is_intersected_after_probe(self):
        _, maps=self.prior_roles()
        name=self.model
        pin=maps["test"][name]
        old="fixture:latest"
        extra="new:latest"
        self.catalog.extend((dict(name=old,digest=maps["test"][old],size=100),
                             dict(name=extra,digest="d"*64,size=200)))
        dispatch=studio_server.dispatch
        def slow(app,action,args):
            data=dispatch(app,action,args)
            maps["test"].pop(name)
            maps["test"][extra]="d"*64
            with self.a.db() as db:
                db.execute("UPDATE settings SET models=?",(json.dumps(maps),))
            return dict(data,loaded={name:dict(digest=pin),extra:dict(digest="d"*64),
                                     old:dict(digest=maps["test"][old]),"unknown":{}},
                        images=[dict(name=name,digest=pin),dict(name="unknown")])
        with patch.object(studio_server,"dispatch",side_effect=slow):
            report=self.a.dispatch("test","diagnostics",{})
        self.assertEqual([m["name"] for m in report["models"]],[old])
        self.assertEqual(set(report["loaded"]),{old})
        self.assertEqual(report["images"],[])
        self.assertEqual(self.local_model()["studio_origin"],"existing")
        self.assertIn(name,self.a.pins("personal"))
        self.assertEqual({r["name"] for r in self.a.dispatch("test","diagnostics",{})["models"]},{old,extra})
        self.assertFalse(self.requests)

    def test_catalog_test_derived_import_withdrawn_during_probe(self):
        name,pin,allow,_=self.import_permissions()
        self.assertEqual(self.a.pins("test")[name],pin)
        check=self.a._catalog_checks
        def withdraw(models,pins=None):
            allow(own=False)
            return check(models,pins)
        with patch.object(self.a,"_catalog_checks",side_effect=withdraw):
            result=self.a.dispatch("test","diagnostics",{})
        self.assertEqual(result["models"],[])
        self.assertEqual(self.a.dispatch("personal","diagnostics",{})["models"][0]["name"],name)
        self.assertFalse(self.requests)

    def test_catalog_test_image_bindings_match_original_bytes_at_both_reads(self):
        keys=[uuid4().hex for _ in range(4)]
        items=[dict(name="cos-"+key,digest=sha(key.encode())) for key in keys]
        with self.a.db() as db:
            db.execute("UPDATE settings SET self_models=1")
        for key in keys:self.a.register("asset",key)
        with self.a.app.assets.db() as db:
            for i,(key,item) in enumerate(zip(keys,items)):
                db.execute("INSERT INTO assets(id,name,sha,size) VALUES(?,?,?,32)",(key,key,item["digest"]))
                db.execute("INSERT INTO image_bindings VALUES(?,?,?,?)",(key,item["digest"],"xl",int(i!=3)))
        def probe(*args):
            with self.a.app.assets.db() as db:
                db.execute("UPDATE image_bindings SET ready=0 WHERE id=?",(keys[1],))
                db.execute("UPDATE image_bindings SET sha=? WHERE id=?",("a"*64,keys[2]))
                db.execute("UPDATE image_bindings SET ready=1 WHERE id=?",(keys[3],))
            return dict(models=[],gpu=None,comfy=items,loras=items,images=items)
        with patch.object(studio_server,"dispatch",side_effect=probe):
            report=self.a.dispatch("test","diagnostics",{})
        for group in ("comfy","loras","images"):
            self.assertEqual(report[group],[items[0]])
        self.assertEqual(set(self.a.pins("test")),{items[0]["name"],items[3]["name"],"fixture:latest"})
        self.assertEqual(self.a.pins("personal"),self.original["personal"])
        self.assertFalse(self.requests)

    def test_catalog_rechecks_personal_permissions_after_slow_probe(self):
        name=self.models[1]
        self.change(name)
        dispatch=studio_server.dispatch
        def slow(app,action,args):
            result=dispatch(app,action,args)
            self.change(name,False)
            return result
        with patch.object(studio_server,"dispatch",side_effect=slow):
            report=self.a.dispatch("personal","diagnostics",{})
        self.assertEqual(report["models"],[])
        self.assertEqual(report["engine"]["approved"],0)
        self.assertEqual(self.a.pins("test"),self.original["test"])
        self.assertFalse(self.requests)

    def test_refusal_protects_old_id_and_recovered_draft_uses_the_original_approval(self):
        name=self.models[1]
        self.change(name)
        call=lambda action,**args:self.a.dispatch("personal",action,args)
        project=call("project",title="synthetic")
        model=call("diagnostics")["models"][0]
        submit=dict(project=project,kind="text",data=base64.b64encode(b"draft").decode(),
                    name=name,minimum=15360,source="origin",license_note="original terms",
                    pin=model["digest"],approval_version=model["approval_version"])
        old=call("submit",request=uuid4().hex,**submit)
        with patch.object(studio_tools,"execute",side_effect=studio_tools.FinishedTextError("interrupted")):
            with self.assertRaises(studio_tools.FinishedTextError):
                call("run",ident=old)
        self.change(name,False)
        row=self.status()[1]
        with self.assertRaises(ApprovalRefused):
            call("submit",request=uuid4().hex,**submit)
        self.install("personalModelReapprove",name=name,pin=row["expected"],revision=row["revision"],confirmed=True)
        with self.assertRaises(ApprovalRefused):
            call("submit",request=uuid4().hex,**submit)
        with self.assertRaises(Denied) as existing:
            call("submit",request=old,**submit)
        self.assertNotIsInstance(existing.exception,ApprovalRefused)
        current=call("diagnostics")["models"][0]
        task,=call("snapshot")["tasks"]
        self.assertEqual((task["id"],task["state"]),(old,"failed"))
        self.assertEqual(task["approval_version"],model["approval_version"])
        self.assertNotEqual(task["approval_version"],current["approval_version"])
        self.assertEqual(call("draft",ident=old,project=project),"draft")
        self.assertFalse(self.requests)

    def test_reapprove_is_offline_and_never_releases_old_queue(self):
        call=lambda action,**args:self.a.dispatch("personal",action,args)
        project=call("project",title="synthetic")
        self.change(self.model)
        prior=self.status()[0]
        version=call("diagnostics")["models"][0]["approval_version"]
        self.assertRegex(version,r"^[0-9a-f]{64}$")
        self.assertNotIn(prior["revision"],version)
        self.assertNotIn("approval_version",self.local_model())
        self.assertEqual(self.a.dispatch("test","diagnostics",{})["models"],[])
        page=self.install("status")
        submit=dict(project=project,kind="text",data=base64.b64encode(b"hello").decode(),name=self.model,
                    minimum=20480,source="fixture",license_note="fixture",pin=prior["current"])
        def enqueue():
            return call("submit",request=uuid4().hex,**submit)
        past=enqueue()
        call("run",ident=past)
        old=enqueue()
        self.assertEqual(self.queue_page("personal")[old]["approval_version"],version)
        self.assertNotIn("approval_version",self.queue_page()[old])
        self.change(self.model,False)
        with self.assertRaises(ValueError):self.a.app.run(old)
        stopped=self.status()[0]
        args=dict(name=self.model,pin=stopped["expected"],revision=stopped["revision"],confirmed=True)
        with patch.object(studio_install,"registry",side_effect=AssertionError),\
                patch.object(studio_install,"pull",side_effect=AssertionError):
            self.install("personalModelReapprove",**args)
        current=self.status()[0]
        self.assertEqual(current["current"],prior["current"])
        self.assertEqual(len({current["revision"],prior["revision"],stopped["revision"]}),3)
        latest=call("diagnostics")["models"][0]["approval_version"]
        self.assertNotEqual(latest,version)
        stale=uuid4().hex
        for wrong in (version,None,prior["revision"],current["revision"]):
            with self.assertRaises(Denied):
                call("submit",request=stale,approval_version=wrong,**submit)
        self.assertNotIn(stale,[t["id"] for t in call("snapshot")["tasks"]])
        self.assertFalse(current["recheck"])
        self.assertEqual(self.a.pins("test"),self.original["test"])
        self.assertEqual(self.a.pins("personal")["original:latest"],"a"*64)
        self.assertEqual(self.pull.call_count,1)
        self.assertEqual(self.registry.call_count,1)
        self.assertEqual(len(self.requests),1)
        with self.assertRaises(Denied):call("run",ident=old)
        with self.assertRaises(ValueError):self.a.app.run(old)
        self.assertEqual(base64.b64decode(call("result",ident=past,preview=True)["data"]).decode(),"合成回答")
        with self.assertRaises(Denied):
            self.install("personalModel",name=self.model,pin=prior["current"],approve=False,revision=prior["revision"])
        with self.assertRaisesRegex(Denied,"permissions changed"):
            self.settings(self.original,models_revision=page["models_revision"])
        new=call("submit",request=uuid4().hex,approval_version=latest,**submit)
        self.assertNotIn("approval_version",self.a.task_spec("personal",new))
        call("run",ident=new)
        with self.assertRaises(ValueError):call("run",ident=new)
        self.assertEqual(len(self.requests),2)
        self.change(self.model,False)
        with self.assertRaises(Denied):self.install("personalModelReapprove",**args)
        self.assertEqual(self.a.config(),self.start)
        with self.a.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE status='reapproved'").fetchone()[0],1)

    def test_independent_test_pin_survives_personal_grant_changes(self):
        role=lambda action,**args:self.a.dispatch("test",action,args)
        pin="sha256:"+sha(self.pinData[self.model])
        original=deepcopy(self.original)
        original["test"][self.model]=pin
        with self.a.db() as db:db.execute("UPDATE settings SET models=?",(json.dumps(original),))
        self.change(self.model)
        project=role("project",title="test")
        args=dict(project=project,kind="text",data=base64.b64encode(b"fixture").decode(),
                  name=self.model,minimum=20480,source="fixture",license_note="fixture",pin=pin)
        def queue():
            return role("submit",request=uuid4().hex,**args)
        first=queue()
        role("run",ident=first)
        pending=queue()
        self.change(self.model,False)
        self.assertNotIn("run_hold",self.queue_page("test")[pending])
        self.assertEqual(self.queue_page("personal")[pending]["run_hold"],"unconfirmed")
        self.assertNotIn("run_hold",self.queue_page()[pending])
        role("run",ident=pending)
        stopped=self.status()[0]
        self.install("personalModelReapprove",name=self.model,pin=stopped["expected"],
                     revision=stopped["revision"],confirmed=True)
        role("run",ident=queue())
        held=queue()
        page=self.install("status")
        updated=deepcopy(page["models"])
        del updated["test"][self.model]
        with self.a.db() as db:
            db.execute("INSERT INTO accounts VALUES('fixture',x'00',x'00',3000000000,1,'test','email:fixture@example.invalid')")
        with patch.object(self.a,"start_listener"),patch("cognitive_os.remote_access.AccessVerifier"):
            self.settings(updated,models_revision=page["models_revision"])
        for viewer in ("test","personal",None):
            self.assertEqual(self.queue_page(viewer)[held]["run_hold"],"unconfirmed")
        with self.assertRaises(Denied):role("run",ident=held)
        with self.assertRaises(Denied):self.a.app.run(held)
        with self.assertRaises(Denied):self.a.dispatch("personal","run",dict(ident=held))
        self.assertEqual(len(self.requests),3)
        self.assertEqual(self.pull.call_count,1)

    def queue_page(self, role=None):
        snap=(self.a.dispatch(role,"snapshot",{}) if role else
              studio_server._local_dispatch(self.a.app,"snapshot",{}))
        return {row["id"]:row for row in snap["tasks"]}

    def test_queued_hints_are_scoped_read_only_and_survive_reapproval(self):
        self.change(self.model)
        name=self.model
        pin=self.status()[0]["current"]
        project=self.a.app.project("synthetic")
        model=dict(name=name,minimum=20480,pin=pin,source="fixture",license_note="fixture")
        local=self.a.app.submit(project,uuid4().hex,"text",b"fixture",**model)
        def private():
            return self.a.dispatch("personal","submit",dict(project=project,kind="text",request=uuid4().hex,
                                   data=base64.b64encode(b"fixture").decode(),**model))
        past=private()
        self.a.dispatch("personal","run",dict(ident=past))
        waiting=private()
        self.assertNotIn("run_hold",self.queue_page()[local])
        before=self.queue_page("personal")
        local_before=self.queue_page()
        self.assertEqual(before[waiting],dict(local_before[waiting],
                         approval_version=self.a.dispatch("personal","diagnostics",{})["models"][0]["approval_version"]))
        self.assertNotIn("run_hold",before[waiting])
        self.assertEqual(before[local]["run_hold"],"owner_only")
        self.change(name,False)
        self.assertEqual(self.queue_page("personal")[waiting]["run_hold"],"grant_changed")
        row=self.status()[0]
        self.install("personalModelReapprove",name=name,pin=row["expected"],revision=row["revision"],confirmed=True)
        fresh=private()
        persisted=self.a.app.snapshot()
        with patch.object(studio_install,"check_current_files",side_effect=AssertionError), \
             patch.object(studio_tools,"catalog",side_effect=AssertionError), \
             patch.object(self.a.app,"result",side_effect=AssertionError):
            for role in (None,"personal"):
                page=self.queue_page(role)
                self.assertNotIn("run_hold",page[fresh])
                self.assertEqual(page[past],before[past])
                original=before if role=="personal" else local_before
                self.assertEqual(page[waiting],dict(original[waiting],run_hold="grant_changed"))
            with patch("cognitive_os.remote_access.installation_records",side_effect=AssertionError):
                self.assertEqual(self.queue_page("test"),{})
            with patch("cognitive_os.remote_access.installation_records",side_effect=OSError):
                self.assertEqual(self.queue_page()[fresh]["run_hold"],"unconfirmed")
            with patch("cognitive_os.remote_access.installation_records",return_value={}):
                for viewer in ("personal",None):
                    missing=self.queue_page(viewer)
                    self.assertEqual(missing[waiting]["run_hold"],"unconfirmed")
                    self.assertEqual(missing[fresh]["run_hold"],"unconfirmed")
        self.assertEqual(persisted,self.a.app.snapshot())
        self.assertEqual(len(self.requests),1)
        self.a.dispatch("personal","decide",dict(ident=waiting,action="revoke"))
        self.assertNotIn("run_hold",self.queue_page("personal")[waiting])
        self.assertEqual(self.queue_page("personal")[waiting]["state"],"cancelled")

    def test_late_weight_change_stops_commit_and_use(self):
        app=self.a.app
        project=app.project("synthetic")
        self.change(self.model)
        ident=app.submit(project,uuid4().hex,"text",b"fixture",name=self.model,
                         minimum=20480,pin=self.status()[0]["current"],source="fixture",license_note="fixture")
        self.change(self.model,False)
        entry=self.status()[0]
        check=studio_install.recheck_install
        weight=self.blobs/("sha256-"+sha(self.model.encode()))
        def replace_after_check(*args):
            result=check(*args)
            weight.rename(self.root/"held")
            weight.write_bytes(self.model.encode())
            return result
        with patch.object(studio_install,"recheck_install",side_effect=replace_after_check),self.assertRaises(ValueError):
            self.install("personalModelReapprove",name=self.model,pin=entry["expected"],revision=entry["revision"],confirmed=True)
        self.assertIsNone(self.status()[0]["current"])
        with patch.object(studio_tools,"preflight",side_effect=AssertionError),self.assertRaisesRegex(ValueError,"原安装记录"):
            app.run(ident)
        self.assertFalse(self.requests)

    def replace_copy(self, path):
        before=path.stat()
        content=path.read_bytes()
        path.rename(self.root/"old-copy")
        path.write_bytes(content)
        os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))

    def test_private_warmup_pending_review_does_not_use_later_grant_or_run_again(self):
        self.change(self.model)
        name=self.model
        pin=self.status()[0]["current"]
        def private(action,**args):return self.a.dispatch("personal",action,args)
        def version():return private("diagnostics")["models"][0]["approval_version"]
        first=version()
        project=private("project",title="synthetic")
        def offer():return private("submit",project=project,request=uuid4().hex,kind="load",
                    name=name,pin=pin,data="",minimum=4096,source="fixture",license_note="terms",
                    approval_version=version())
        ident=offer()
        live={name:dict(digest=pin,bytes=0)}
        with patch.object(studio_tools,"resident",side_effect=[{},{},live]):
            private("run",ident=ident)
        with self.assertRaises(studio_tools.PendingLoad):offer()
        self.change(name,False)
        row=self.status()[0]
        self.install("personalModelReapprove",name=name,pin=row["expected"],revision=row["revision"],confirmed=True)
        self.assertNotEqual(version(),first)
        new=offer()
        self.assertNotEqual(new,ident)
        page=self.queue_page("personal")
        self.assertEqual(page[ident]["approval_version"],first)
        self.assertEqual(page[new]["approval_version"],version())
        self.assertEqual(page[ident]["state"],"review")
        self.assertEqual(page[new]["state"],"queued")
        self.assertEqual(self.requests,[dict(model=name,stream=False,keep_alive="5m")])

    def test_held_file_release_uses_original_private_revision_even_after_reapproval(self):
        name=self.model
        self.change(name)
        pin=self.status()[0]["current"]
        project=self.a.app.project("synthetic")
        def private(action,**args):
            return self.a.dispatch("personal",action,args)
        original=private("diagnostics")["models"][0]["approval_version"]
        args=dict(project=project,kind="unload",name=name,pin=pin,data="",approval_version=original)
        ident=private("submit",request=uuid4().hex,**args)
        self.assertEqual(self.queue_page("personal")[ident]["approval_version"],original)
        self.assertNotIn("approval_version",self.queue_page()[ident])
        self.change(name,False)
        row=self.status()[0]
        self.install("personalModelReapprove",name=name,pin=row["expected"],revision=row["revision"],confirmed=True)
        self.replace_copy(studio_install.manifest_path(self.base,name))
        held=private("diagnostics")["models"][0]
        self.assertNotIn("approval_version",held)
        self.assertNotEqual(original,held["release_version"])
        self.assertEqual(self.queue_page("personal")[ident]["run_hold"],"grant_changed")
        with self.assertRaises(ApprovalRefused):
            private("submit",request=uuid4().hex,**args)
        args["approval_version"]=held["release_version"]
        fresh=private("submit",request=uuid4().hex,**args)
        live={name:dict(digest=pin,bytes=0)}
        with patch.object(studio_tools,"resident",side_effect=[live,live,{}]):
            private("run",ident=fresh)
        self.assertEqual(self.requests,[dict(model=name,stream=False,keep_alive=0)])
        self.assertEqual(self.queue_page("personal")[fresh]["state"],"review")

    def test_refresh_holds_replaced_manifest_but_keeps_original_result_and_revocation(self):
        args=self.reference_example()
        app,ref=self.a.app,args["answer_reference"]
        app.decide(ref["task"],"accept",ref["hash"])
        queued=app.submit(**args)
        original=self.status()[1]
        self.replace_copy(studio_install.manifest_path(self.base,self.model))
        with patch.object(studio_tools,"api",side_effect=AssertionError("unexpected model details")):
            local=self.local_model()
            remote=self.a.dispatch("personal","diagnostics",{})
            self.assertTrue(local["file_hold"])
            self.assertEqual(dict(local,release_version=remote["models"][0]["release_version"]),remote["models"][0])
            self.assertNotIn("release_version",local)
            self.assertEqual(local["studio_origin"],"unverified")
            self.assertFalse(any(k.startswith("official_") for k in local))
            self.assertNotIn("approval_version",local)
            self.assertNotIn(str(self.base),str(remote))
            for summary in (remote["engine"],self.a.engine_start()):
                self.assertEqual((summary["approved"],summary["unconfirmed"]),(0,1))
            for kind in ("text","embedding","load","unload"):
                for read in (lambda a:self.a.dispatch("personal","describe",a),
                             lambda a:studio_server._local_dispatch(app,"describe",a)):
                    with self.assertRaisesRegex(ValueError,"原安装记录"):read(dict(kind=kind,name=self.model))
            with self.assertRaisesRegex(ValueError,"原安装记录"):app.run(queued)
            with self.assertRaisesRegex(ValueError,"原安装记录"):app.submit(**dict(args,request=uuid4().hex))
        row=self.status()[1]
        self.assertEqual(row,dict(original,file_hold=True))
        self.assertEqual(self.queue_page()[queued]["state"],"queued")
        self.assertEqual(app.result(ref["task"]),("txt","合成回答".encode()))
        self.change(self.model,False)
        held=self.status()[1]
        self.assertTrue(held["file_hold"])
        self.assertFalse(held["recheck"])
        self.assertIsNone(held["current"])
        self.assertEqual(app.result(ref["task"]),("txt","合成回答".encode()))
        self.assertEqual((len(self.requests),self.registry.call_count,self.pull.call_count),(1,1,1))

    def test_details_lost_weight_during_show_rejects_stale_report_without_retiring_pin(self):
        self.change(self.model)
        before=self.status()[0]
        def respond(path,data=None):
            if path=="/api/show":
                self.replace_copy(self.blobs/("sha256-"+sha(self.model.encode())))
            return self.engine(path,data)
        with patch.object(studio_tools,"api",side_effect=respond),self.assertRaisesRegex(ValueError,"原安装记录"):
            self.a.dispatch("personal","describe",dict(name=self.model,kind="text"))
        self.assertEqual(self.status()[0],dict(before,file_hold=True))
        self.assertTrue(self.local_model()["file_hold"])
        self.assertFalse(self.requests)

    def test_refresh_never_reads_unscoped_files_or_hashes_weights(self):
        self.change(self.model)
        self.change(self.models[1])
        self.change(self.model,False)
        weight=self.blobs/("sha256-"+sha(self.models[1].encode()))
        weight.rename(self.root/"held-weight")
        read=studio_install.check_current_files
        with patch.object(studio_install,"check_current_files",wraps=read) as check, \
             patch.object(studio_install,"verify_files",side_effect=AssertionError("full recheck")), \
             patch.object(studio_tools,"api",side_effect=AssertionError("inference")):
            self.assertEqual(self.a.dispatch("test","diagnostics",{})["models"],[])
            check.assert_not_called()
            report=self.a.dispatch("personal","diagnostics",{})
            self.assertEqual([c.args[1] for c in check.call_args_list],[self.models[1]])
            self.assertTrue(report["models"][0]["file_hold"])
            self.assertNotIn(self.model,str(report))
            self.assertNotIn("file_hold",self.local_model())
            self.assertTrue(self.status()[0]["recheck"])
        self.assertEqual((self.pull.call_count,self.registry.call_count),(2,2))

    def test_engine_recovery_preserves_original_approval_and_fails_closed_on_grant_change(self):
        self.change(self.model)
        def remote():return self.a.dispatch("personal","diagnostics",{})["models"][0]
        original=remote()
        with patch.object(self.a.control.services,"status",return_value=dict(owned=False)):
            self.assertTrue(remote()["file_hold"])
            self.assertTrue(self.status()[0]["file_hold"])
        self.assertEqual(remote(),original)
        check=studio_install.check_current_files
        def changed(*args):
            check(*args)
            with self.a.db() as db:
                db.execute("UPDATE personal_model_grants SET revision=?",(uuid4().hex,))
        with patch.object(studio_install,"check_current_files",side_effect=changed):
            self.assertNotIn("approval_version",remote())
            self.assertTrue(self.status()[0]["file_hold"])
        self.assertNotEqual(remote()["approval_version"],original["approval_version"])
        self.assertNotIn("file_hold",self.status()[0])
        self.assertFalse(self.requests)

    def test_recheck_rejects_replacement_even_with_identical_bytes(self):
        args=self.revoke_formal()
        weight=self.blobs/("sha256-"+sha(self.model.encode()))
        before=weight.stat()
        weight.rename(self.root/"prior")
        weight.write_bytes(self.model.encode())
        os.utime(weight,ns=(before.st_atime_ns,before.st_mtime_ns))
        with patch.object(studio_tools,"describe",side_effect=AssertionError) as description,\
                self.assertRaisesRegex(ValueError,"未能核实"):
            self.install("personalModelReapprove",**args)
        description.assert_not_called()
        self.assertEqual(self.a.config(),self.start)
        self.assertEqual(self.pull.call_count,1)
        self.assertEqual(self.registry.call_count,1)

    def test_recheck_refuses_corruption_and_preserves_revocation(self):
        args=self.revoke_formal()
        weight=self.blobs/("sha256-"+sha(self.model.encode()))
        weight.write_bytes(b"x"*len(self.model))
        data=self.pinData[self.model]
        items=studio_install.descriptors(data,studio_profiles.LOCAL_TEXT[self.model])
        identity=studio_install._identity(self.base,self.model,data,items)
        with self.a.db() as db:db.execute("UPDATE personal_model_grants SET identity=?",(identity,))
        with self.assertRaisesRegex(ValueError,"未能核实"):self.install("personalModelReapprove",**args)
        self.assertIsNone(self.status()[0]["current"])
        self.assertFalse(self.requests)

    def test_partial_installation_never_falls_back_to_a_legacy_pin(self):
        self.change(self.model)
        entry=self.status()[0]
        project=self.a.app.project("synthetic")
        def submit():
            return self.a.dispatch("personal","submit",dict(project=project,request=uuid4().hex,kind="text",
                name=self.model,pin=entry["current"],minimum=20480,data=base64.b64encode(b"fixture").decode(),
                source="fixture",license_note="fixture"))
        waiting=submit()
        for table in ("grants","receipts","install"):
            with self.subTest(table=table):
                with self.a.db() as db:
                    db.execute("ALTER TABLE personal_model_"+table+" RENAME TO held")
                row=self.status()[0]
                self.assertEqual(row["installation"],"incomplete")
                self.assertEqual(self.local_model()["studio_origin"],"unverified")
                report=self.a.dispatch("personal","diagnostics",{})
                self.assertEqual(report["engine"]["approved"],0)
                self.assertNotIn("approval_version",report["models"][0])
                self.assertEqual(self.queue_page("personal")[waiting]["run_hold"],"unconfirmed")
                with self.assertRaises(ValueError):submit()
                with self.assertRaises(ValueError):self.a.dispatch("personal","run",dict(ident=waiting))
                if table=="grants":
                    with self.assertRaises(Denied):
                        self.install("personalModel",name=self.model,pin=entry["current"],
                                     approve=False,revision=entry["revision"])
                with self.a.db() as db:
                    db.execute("ALTER TABLE held RENAME TO personal_model_"+table)
                self.assertEqual(self.local_model()["studio_origin"],"verified")
        self.assertFalse(self.requests)

    def test_missing_history_cannot_authorize_download_or_reapproval_even_after_revocation(self):
        self.change(self.model)
        with self.a.db() as db:
            db.execute("ALTER TABLE personal_model_install RENAME TO held")
        self.change(self.model,False)
        row=self.status()[0]
        self.assertIsNone(row["current"])
        self.assertFalse(row["recheck"])
        self.assertEqual(row["installation"],"incomplete")
        with patch.object(studio_install,"_managed_engine",side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,"回执"):self.change(self.model)
            with self.assertRaises(Denied):
                self.install("personalModelReapprove",name=self.model,pin=row["expected"],
                             revision=row["revision"],confirmed=True)
        self.assertEqual((self.registry.call_count,self.pull.call_count),(1,1))
        self.change(self.models[1])
        self.assertEqual([r["installation"] for r in self.status()],
                         ["incomplete","verified"]+[None]*(len(self.models)-2))
        self.assertEqual(self.a.dispatch("personal","diagnostics",{})["engine"]["approved"],1)

    def test_bad_grant_cannot_be_repaired_by_revoking_it(self):
        self.change(self.model)
        with self.a.db() as db:
            db.execute("UPDATE personal_model_grants SET revision='damaged'")
        row=self.status()[0]
        self.assertEqual(row["installation"],"incomplete")
        self.assertNotIn("damaged",str(row))
        self.assertEqual(self.local_model()["studio_origin"],"unverified")
        self.assertEqual(self.a.engine_start()["approved"],0)
        app=self.a.app
        release=app.submit(app.project("fixture"),uuid4().hex,"unload",b"",self.model,pin=row["current"])
        self.assertNotIn("run_hold",self.queue_page()[release])
        self.assertEqual(self.queue_page("personal")[release]["run_hold"],"unconfirmed")
        with self.a.db() as db:
            db.execute("UPDATE personal_model_grants SET revision='also damaged'")
        args=dict(name=self.model,pin=row["current"],approve=False)
        with self.assertRaises(Denied):self.install("personalModel",revision=row["revision"],**args)
        self.install("personalModel",revision=self.status()[0]["revision"],**args)
        fresh=self.status()[0]
        self.assertIsNone(fresh["current"])
        self.assertFalse(fresh["recheck"])
        self.assertEqual(fresh["installation"],"incomplete")
        self.assertEqual(self.a.config(),self.start)

    def test_conflicting_pending_receipt_cannot_close_or_start_another_download(self):
        self.revoke_formal()
        with self.a.db() as db:
            db.execute("UPDATE personal_model_install SET state='unconfirmed'")
        self.owned.return_value=dict(state="stopped",owned=False,pid=None,port_busy=False)
        row=self.status()[0]
        self.assertEqual(row["installation"],"incomplete_pending")
        with self.assertRaises(Denied):
            self.install("personalModelClose",name=self.model,pin=row["expected"],confirmed=True)
        with self.assertRaisesRegex(ValueError,"待核对"):self.change(self.models[1])
        self.assertEqual(ship_update.task_hold(self.a.instance),"model_install_pending")
        self.assertEqual((self.registry.call_count,self.pull.call_count),(1,1))

    def test_slow_probe_rechecks_receipt_and_identity(self):
        self.change(self.model)
        dispatch=studio_server.dispatch
        def changed(app,action,args):
            result=dispatch(app,action,args)
            with self.a.db() as db:
                db.execute("UPDATE personal_model_receipts SET pin=?",("a"*64,))
            return result
        with patch.object(studio_server,"dispatch",side_effect=changed):
            report=self.a.dispatch("personal","diagnostics",{})
        self.assertEqual(report["engine"]["approved"],0)
        model=report["models"][0]
        self.assertEqual(model["studio_origin"],"unverified")
        self.assertNotIn("official_minimum",model)
        self.assertNotIn("approval_version",model)
        with self.a.db() as db:
            db.execute("UPDATE personal_model_receipts SET pin=?",(self.status()[0]["current"],))
            db.execute("UPDATE personal_model_grants SET identity='short'")
        self.assertEqual(self.local_model()["studio_origin"],"unverified")
        self.assertFalse(self.requests)

    def test_receipt_loss_during_reply_cancels_text_without_retry(self):
        self.change(self.model)
        run=lambda action,**args:self.a.dispatch("personal",action,args)
        task=run("submit",project=run("project",title="synthetic"),request=uuid4().hex,kind="text",
                 data=base64.b64encode(b"example").decode(),name=self.model,minimum=20480,
                 source="fixture",license_note="fixture",pin=self.status()[0]["current"])
        def respond(path,data=None):
            result=self.engine(path,data)
            if path=="/api/generate":
                with self.a.db() as db:
                    db.execute("ALTER TABLE personal_model_receipts RENAME TO held")
            return result
        with patch.object(studio_tools,"api",side_effect=respond):
            run("run",ident=task)
        with self.a.app.transaction(False) as db:
            row=db.execute("SELECT state,revoked,output,hash FROM tasks WHERE id=?",(task,)).fetchone()
        self.assertEqual(tuple(row),("cancelled",1,None,None))
        with self.assertRaises(ValueError):self.a.app.run(task)
        self.assertFalse(self.a.app.gpu_busy())
        self.assertEqual(len(self.requests),1)

    def test_no_reapproval_for_old_interrupted_or_incomplete_record(self):
        args=self.revoke_formal()
        with patch.object(studio_install,"recheck_install",side_effect=AssertionError) as recheck:
            for changes in (dict(confirmed=1),dict(confirmed=False),dict(revision="0"*32),dict(pin="1"*64)):
                with self.assertRaises(Denied):self.install("personalModelReapprove",**(args|changes))
            with self.a.db() as db:
                db.execute("INSERT INTO personal_model_install VALUES(?, 'unconfirmed')",(self.models[1],))
            with self.assertRaises(Denied):self.install("personalModelReapprove",**args)
            with self.a.db() as db:
                db.execute("UPDATE personal_model_install SET state='closed_unapproved'")
            with self.assertRaises(Denied):self.install("personalModelReapprove",**args)
            self.assertFalse(self.status()[0]["recheck"])
            with self.a.db() as db:
                db.execute("ALTER TABLE personal_model_grants RENAME TO older_fixture")
                db.execute("UPDATE personal_model_install SET state='verified'")
            self.assertFalse(self.status()[0]["recheck"])
            with self.assertRaises(Denied):self.install("personalModelReapprove",**args)
            recheck.assert_not_called()
        self.assertEqual(self.a.config(),self.start)

    def test_recheck_requires_same_owner_engine_file_and_revision_at_commit(self):
        args=self.revoke_formal()
        for scope in (patch.object(self.a.app,"policy",side_effect=ValueError),
                      patch.object(studio_tools,"resident",return_value={"busy":{}}),
                      patch.object(studio_install,"supported",return_value=False),
                      patch.object(studio_tools,"describe",return_value=dict(name=self.model,digest="a"*64))):
            with scope,self.assertRaisesRegex(ValueError,"未能核实"):
                self.install("personalModelReapprove",**args)
        original=self.owned.return_value
        self.owned.side_effect=[original,original,dict(original,pid=99)]
        with self.assertRaisesRegex(ValueError,"未能核实"):
            self.install("personalModelReapprove",**args)
        self.owned.side_effect=None
        read=studio_install.recheck_install
        def raced(*params):
            result=read(*params)
            with self.a.db() as db:db.execute("UPDATE personal_model_grants SET revision=?",(uuid4().hex,))
            return result
        with patch.object(studio_install,"recheck_install",side_effect=raced),self.assertRaises(Denied):
            self.install("personalModelReapprove",**args)
        self.assertEqual(self.a.config(),self.start)
        self.assertEqual(self.pull.call_count,1)
        self.assertFalse(self.requests)

    def test_short_or_corrupt_file_never_granted(self):
        def corrupted(name):
            self.download(name)
            (self.blobs/("sha256-"+sha(name.encode()))).write_bytes(b"0"*len(name))
        self.pull.side_effect=corrupted
        with self.assertRaises(ValueError):self.change(self.model)
        self.assertEqual(self.a.config(),self.start)
        self.assertFalse(self.requests)


class ArchivedAccess(unittest.TestCase):
    def test_preserve_archived_receipts_without_reviving_remote_permissions(self):
        from cognitive_os.remote_access import RemoteAccess
        from cognitive_os.studio_server import Assets
        from cognitive_os.private_state import state_database
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        original=root/"data"
        config=initialize(original)
        app=Studio(config)
        app.assets=Assets(app.path.parent,app)
        app.project("synthetic")
        access=RemoteAccess(config,app)
        with access.db() as db:
            db.execute("UPDATE settings SET models=?,resume=1,host='fixture.invalid',expires=3100000000",
                       (json.dumps({"test":{},"personal":{"old":"a"*64}}),))
        backup=root/"cold"
        anchor=instance_archive.build(original,backup)
        with access.db() as db:
            db.execute("UPDATE settings SET resume=0,models=?", (json.dumps({"test":{},"personal":{}}),))
        target=root/"target"
        instance_archive.rollback(original,backup,anchor,root/"rescue",target,require_studio=True)
        for package in (backup,target):
            folder=package/"data"
            config=folder/"instance.toml"
            previous=Studio(config)
            self.assertEqual(previous.snapshot()["projects"][0]["title"],"synthetic")
            before=instance_archive.inventory(package)
            with patch.object(RemoteAccess,"start_listener",side_effect=AssertionError("opened")):
                for operation in (lambda:ship.instance_config(folder),lambda:existing_ship.inspect_instance(folder),
                                  lambda:ship_update.ReleaseStore(config),lambda:RemoteAccess(config,previous),
                                  lambda:state_database(config,"remote-access.sqlite3")):
                    with self.assertRaisesRegex(ValueError,"远程"):
                        operation()
            self.assertEqual(before,instance_archive.inventory(package))
        self.assertEqual(access.pins("personal"),{})


class Contract(unittest.TestCase):
    def test_formal_source_keeps_owner_entry_without_standalone_trial(self):
        root=Path(__file__).resolve().parents[1]
        for name in ("studio_kit/Start.cmd","studio_kit/start.py","cognitive_os/studio_install.py",
                     "cognitive_os/studio_profiles.py","cognitive_os/remote_tools.js"):
            self.assertTrue((root/name).is_file(),name)
        for name in ("TryModels.cmd","LocalModels.pyz","ollama_trial.py","pack_trial.py"):
            self.assertFalse((root/"studio_kit"/name).exists(),name)

    def test_explicit_versions(self):
        # Independent release fixtures. Do not import a separate downloader
        # or take the expected identity from the code under test.
        expected=(
            ("Google · Gemma 4 31B","gemma4:31b-it-q4_K_M",20385457992,
             "17ba34c06c801ba22f6047bab21ced9429c6d43e0e42ecf339b0f3e5a61e8d97"),
            ("OpenAI · gpt-oss 20B","gpt-oss:20b",13793441427,
             "f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe"),
        )
        for label,name,size,pin in expected:
            preset=studio_profiles.profile(name,pin)
            self.assertEqual((preset.label,preset.size),(label,size))
            self.assertIsNone(studio_profiles.profile(name,"f"*64))
            self.assertEqual(studio_profiles.annotate([dict(name=name,digest="a"*64)]),[dict(name=name,digest="a"*64)])
