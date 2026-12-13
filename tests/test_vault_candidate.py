import tempfile,unittest,shutil,sqlite3,hashlib,json
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from cognitive_os.vault_candidate import Vault,restore,inspect,hashfile

class Checks(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name);self.src=self.root/'source';self.src.mkdir();(self.src/'中文').mkdir();(self.src/'日本語').mkdir();(self.src/'空').mkdir();(self.src/'中文'/'same.bin').write_bytes(b'abc');(self.src/'日本語'/'same.bin').write_bytes(b'abc');(self.src/'unknown.zzz').write_bytes(b'xyz');self.v=Vault(self.root/'vault')
    def tearDown(self):self.v.close();self.t.cleanup()
    def ingest(self):return self.v.ingest('batch','private',self.src)
    def test_ingest(self):
        self.assertEqual(self.ingest(),2);m,h=self.v.manifest('batch');self.assertEqual(len(m['entries']),7);self.assertEqual(len(list((self.v.root/'objects/private').iterdir())),2);self.assertEqual(self.v.verify('batch'),h);self.assertEqual(self.ingest(),0);self.assertEqual((self.src/'中文/same.bin').read_bytes(),b'abc')
    def test_resume(self):
        self.assertEqual(self.v.ingest('batch','private',self.src,1),1);self.assertEqual(self.v.search('private','unknown.zzz'),[]);self.v.close();self.v=Vault(self.root/'vault');self.assertEqual(self.ingest(),1);self.v.verify('batch')
    def test_source_change(self):
        self.v.ingest('batch','private',self.src,1);(self.src/'unknown.zzz').write_bytes(b'changed')
        with self.assertRaises(ValueError):self.ingest()
        self.assertEqual(self.v.search('private','unknown.zzz'),[])
    def test_missing_checkpoint(self):
        self.v.ingest('batch','private',self.src,1);next((self.v.root/'objects/private').iterdir()).unlink()
        with self.assertRaises(ValueError):self.ingest()
    def test_scope(self):
        self.ingest();self.assertEqual(self.v.ingest('other','project',self.src),2);self.assertEqual(len(list((self.v.root/'objects').glob('*/*'))),4)
    def test_search(self):
        self.ingest();self.assertEqual(len(self.v.search('private','中文/same.bin')),1);self.assertFalse(self.v.search('project','中文/same.bin'));self.v.withdraw('batch');self.assertFalse(self.v.search('private','中文/same.bin'))
    def test_withdraw(self):
        self.ingest();self.v.withdraw('batch')
        for f in (self.ingest,lambda:self.v.verify('batch')):
            with self.assertRaises(ValueError):f()
    def test_single_file(self):
        self.assertEqual(self.v.ingest('file','private',self.src/'unknown.zzz'),1);self.v.verify('file')
    def test_failed_publish(self):
        with patch('cognitive_os.vault_candidate.put',side_effect=OSError('injected write failure')):
            with self.assertRaises(OSError):self.ingest()
        self.assertFalse(self.v.search('private','unknown.zzz'));self.assertEqual(self.ingest(),0);self.v.verify('batch')
    def test_corrupt_payload(self):
        self.ingest();next((self.v.root/'objects/private').iterdir()).write_bytes(b'bad')
        with self.assertRaises(ValueError):self.v.verify('batch')
    def test_corrupt_projection(self):
        self.ingest()
        with self.v.c:self.v.c.execute("UPDATE occurrences SET path='changed' WHERE kind='file'")
        with self.assertRaises(ValueError):self.v.verify('batch')
    def test_backup_restore(self):
        self.ingest();self.assertEqual(self.v.note('method','m',{'text':'one'}),1);self.assertEqual(self.v.note('method','m',{'text':'two'}),2);self.v.note('correction','c',{'text':'new'});self.v.note('grant','p',False);self.v.withdraw('unrelated');src=self.root/'backup';h=self.v.backup(src);expected=inspect(src,h);self.v.close();shutil.rmtree(self.root/'vault');dst=self.root/'restore';self.assertEqual(restore(src,dst,h,['unrelated']),expected);shutil.rmtree(src);self.assertEqual(inspect(dst,h),expected)
        with closing(sqlite3.connect(dst/'state.db')) as c:self.assertEqual(c.execute("SELECT version FROM notes WHERE kind='method' ORDER BY version").fetchall(),[(1,),(2,)])
        with self.assertRaises(ValueError):Vault(dst)
        self.v=Vault(self.root/'vault')
    def test_restore_stale(self):
        self.ingest();src=self.root/'backup';h=self.v.backup(src);self.v.withdraw('batch')
        for restrictions in (None,['batch']):
            with self.assertRaises(ValueError):restore(src,self.root/'restore',h,restrictions)
    def test_backup_corrupt(self):
        self.ingest();src=self.root/'backup';h=self.v.backup(src);(src/'state.db').write_bytes(b'bad')
        with self.assertRaises(ValueError):inspect(src,h)
    def test_incomplete(self):
        self.ingest();src=self.root/'backup';h=self.v.backup(src);(src/'INCOMPLETE').touch()
        with self.assertRaises(ValueError):inspect(src,h)
    def test_overlap(self):
        with self.assertRaises(ValueError):self.v.ingest('x','private',self.root)
        with self.assertRaises(ValueError):self.v.backup(self.v.root/'backup')
    def test_symlink(self):
        (self.src/'link').symlink_to(self.src/'unknown.zzz')
        with self.assertRaises(ValueError):self.ingest()
    def test_snapshot_manifest_conflict(self):
        self.ingest();src=self.root/'backup';h=self.v.backup(src)
        with closing(sqlite3.connect(src/'state.db')) as c, c:c.execute("UPDATE requests SET manifest=?",('0'*64,))
        m=json.loads((src/'manifest.json').read_text());m['files']['state.db']=hashfile(src/'state.db')
        from cognitive_os.vault_candidate import raw
        (src/'manifest.json').write_bytes(raw(m))
        with self.assertRaisesRegex(ValueError,'snapshot manifest mismatch'):inspect(src,hashfile(src/'manifest.json'))
    def test_unknown_schema(self):
        self.v.close()
        with closing(sqlite3.connect(self.root/'vault/vault.db')) as c, c:c.execute('PRAGMA user_version=99')
        with self.assertRaises(ValueError):Vault(self.root/'vault')
        with closing(sqlite3.connect(self.root/'vault/vault.db')) as c, c:c.execute('PRAGMA user_version=2')
        self.v=Vault(self.root/'vault')
    def test_bulk(self):
        b=self.root/'bulk';b.mkdir()
        for i in range(1000):(b/f'{i:04}.data').write_bytes(str(i%100).encode())
        self.assertEqual(self.v.ingest('bulk','private',b),100);self.assertEqual(len(self.v.manifest('bulk')[0]['entries']),1001);self.v.verify('bulk');self.assertEqual(len(self.v.search('private','0999.data')),1);h=self.v.backup(self.root/'bulkbackup');self.assertEqual(len(inspect(self.root/'bulkbackup',h)['files']),101)


class CheckpointWindow(unittest.TestCase):
    def test_resume_between_group_commits(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            src=root/'src'
            src.mkdir()
            for i in range(145):
                (src/str(i)).write_bytes(str(i).encode())
            def pause(phase,done,total):
                if done==137:
                    raise InterruptedError('synthetic interruption')
            with closing(Vault(root/'store')) as v:
                with self.assertRaises(InterruptedError):
                    v.ingest('batch','private',src,progress=pause)
                self.assertEqual(v.c.execute('SELECT count(*) FROM staged').fetchone(),(128,))
                self.assertFalse(v.search('private','0'))
            with closing(Vault(root/'store')) as v:
                self.assertEqual(v.ingest('batch','private',src),8)
                self.assertEqual(v.history()['batches'],1)
                v.verify('batch')
if __name__=='__main__':unittest.main(verbosity=2)
