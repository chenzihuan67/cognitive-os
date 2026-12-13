import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from cognitive_os.vault_candidate import Vault,inspect,raw,hashfile
from cognitive_os.vault_incremental import pack,materialize,load_chain

class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.source=self.root/'source'
        self.source.mkdir()
        (self.source/'a').write_bytes(b'unchanged')
        (self.source/'b').write_bytes(b'first')
        self.v=Vault(self.root/'vault')
        self.v.ingest('a','private',self.source)
        self.snap=self.root/'snap'
        self.anchor=self.v.backup(self.snap)
        self.base=self.root/'base'
        self.first=pack(self.snap,self.anchor,self.base)
        self.chain=[(self.base,self.first['layer_sha256'])]
    def tearDown(self):
        self.v.close()
        self.tmp.cleanup()
    def second(self):
        (self.source/'b').write_bytes(b'second')
        self.v.ingest('b','private',self.source,previous='a')
        self.v.note('method','m',{'value':'new'})
        dst=self.root/'snap2'
        h=self.v.backup(dst)
        layer=self.root/'delta'
        r=pack(dst,h,layer,self.chain)
        return dst,h,layer,r
    def test_incremental_restore_without_source(self):
        snap,h,layer,r=self.second()
        self.assertEqual(self.first['new_blobs'],3)
        # One new content object and one new SQLite snapshot, not all payloads.
        self.assertEqual(r['new_blobs'],2)
        expected=inspect(snap,h)
        head=self.v.history()['head']
        self.v.close()
        shutil.rmtree(self.root/'vault')
        shutil.rmtree(self.snap);shutil.rmtree(snap)
        dst=self.root/'recovered'
        actual=materialize([*self.chain,(layer,r['layer_sha256'])],dst,head,[])
        self.assertEqual(actual,expected)
        self.assertEqual(inspect(dst,h),expected)
        with self.assertRaises(ValueError):Vault(dst)
    def test_missing_parent(self):
        _,_,layer,r=self.second()
        with self.assertRaisesRegex(ValueError,'parent order'):
            load_chain([(layer,r['layer_sha256'])])
    def test_parent_damage(self):
        _,_,layer,r=self.second()
        next((self.base/'blobs').iterdir()).write_bytes(b'bad')
        with self.assertRaises(ValueError):materialize([*self.chain,(layer,r['layer_sha256'])],self.root/'out',self.v.history()['head'],[])
        self.assertFalse((self.root/'out').exists())
    def test_extra_blob(self):
        (self.base/'blobs'/'extra').write_bytes(b'extra')
        with self.assertRaises(ValueError):load_chain(self.chain)
    def test_wrong_anchor(self):
        with self.assertRaises(ValueError):load_chain([(self.base,'0'*64)])
    def test_stale_latest_head(self):
        self.v.note('method','m',1)
        with self.assertRaisesRegex(ValueError,'newer snapshot'):
            materialize(self.chain,self.root/'out',self.v.history()['head'],[])
        self.assertFalse((self.root/'out').exists())
    def test_withdrawal_snapshot(self):
        self.v.withdraw('a')
        s=self.root/'after';h=self.v.backup(s)
        l=self.root/'delta';r=pack(s,h,l,self.chain)
        chain=[*self.chain,(l,r['layer_sha256'])]
        with self.assertRaises(ValueError):materialize(chain,self.root/'out',self.v.history()['head'],[])
        m=materialize(chain,self.root/'out',self.v.history()['head'],['a'])
        self.assertEqual(m['batches'],[])
        # Parent data remains; this is not deletion or retention enforcement.
        self.assertEqual(len(list((self.base/'blobs').iterdir())),3)
    def test_divergent_history(self):
        other=Vault(self.root/'other')
        try:
            other.ingest('different','private',self.source)
            s=self.root/'unrelated';h=other.backup(s)
            with self.assertRaisesRegex(ValueError,'not a continuation'):
                pack(s,h,self.root/'no',self.chain)
        finally:other.close()
    def test_interrupted_pack(self):
        self.v.note('method','m',1)
        s=self.root/'snap2';h=self.v.backup(s)
        d=self.root/'broken'
        with patch('cognitive_os.vault_incremental.copy',side_effect=OSError('injected')):
            with self.assertRaises(OSError):pack(s,h,d,self.chain)
        self.assertTrue((d/'INCOMPLETE').exists())
        with self.assertRaises(ValueError):load_chain([*self.chain,(d,'0'*64)])
        load_chain(self.chain)
    def test_interrupted_restore(self):
        d=self.root/'broken'
        with patch('cognitive_os.vault_incremental.copy',side_effect=OSError('injected')):
            with self.assertRaises(OSError):materialize(self.chain,d,self.v.history()['head'],[])
        self.assertTrue((d/'INCOMPLETE').exists())
        with self.assertRaises(ValueError):Vault(d)
    def test_overlap(self):
        with self.assertRaises(ValueError):pack(self.snap,self.anchor,self.snap/'nested')
        with self.assertRaises(ValueError):materialize(self.chain,self.base/'nested',self.v.history()['head'],[])
        self.assertFalse((self.base/"nested").exists())
    def test_manifest_reference_mutation(self):
        p=self.base/'index.json'
        m=json.loads(p.read_bytes())
        m['snapshot']['files']['../outside']='0'*64
        m['snapshot_sha256']=hashlib.sha256(raw(m['snapshot'])).hexdigest()
        p.write_bytes(raw(m))
        with self.assertRaises(ValueError):load_chain([(self.base,hashfile(p))])

    def test_scope_separation(self):
        self.v.ingest('project','project',self.source)
        s=self.root/'both';h=self.v.backup(s)
        d=self.root/'delta';r=pack(s,h,d,self.chain)
        self.assertEqual(r['new_blobs'],3)
        self.assertEqual(len(list((d/'blobs').glob('object-project-*'))),2)
        out=materialize([*self.chain,(d,r['layer_sha256'])],self.root/'out',self.v.history()['head'],[])
        self.assertEqual({b['scope'] for b in out['batches']},{'private','project'})

    def test_failed_final_validation_keeps_marker(self):
        self.v.note('method','m',1)
        s=self.root/'snap2';h=self.v.backup(s)
        d=self.root/'broken'
        original=load_chain
        def fail(parents,**kw):
            if kw.get('_pending_final'):raise ValueError('injected final validation failure')
            return original(parents,**kw)
        with patch('cognitive_os.vault_incremental.load_chain',side_effect=fail):
            with self.assertRaises(ValueError):pack(s,h,d,self.chain)
        self.assertTrue((d/'INCOMPLETE').is_file())
        with self.assertRaises(ValueError):load_chain([*self.chain,(d,hashfile(d/'index.json'))])

    def test_cli_materialize(self):
        chain=self.root/'chain.json'
        chain.write_bytes(raw([{'path':str(p),'sha256':h} for p,h in self.chain]))
        latest=self.root/'latest.json'
        latest.write_bytes(raw({'head':self.v.history()['head'],'withdrawn':[]}))
        out=self.root/'out'
        base=[sys.executable,'-m','cognitive_os.vault_incremental']
        args=['materialize',str(chain),str(out),str(latest)]
        p=subprocess.run(base+args,capture_output=True,text=True,timeout=10)
        self.assertNotEqual(p.returncode,0)
        self.assertFalse(out.exists())
        p=subprocess.run(base+['--research-copy']+args,capture_output=True,text=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['mode'],'isolated-review-only')
        self.assertEqual(inspect(out,self.anchor),inspect(self.snap,self.anchor))
