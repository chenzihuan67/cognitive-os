import json, tempfile, unittest
from pathlib import Path
from probe import Lab

class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.base=Path(self.tmp.name)
        self.source=self.base/'sample.csv'; self.source.write_text('id,amount\n00071,5\n71,8\n00071,\n未知,\n',encoding='utf-8')
        self.root=self.base/'lab'; self.lab=Lab(self.root)
        self.lab.approve('table',self.lab.discover('table'))
    def tearDown(self): self.lab.close(); self.tmp.cleanup()
    def new(self,id='a',tool='table',source=None):
        self.lab.submit(id,tool,source or self.source); return self.lab.claim(id)
    def test_report(self):
        t=self.new(); self.assertEqual(self.lab.execute('a',t),'verified')
        self.assertEqual(json.loads(self.lab.read_result('a')),{'00071':[5,1],'71':[8,0],'未知':[0,1]})
    def test_image(self):
        p=self.base/'input.ppm'; p.write_bytes(b'P6\n4 2\n255\n'+bytes(range(24)))
        self.lab.approve('image',self.lab.discover('image')); t=self.new(tool='image',source=p)
        self.assertEqual(self.lab.execute('a',t),'verified'); self.assertTrue(self.lab.read_result('a').startswith(b'\x89PNG'))
    def test_discovery_not_approval(self):
        self.lab.revoke('table'); self.lab.discover('table')
        with self.assertRaises(ValueError): self.lab.submit('a','table',self.source)
    def test_wrong_revision(self):
        with self.assertRaises(ValueError): self.lab.approve('table','wrong')
    def test_repeat_and_conflict(self):
        self.lab.submit('a','table',self.source); self.lab.submit('a','table',self.source)
        self.assertEqual(self.lab.db.execute('select count(*) from jobs').fetchone()[0],1)
        self.source.write_text('id,amount\nx,2\n')
        with self.assertRaises(ValueError): self.lab.submit('a','table',self.source)
    def test_two_claimants(self):
        self.lab.submit('a','table',self.source); other=Lab(self.root)
        try: self.assertIsNotNone(self.lab.claim('a')); self.assertIsNone(other.claim('a'))
        finally: other.close()
    def test_independent_tasks(self):
        a=self.new('a'); b=self.new('b'); self.assertNotEqual(a,b)
        self.assertEqual(self.lab.execute('b',b),'verified'); self.assertEqual(self.lab.execute('a',a),'verified')
    def test_revoke_queued(self):
        self.lab.submit('a','table',self.source); self.lab.revoke('table')
        with self.assertRaises(ValueError): self.lab.claim('a')
    def test_revoke_before_publish(self):
        t=self.new(); self.assertEqual(self.lab.execute('a',t,'revoke'),'failed')
        with self.assertRaises(ValueError): self.lab.read_result('a')
    def test_revoke_after_publish(self):
        t=self.new(); self.lab.execute('a',t); self.lab.revoke('table')
        self.assertEqual(json.loads(self.lab.read_result('a'))['71'],[8,0])
    def test_reapproval_not_revival(self):
        self.lab.submit('a','table',self.source); self.lab.revoke('table')
        self.lab.approve('table',self.lab.discover('table'))
        with self.assertRaises(ValueError): self.lab.claim('a')
        t=self.new('b'); self.assertEqual(self.lab.execute('b',t),'verified')
    def test_duplicate_execution(self):
        t=self.new(); self.lab.execute('a',t,'crash')
        with self.assertRaises(ValueError): self.lab.execute('a',t)
        self.assertEqual(self.lab.row('a')['state'],'executing')
    def test_corrupt_input(self):
        self.lab.submit('a','table',self.source); (self.root/self.lab.row('a')['folder']/'input').write_text('bad')
        with self.assertRaises(ValueError): self.lab.claim('a')
    def test_empty_success(self):
        t=self.new(); self.assertEqual(self.lab.execute('a',t,'empty'),'failed')
        self.assertIsNone(self.lab.row('a')['result'])
    def test_timeout(self):
        t=self.new(); self.assertEqual(self.lab.execute('a',t,'timeout'),'failed')
        self.assertEqual(self.lab.row('a')['error'],'TimeoutExpired')
    def test_crash_reopen(self):
        t=self.new(); self.lab.execute('a',t,'crash'); self.lab.close(); self.lab=Lab(self.root)
        self.assertIsNone(self.lab.claim('a'))
        with self.assertRaises(ValueError): self.lab.read_result('a')
        with self.assertRaises(ValueError): self.lab.recover('a')
        self.lab.recover('a',True)
        with self.assertRaises(ValueError): self.lab.execute('a',t)
    def test_corrupt_result(self):
        t=self.new(); self.lab.execute('a',t)
        (self.root/self.lab.row('a')['folder']/'report.json').write_text('bad')
        with self.assertRaises(ValueError): self.lab.read_result('a')
    def test_old_result_not_reexecuted(self):
        t=self.new(); self.lab.execute('a',t)
        self.lab.submit('a','table',self.source); self.assertIsNone(self.lab.claim('a'))
        self.assertEqual(self.lab.row('a')['token'],t)

if __name__=='__main__': unittest.main(verbosity=2)
