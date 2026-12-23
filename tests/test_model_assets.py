import errno
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from cognitive_os import model_assets as ma
from cognitive_os.studio import Studio
from cognitive_os.studio_server import dispatch
from init_instance import initialize


def wait(manager):
    until = time.monotonic()+10
    while manager.status().get('state')=='busy':
        if time.monotonic()>until:
            raise AssertionError("worker timed out")
        time.sleep(.005)
    return manager.status()


class ModelAssets(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = Studio(initialize(self.root/'demo'))
        self.a = self.app.assets = ma.Assets(self.app.path.parent,self.app)
        self.file = self.root/'模型.gguf'
        self.file.write_bytes(b'GGUF'+bytes([3])+bytes(30))

    def runjob(self, action, expected='done', **args):
        self.a.start(action,**args)
        j = wait(self.a)
        self.assertEqual(j['state'],expected,j)
        return j

    def select(self,*paths,folder=False):
        with patch.object(ma,'pick',return_value=paths):
            return self.runjob('folder' if folder else 'files','ready')['token']

    def add(self,*paths):
        self.runjob('import',token=self.select(*(paths or [self.file])))
        return self.a.page()['items'][0]

    def test_shared_and_last_delete(self):
        b = self.root/'other.gguf'
        b.write_bytes(self.file.read_bytes())
        x = self.add(self.file,b)
        self.assertEqual(x['refs'],2)
        self.assertEqual(self.a.page()['size'],35)
        self.assertEqual(x['format'],'GGUF')
        ids = [r['id'] for r in self.a.page()['items']]
        self.runjob('trash',ident=ids)
        with self.assertRaises(ValueError):
            self.a.start('purge',ident=ids)
        self.runjob('purge',ident=ids[0],confirm=ids[0])
        self.runjob('restore',ident=ids[1])
        self.runjob('purge','failed',ident=ids[1],confirm=ids[1])
        self.runjob('trash',ident=ids[1])
        self.runjob('purge',ident=ids[1],confirm=ids[1])
        self.assertFalse(self.a.blob(x['sha']).exists())
        self.assertEqual(b.read_bytes(),self.file.read_bytes())
        self.assertEqual(self.a.page(True)['total'],0)

    def test_reuse_without_temporary_copy_on_low_space(self):
        self.file.write_bytes(b'GGUF'+b'x'*(16<<20))
        x = self.add()
        other = self.root/'alias.gguf'
        other.write_bytes(self.file.read_bytes())
        token = self.select(other,self.file)
        real_open = Path.open
        def deny_copy(path,*args,**kwargs):
            self.assertNotEqual(path.name,'copy.part')
            return real_open(path,*args,**kwargs)
        usage = SimpleNamespace(total=24<<30,free=ma.METADATA_RESERVE)
        with patch.object(Path,'open',deny_copy), patch.object(ma.shutil,'disk_usage',return_value=usage):
            job = self.runjob('import',token=token)
        size = self.file.stat().st_size
        self.assertEqual((job['added'],job['duplicates']),(1,1))
        self.assertEqual((job['bytes'],job['reused_bytes'],job['staged_bytes']),(2*size,2*size,0))
        self.assertEqual(self.a.page()['size'],size)
        self.assertEqual(self.a.blob(x['sha']).read_bytes(),self.file.read_bytes())

    def test_dual_pass_progress_is_live_without_counting_the_file_twice(self):
        self.add()
        token = self.select(self.file)
        samples = {}
        clock = [10.0]
        original = self.a.check

        def sample():
            original()
            job = self.a.status()
            phase = job.get('phase')
            if phase in ('hash','reuse') and job.get('phase_bytes') == 16:
                clock[0] += 2
                current = self.a.status()
                clock[0] += 5
                samples[phase] = current, self.a.page()['job']

        with patch.object(ma, 'CHUNK', 16), patch.object(ma, 'monotonic', lambda: clock[0]), \
                patch.object(self.a, 'check', sample):
            result = self.runjob('import',token=token)
        self.assertEqual(set(samples),{'hash','reuse'})
        for current, stalled in samples.values():
            self.assertEqual((current['phase_bytes'],current['phase_total'],current['bytes']),(16,35,0))
            self.assertEqual((current['bytes_per_second'],current['eta_seconds']),(8,3))
            self.assertEqual(stalled['wait_seconds'],7)
            self.assertNotIn('eta_seconds',stalled)
        self.assertEqual((result['bytes'],result['reused_bytes'],result['staged_bytes']),(35,35,0))

    def test_retry_reviews_only_failed_and_unfinished_files(self):
        paths = [self.root / ('part%d.bin' % i) for i in range(4)]
        for i,path in enumerate(paths):
            path.write_bytes(bytes([i]) * 10)
        token = self.select(*paths)
        ingest = self.a.ingest

        def interrupt(path,*args):
            if path == paths[1]:
                raise PermissionError
            if path == paths[2]:
                self.a.cancel(self.a.status()['token'])
            return ingest(path,*args)

        with patch.object(self.a,'ingest',interrupt):
            first = self.runjob('import','cancelled',token=token,source='fixture',license='demo')
        self.assertEqual((first['added'],first['failed'],first['retry_count']),(1,1,3))
        with self.assertRaises(ValueError):
            self.a.start('retry',token=token)
        ready = dispatch(self.app,'assetStart',dict(action='retry',token=first['token']))
        self.assertEqual((ready['state'],ready['source'],ready['license']),('ready','fixture','demo'))
        self.assertEqual(ready['preview'],[path.name for path in paths[1:]])
        self.assertNotIn(str(self.root),json.dumps(ready))
        self.assertEqual(self.a.page()['total'],1)
        with self.assertRaises(ValueError):
            self.a.start('import',token=first['token'])
        result = self.runjob('import',token=ready['token'],source=ready['source'],license=ready['license'])
        self.assertEqual((result['added'],result['duplicates']),(3,0))
        self.assertEqual(self.a.page()['total'],4)
        self.assertTrue(all(item['source']=='fixture' for item in self.a.page()['items']))

    def test_retry_retains_original_file_identity_and_expires(self):
        token = self.select(self.file)
        with patch.object(self.a,'require_space',side_effect=ValueError('no space')):
            failed = self.runjob('import','failed',token=token)
        self.file.write_bytes(b'changed')
        review = self.a.start('retry',token=failed['token'])
        self.assertEqual(review['total'],35)
        stopped = self.runjob('import','failed',token=review['token'])
        self.assertIn('文件已改变',stopped['errors'][0])
        self.assertEqual(self.a.page()['total'],0)
        self.runjob('cleanup')
        with self.assertRaises(ValueError):
            self.a.start('retry',token=stopped['token'])

    def test_completion_during_page_read_requests_one_more_poll(self):
        from contextlib import contextmanager
        original = self.a.db
        self.a.job = dict(state='busy',action='import')
        @contextmanager
        def finish_during_read():
            with original() as db:
                yield db
            self.a.job['state'] = 'done'
        with patch.object(self.a,'db',finish_during_read):
            self.assertEqual(self.a.page()['job']['state'],'busy')
        self.assertEqual(self.a.page()['job']['state'],'done')

    def test_remote_pinned_intake_cannot_become_a_desktop_retry(self):
        self.a.start_verified_upload(self.file,self.file.name,ma.stamp(self.file.stat()),
                                     'fixture','demo','0'*64)
        failed = wait(self.a)
        self.assertEqual(failed['state'],'failed')
        self.assertNotIn('retry_count',failed)
        with self.assertRaises(ValueError):
            self.a.start('retry',token=failed['token'])
        self.assertEqual(self.a.page()['total'],0)

    def test_same_size_different_payload_must_copy(self):
        self.add()
        other = self.root/'other.gguf'
        other.write_bytes(b'GGUF'+b'x'*31)
        job = self.runjob('import',token=self.select(other))
        self.assertEqual((job['added'],job['staged_bytes'],job['reused_bytes']),(1,35,0))
        self.assertEqual(self.a.page()['size'],70)

    def test_low_space_new_payload_refuses_before_stage(self):
        token = self.select(self.file)
        real_open = Path.open
        def deny_copy(path,*args,**kwargs):
            self.assertNotEqual(path.name,'copy.part')
            return real_open(path,*args,**kwargs)
        usage = SimpleNamespace(total=24<<30,free=0)
        with patch.object(Path,'open',deny_copy), patch.object(ma.shutil,'disk_usage',return_value=usage):
            job = self.runjob('import','failed',token=token)
        self.assertEqual(job['staged_bytes'],0)
        self.assertEqual(self.a.page()['total'],0)
        self.assertEqual(self.file.stat().st_size,35)

    def test_corrupt_same_size_never_reused_or_overwritten(self):
        x = self.add()
        target = self.a.blob(x['sha'])
        damage = b'z'*35
        target.write_bytes(damage)
        job = self.runjob('import','failed',token=self.select(self.file))
        self.assertEqual((job['staged_bytes'],job['reused_bytes']),(0,0))
        self.assertEqual(target.read_bytes(),damage)
        self.assertEqual(self.a.page()['total'],1)

    def test_enospc_during_stage_leaves_previous_object(self):
        x = self.add()
        other = self.root/'new.gguf'
        other.write_bytes(b'GGUF'+bytes(50))
        original = self.a.transfer
        def broken(path,identity,target=None,count=True):
            if target:
                target.write(b'partial')
                raise OSError(errno.ENOSPC,'synthetic')
            return original(path,identity,target,count)
        with patch.object(self.a,'transfer',broken):
            job = self.runjob('import','failed',token=self.select(other))
        self.assertEqual(job['added'],0)
        self.assertFalse((self.a.root/'copy.part').exists())
        self.assertEqual(self.a.page()['total'],1)
        self.assertEqual(self.a.blob(x['sha']).read_bytes(),self.file.read_bytes())

    def test_space_pressure_before_publish_cleans_stage(self):
        token = self.select(self.file)
        enough = SimpleNamespace(total=24<<30,free=1<<30)
        low = SimpleNamespace(total=24<<30,free=0)
        with patch.object(ma.shutil,'disk_usage',side_effect=[enough,enough,low]):
            job = self.runjob('import','failed',token=token)
        self.assertEqual(job['staged_bytes'],35)
        self.assertFalse((self.a.root/'copy.part').exists())
        self.assertEqual(self.a.page()['total'],0)

    def test_cancel_during_duplicate_hash_never_registered(self):
        self.add()
        alias = self.root/'alias.gguf'
        alias.write_bytes(self.file.read_bytes())
        token = self.select(alias)
        entered,gate = threading.Event(),threading.Event()
        original = self.a.transfer
        def pause(*args):
            entered.set()
            gate.wait(3)
            return original(*args)
        with patch.object(self.a,'transfer',pause):
            job = self.a.start('import',token=token)
            try:
                self.assertTrue(entered.wait(3))
                self.a.cancel(job['token'])
                self.assertTrue(self.a.status()['cancelling'])
            finally:
                gate.set()
            self.assertEqual(wait(self.a)['state'],'cancelled')
        self.assertEqual(self.a.status()['retry_count'],1)
        self.a.cancel(job['token'])
        self.assertNotIn('retry_count',self.a.status())
        self.assertIsNone(self.a.retry_batch)
        with self.assertRaises(ValueError):
            self.a.start('retry',token=job['token'])
        self.assertEqual(self.a.page()['total'],1)
        self.assertFalse((self.a.root/'copy.part').exists())

    def test_source_change_after_candidate_hash_rejected(self):
        self.add()
        alias = self.root/'alias.gguf'
        alias.write_bytes(self.file.read_bytes())
        original = self.a.transfer
        def change(path,identity,target=None,count=True):
            result = original(path,identity,target,count)
            if path==alias:
                alias.write_bytes(b'GGUF'+b'z'*31)
            return result
        token = self.select(alias)
        with patch.object(self.a,'transfer',change):
            job = self.runjob('import','failed',token=token)
        self.assertEqual(job['reused_bytes'],0)
        self.assertEqual(self.a.page()['total'],1)

    def test_missing_blob_is_restored_from_verified_source(self):
        x = self.add()
        self.a.blob(x['sha']).unlink()
        job = self.runjob('import',token=self.select(self.file))
        self.assertEqual((job['duplicates'],job['staged_bytes'],job['reused_bytes']),(1,35,0))
        self.assertEqual(self.a.blob(x['sha']).read_bytes(),self.file.read_bytes())

    def test_folder_and_duplicate(self):
        folder = self.root/'folder'
        folder.mkdir()
        (folder/'x.exe').write_bytes(b'no')
        (folder/'x.bin').write_bytes(b'unknown')
        for n in range(2):
            token = self.select(folder,folder=True)
            self.assertEqual(self.a.status()['skipped'],1)
            self.assertEqual(self.runjob('import',token=token)['duplicates'],n)
        self.assertEqual(self.a.page(query='folder/x')['total'],1)

    def test_corrupt(self):
        x = self.add()
        self.a.blob(x['sha']).write_bytes(b'bad')
        self.runjob('verify','failed',ident=x['id'])
        self.runjob('trash',ident=x['id'])
        self.runjob('restore','failed',ident=x['id'])
        self.assertEqual(self.a.page(True)['total'],1)

    def test_cancel_and_replay(self):
        token = self.select(self.file)
        self.a.cancel(token)
        with self.assertRaises(ValueError):
            self.a.start('import',token=token)
        with self.assertRaises(TypeError):
            dispatch(self.app,'assetStart',dict(action='files',path=str(self.file)))

    def test_cancel_copy(self):
        token = self.select(self.file)
        gate = threading.Event()
        original = self.a.transfer
        def pause(*args):
            gate.wait(3)
            return original(*args)
        with patch.object(self.a,'transfer',pause):
            job = self.a.start('import',token=token)
            with self.assertRaises(ValueError):
                self.a.start('files')
            self.a.cancel(job['token'])
            gate.set()
            self.assertEqual(wait(self.a)['state'],'cancelled')
        self.assertFalse((self.a.root/'copy.part').exists())
        self.assertEqual(self.a.page()['total'],0)

    def test_partial(self):
        token = self.select(self.file,Path(__file__).absolute())
        self.file.write_bytes(b'changed')
        self.assertEqual(self.runjob('import','partial',token=token)['added'],1)

    def test_dependency(self):
        x = self.add()
        with self.app.transaction() as db:
            db.execute("INSERT INTO tasks(id,fingerprint,spec,lane,state,created) VALUES('a','b',?,'gpu','queued','')",
                       (json.dumps({'pin':x['sha']}),))
        self.runjob('trash','failed',ident=x['id'])
        self.assertEqual(self.a.page()['total'],1)

    def test_crash_cleanup(self):
        x = self.add()
        orphan = '7'*64
        self.a.blob(orphan).write_bytes(b'left')
        (self.a.root/'copy.part').write_bytes(b'partial')
        with self.a.db() as db:
            db.executemany('INSERT INTO cleanup VALUES(?)',[(orphan,),(x['sha'],)])
            db.execute("INSERT INTO operations(token,state) VALUES('old','busy')")
        fresh = ma.Assets(self.app.path.parent)
        self.assertEqual(fresh.status()['state'],'interrupted')
        self.assertTrue(fresh.blob(x['sha']).exists())
        self.assertFalse(fresh.blob(orphan).exists())
        self.assertFalse((fresh.root/'copy.part').exists())

    def test_static_hints(self):
        path = self.root/'HomoSimile-NAIXL_v7.09.safetensors'
        head = json.dumps({'conditioner.embedders.1.test':dict(dtype='F32',shape=[1],data_offsets=[0,4])}).encode()
        path.write_bytes(len(head).to_bytes(8,'little')+head+bytes(4))
        x = self.add(path)
        self.assertIn('SDXL',x['note'])
        self.assertEqual(x['sha'],hashlib.sha256(path.read_bytes()).hexdigest())
        path.write_bytes(path.read_bytes()[:-1])
        self.assertIn('异常',ma.inspect_model(path,path.name,'')[1])

    def test_cleanup_failure_retry(self):
        x = self.add()
        self.runjob('trash',ident=x['id'])
        unlink = Path.unlink
        def locked(path,**kwargs):
            if path.name==x['sha']:
                raise PermissionError
            return unlink(path,**kwargs)
        with patch.object(Path,'unlink',locked):
            self.runjob('purge','failed',ident=x['id'],confirm=x['id'])
        self.assertTrue(self.a.blob(x['sha']).exists())
        self.assertEqual(self.a.page()['cleanup'],1)
        self.runjob('cleanup')
        self.assertFalse(self.a.blob(x['sha']).exists())

    def test_managed_gguf(self):
        x = self.add()
        pid = self.app.project('sample')
        def submit(pin):
            return self.app.submit(pid,'1'*32,'import',b'',asset=x['id'],pin=pin,
                                   source='synthetic',license_note='sample')
        with self.assertRaises(ValueError):
            submit('b'*64)
        tid = submit(x['sha'])
        self.runjob('trash','failed',ident=x['id'])
        with patch('cognitive_os.studio_import.choose') as chooser, patch(
                'cognitive_os.studio_import.upload',side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.app.run(tid)
            chooser.assert_not_called()
        self.runjob('trash','failed',ident=x['id'])

    def test_trash_duplicate(self):
        x = self.add()
        self.runjob('trash',ident=x['id'])
        self.runjob('import','failed',token=self.select(self.file))
        self.assertEqual(self.a.page(True)['total'],1)

    def test_hf_dependency_and_verification(self):
        index = self.root/'model.safetensors.index.json'
        index.write_text(json.dumps({'weight_map':{'a':self.file.name}}))
        parent = self.add(index)
        self.assertEqual(parent['missing'],1)
        x = self.add()
        self.assertEqual(self.a.page(query='index.json')['items'][0]['missing'],0)
        self.runjob('trash','failed',ident=x['id'])
        self.runjob('verify',ident=x['id'])
        self.assertEqual(self.a.page(query='.gguf')['items'][0]['verification']['valid'],1)
        self.runjob('trash',ident=parent['id'])
        self.runjob('trash',ident=x['id'])
        self.runjob('purge',ident=x['id'],confirm=x['id'])
        with self.a.db() as db:
            self.assertEqual(db.execute("SELECT id FROM tombstones").fetchone()[0],x['id'])
            self.assertFalse(db.execute("SELECT * FROM verification").fetchone())

    def test_zero_and_trailing_hole(self):
        self.file.write_bytes(bytes(ma.CHUNK*2))
        x = self.add()
        self.assertEqual(self.a.blob(x['sha']).stat().st_size,ma.CHUNK*2)
        self.runjob('verify',ident=x['id'])

    def test_version_reopen(self):
        x = self.add()
        self.file.write_bytes(b'second')
        self.add()
        fresh = ma.Assets(self.app.path.parent)
        self.assertEqual(fresh.page()['items'][0]['versions'],2)
        self.assertTrue(fresh.blob(x['sha']).exists())
        with self.a.db() as db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaises(ValueError):
            ma.Assets(self.app.path.parent)

    def test_review_pagination(self):
        token = self.select(*([self.file]*41))
        self.assertEqual(len(self.a.preview(token)['files']),40)
        self.assertEqual(self.a.preview(token,40)['files'],[dict(name=self.file.name,size=35)])
        self.a.cancel(token)
        with self.assertRaises(ValueError):
            self.a.preview(token)

    def test_symlink_exclusion(self):
        link = self.root/'pointer.gguf'
        try:
            link.symlink_to(self.file)
        except OSError:
            self.skipTest('OS does not grant symbolic link creation')
        with patch.object(ma,'pick',return_value=[link]):
            self.assertEqual(self.runjob('files','empty')['failed'],1)
