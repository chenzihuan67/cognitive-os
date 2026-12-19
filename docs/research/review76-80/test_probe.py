import tempfile,unittest,sqlite3
from pathlib import Path
from probe import connect,head,event,replay,snapshot,ingest

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.c=connect(self.root/'live.db')
        self.paths=[self.root/str(i) for i in range(4)]
        for i,p in enumerate(self.paths):p.write_bytes(bytes([i])*10000)
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def resume(self,stop=None):return ingest(self.c,self.root/'files','a',self.paths,stop)
    def test_resume(self):
        self.assertEqual(self.resume(2),2);self.assertEqual(self.c.execute('SELECT state FROM requests').fetchone(),('pending',));self.c.close();self.c=connect(self.root/'live.db');self.assertEqual(self.resume(),2);self.assertEqual(self.resume(),0);self.assertEqual(self.c.execute('SELECT state FROM requests').fetchone(),('published',))
    def test_changed(self):
        self.resume(2);self.paths[3].write_bytes(b'changed')
        with self.assertRaises(ValueError):self.resume()
    def test_corrupt_checkpoint(self):
        self.resume(2);(self.root/'files/a-0').write_bytes(b'bad')
        with self.assertRaises(ValueError):self.resume()
    def test_missing_checkpoint(self):
        self.resume(2);(self.root/'files/a-0').unlink()
        with self.assertRaises(ValueError):self.resume()
    def test_snapshot_replay(self):
        self.c.execute('PRAGMA journal_mode=WAL');event(self.c,'method','m',{'version':1});event(self.c,'correction','c','old');event(self.c,'grant','p',True)
        s=snapshot(self.c,self.root/'snap.db');event(self.c,'method','m',{'version':2});event(self.c,'correction','c','new');event(self.c,'withdrawn','b',True);event(self.c,'grant','p',False)
        rows=self.c.execute('SELECT * FROM events WHERE seq>? ORDER BY seq',(s[0],)).fetchall();anchor=head(self.c)
        with connect(self.root/'snap.db') as restored:
            self.assertEqual(head(restored),s);self.assertEqual(replay(restored,rows,anchor),'isolated-review-only');self.assertEqual(restored.execute('SELECT * FROM state ORDER BY kind,id').fetchall(),self.c.execute('SELECT * FROM state ORDER BY kind,id').fetchall())
        restored.close()
    def test_gap(self):
        event(self.c,'method','m',1);snapshot(self.c,self.root/'snap.db');a=event(self.c,'withdrawn','b',True);b=event(self.c,'grant','p',False)
        r=connect(self.root/'snap.db')
        try:
            for rows in ([b],[a],[(a[0],a[1],a[2],'0'*64),b]):
                with self.assertRaises(ValueError):replay(r,rows,head(self.c))
                self.assertEqual(head(r)[0],1)
        finally:r.close()
    def test_unknown_event(self):
        snapshot(self.c,self.root/'snap.db');a=event(self.c,'unknown','x',1);r=connect(self.root/'snap.db')
        try:
            with self.assertRaises(ValueError):replay(r,[a],head(self.c))
        finally:r.close()
    def test_withdrawal(self):
        event(self.c,'withdrawn','b',True)
        with self.assertRaises(ValueError):event(self.c,'withdrawn','b',False)
    def test_snapshot_projection(self):
        event(self.c,'grant','p',True);snapshot(self.c,self.root/'snap.db');r=connect(self.root/'snap.db')
        try:
            with r:r.execute("UPDATE state SET body='false'")
            with self.assertRaises(ValueError):replay(r,[],head(self.c))
        finally:r.close()
    def test_snapshot_history(self):
        event(self.c,'grant','p',True);snapshot(self.c,self.root/'snap.db');r=connect(self.root/'snap.db')
        try:
            with r:r.execute("UPDATE events SET hash=?",('0'*64,))
            with self.assertRaises(ValueError):replay(r,[],head(self.c))
        finally:r.close()
    def test_invalid_batch(self):
        with self.assertRaises(ValueError):ingest(self.c,self.root/'files','../bad',self.paths)
    def test_empty_delta(self):
        event(self.c,'grant','p',True);snapshot(self.c,self.root/'snap.db');event(self.c,'grant','p',False);r=connect(self.root/'snap.db')
        try:
            with self.assertRaises(ValueError):replay(r,[],head(self.c))
        finally:r.close()

if __name__=='__main__':unittest.main(verbosity=2)
