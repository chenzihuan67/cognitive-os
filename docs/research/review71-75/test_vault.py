import hashlib,json,subprocess,sys,tempfile,unittest,shutil
from pathlib import Path
from vault_probe import Vault,inspect,restore_isolated,sha

class Tests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.base=Path(self.t.name);self.root=self.base/'vault';self.v=Vault(self.root)
        self.a=self.base/'中文';self.a.mkdir();self.a=self.a/'同名.bin';self.a.write_bytes(b'abc')
        self.b=self.base/'日本語';self.b.mkdir();self.b=self.b/'同名.bin';self.b.write_bytes(b'abc')
    def tearDown(self):self.v.close();self.t.cleanup()
    def test_occurrences(self):
        m=self.v.ingest('one','private',[self.a,self.b]);self.assertEqual(len(m['entries']),2);self.assertNotEqual(m['entries'][0]['occurrence'],m['entries'][1]['occurrence']);self.assertEqual(len(list((self.root/'objects/private').iterdir())),1);self.assertEqual(self.a.read_bytes(),b'abc')
    def test_scope(self):
        self.v.ingest('a','private',[self.a]);self.v.ingest('b','project',[self.b]);self.assertEqual(len(list((self.root/'objects').glob('*/*'))),2)
    def test_retry_conflict(self):
        m=self.v.ingest('one','private',[self.a]);self.assertEqual(m,self.v.ingest('one','private',[self.a]));self.a.write_bytes(b'other')
        with self.assertRaises(ValueError):self.v.ingest('one','private',[self.a])
        self.assertEqual(self.v.read('one',0),b'abc')
    def test_full(self):
        with self.assertRaises(OSError):self.v.ingest('one','private',[self.a],'full')
        self.assertEqual(self.v.list(),[]);self.assertEqual(self.a.read_bytes(),b'abc')
    def test_changed(self):
        with self.assertRaises(ValueError):self.v.ingest('one','private',[self.a],lambda:self.a.write_bytes(b'changed'))
        self.assertEqual(self.v.list(),[])
    def test_kill_before(self):
        self.v.close();p=subprocess.run([sys.executable,str(Path(__file__).with_name('vault_probe.py')),str(self.root),str(self.a),'before']);self.assertEqual(p.returncode,71);self.v=Vault(self.root);self.assertEqual(self.v.list(),[]);self.assertEqual(len(list((self.root/'manifests').iterdir())),1);self.v.ingest('crash','private',[self.a]);self.assertEqual(len(self.v.list()),1)
    def test_kill_after(self):
        self.v.close();p=subprocess.run([sys.executable,str(Path(__file__).with_name('vault_probe.py')),str(self.root),str(self.a),'after']);self.assertEqual(p.returncode,72);self.v=Vault(self.root);self.assertEqual(self.v.read('crash',0),b'abc');self.v.ingest('crash','private',[self.a]);self.assertEqual(len(self.v.list()),1)
    def test_damage(self):
        m=self.v.ingest('one','private',[self.a]);p=self.root/'objects/private'/m['entries'][0]['sha256'];p.write_bytes(b'bad')
        with self.assertRaises(ValueError):self.v.read('one',0)
        with self.assertRaises(ValueError):self.v.export(self.base/'copy')
    def test_export_independent(self):
        self.v.ingest('one','private',[self.a,self.b]);dst=self.base/'copy';m=self.v.export(dst);self.v.close();shutil.rmtree(self.root);self.assertEqual(inspect(dst),m);self.v=Vault(self.root)
    def test_withdraw(self):
        self.v.ingest('one','private',[self.a]);old=self.base/'old';self.v.export(old);self.v.withdraw('one');self.assertEqual(self.v.list(),[]);new=self.base/'new';self.v.export(new);self.assertEqual(inspect(new)['withdrawn'],['one']);self.assertEqual(inspect(old)['mode'],'isolated-review-only')
        with self.assertRaises(ValueError):self.v.ingest('one','private',[self.a])
    def test_bad_export(self):
        self.v.ingest('one','private',[self.a]);dst=self.base/'copy';self.v.export(dst);next((dst/'objects').glob('*/*')).write_bytes(b'bad')
        with self.assertRaises(ValueError):inspect(dst)
    def test_extra_payload(self):
        self.v.ingest('one','private',[self.a]);dst=self.base/'copy';self.v.export(dst);(dst/'objects'/'extra').write_bytes(b'x')
        with self.assertRaises(ValueError):inspect(dst)
    def test_path(self):
        for id in ('../bad','a/b',''):
            with self.assertRaises(ValueError):self.v.ingest(id,'private',[self.a])
        p=self.base/'link';p.symlink_to(self.a)
        with self.assertRaises(ValueError):self.v.ingest('one','private',[p])
    def test_manifest_corruption(self):
        self.v.ingest('one','private',[self.a]);next((self.root/'manifests').iterdir()).write_bytes(b'bad')
        with self.assertRaises(ValueError):self.v.list()
    def test_missing_payload(self):
        self.v.ingest('one','private',[self.a]);next((self.root/'objects/private').iterdir()).unlink()
        with self.assertRaises(FileNotFoundError):self.v.read('one',0)
    def test_partial_batch(self):
        with self.assertRaises(ValueError):self.v.ingest('one','private',[self.a,self.base/'missing'])
        self.assertEqual(self.v.list(),[]);self.assertEqual(self.a.read_bytes(),b'abc')
    def test_restore(self):
        self.v.ingest('one','private',[self.a,self.b]);src=self.base/'export';self.v.export(src);md=sha(src/'manifest.json');self.v.close();shutil.rmtree(self.root)
        dst=self.base/'restored';m=restore_isolated(src,dst,md);shutil.rmtree(src);self.assertEqual(inspect(dst),m);self.assertEqual(m['mode'],'isolated-review-only');self.v=Vault(self.root)
    def test_stale_restore(self):
        self.v.ingest('one','private',[self.a]);src=self.base/'export';self.v.export(src);md=sha(src/'manifest.json');self.v.withdraw('one')
        with self.assertRaises(ValueError):restore_isolated(src,self.base/'restore',md,['one'])
        self.assertFalse((self.base/'restore').exists())
    def test_bad_manifest_digest(self):
        self.v.ingest('one','private',[self.a]);src=self.base/'export';self.v.export(src);md=sha(src/'manifest.json');m=json.loads((src/'manifest.json').read_text());m['batches'][0]['entries'][0]['name']='changed';(src/'manifest.json').write_text(json.dumps(m))
        with self.assertRaises(ValueError):restore_isolated(src,self.base/'restore',md)
    def test_large(self):
        p=self.base/'large.unknown'
        with p.open('wb') as f:
            for i in range(64):f.write(bytes([i])*1048576)
        m=self.v.ingest('large','private',[p]);e=m['entries'][0];self.assertEqual(e['bytes'],64*1048576);self.assertEqual(e['sha256'],sha(p));self.assertEqual(sha(self.root/'objects/private'/e['sha256']),sha(p))
    def test_bulk(self):
        d=self.base/'bulk';d.mkdir();paths=[]
        for i in range(1000):
            p=d/f'{i:04}.unknown';p.write_bytes((str(i%100)*1024).encode());paths.append(p)
        m=self.v.ingest('bulk','private',paths);self.assertEqual(len(m['entries']),1000);self.assertEqual(len(list((self.root/'objects/private').iterdir())),100)
        for i,p in enumerate(paths):self.assertEqual(self.v.read('bulk',i),p.read_bytes())
        dst=self.base/'bulkexport';self.v.export(dst);self.assertEqual(len(inspect(dst)['files']),100)

if __name__=='__main__':unittest.main(verbosity=2)
