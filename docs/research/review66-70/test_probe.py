import hashlib, json, multiprocessing as mp, sqlite3, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from probe import Ledger,generate,loaded

class Fixture(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        self.reply({'models':[{'name':'sample','size_vram':7}]} if self.server.mode not in ('unknown','bad_row') else {'models':[{'name':'sample'} if self.server.mode=='unknown' else None]})
    def do_POST(self):
        p=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        mode=self.server.mode
        if mode=='timeout':time.sleep(.6)
        if mode=='truncated':
            b=b'{"model":"sample","done":true,"response":"ok"}';self.send_response(200);self.send_header('Content-Length',str(len(b)+1));self.end_headers();self.wfile.write(b);return
        if mode=='redirect':self.send_response(302);self.send_header('Location','/other');self.end_headers();return
        self.reply({'model':p['model'] if mode!='wrong' else 'other','done':mode!='partial','response':'fixture output' if mode!='large' else 'x'*70000})
    def reply(self,value):
        b=json.dumps(value).encode()
        try:
            self.send_response(200);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
        except OSError:pass

def claim_worker(path,gate,out,hold):
    l=Ledger(path);gate.wait();result=l.claim(True);out.put(result)
    if hold:time.sleep(60)
    l.close()

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'jobs.db';self.l=Ledger(self.path)
    def tearDown(self):self.l.close();self.tmp.cleanup()
    def test_http(self):
        s=ThreadingHTTPServer(('127.0.0.1',0),Fixture);s.mode='ok';t=threading.Thread(target=s.serve_forever,daemon=True);t.start();p=s.server_port
        try:
            self.assertEqual(generate(p,'sample','synthetic'),'fixture output');self.assertEqual(loaded(p),{'sample':7})
            for mode in ('wrong','partial','large','redirect','truncated','timeout'):
                s.mode=mode
                with self.subTest(mode=mode),self.assertRaises((ValueError,TimeoutError)):generate(p,'sample','synthetic')
            for mode in ('unknown','bad_row'):
                s.mode=mode
                with self.subTest(mode=mode),self.assertRaises(ValueError):loaded(p)
        finally:s.shutdown();s.server_close();t.join()
    def test_http_with_lease(self):
        s=ThreadingHTTPServer(('127.0.0.1',0),Fixture);s.mode='ok';t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
        try:
            self.l.submit('first',1,1);self.l.submit('next',1,1)
            id,token=self.l.claim(True);self.assertEqual(id,'first');self.assertEqual(generate(s.server_port,'sample','synthetic'),'fixture output')
            self.assertTrue(self.l.finish(id,token,True));id,token=self.l.claim(True);self.assertEqual(id,'next')
            self.l.submit('third',1,1);s.mode='timeout'
            with self.assertRaises(TimeoutError):generate(s.server_port,'sample','synthetic')
            self.assertTrue(self.l.unknown(id,token));self.assertIsNone(self.l.claim(True))
            with self.assertRaises(ValueError):self.l.finish(id,token)
            # Fixture shutdown/reconciliation is outside the ledger, not inferred from HTTP timeout.
        finally:s.shutdown();s.server_close();t.join()
    def test_cpu_bypass_and_external_gpu(self):
        self.l.submit('gpu',1,1,10);self.l.submit('cpu',2,0)
        self.assertEqual(self.l.claim(None)[0],'cpu');self.assertIsNone(self.l.claim(False));self.assertEqual(self.l.claim(True)[0],'gpu')
    def test_priority_capacity(self):
        self.l.submit('low',3,0);self.l.submit('high',3,0,10)
        id,t=self.l.claim(True);self.assertEqual(id,'high');self.assertIsNone(self.l.claim(True))
        self.assertFalse(self.l.finish(id,'wrong',True));self.assertTrue(self.l.finish(id,t,True));self.assertEqual(self.l.claim(True)[0],'low')
    def test_invalid_requests(self):
        for c,g in [(0,0),(-1,0),(1,2),(5,0),(True,0)]:
            with self.assertRaises(ValueError):self.l.submit('bad',c,g)
    def test_multiprocess_exclusive(self):
        self.l.submit('a',1,1);self.l.submit('b',1,1)
        ctx=mp.get_context('spawn');gate=ctx.Event();out=ctx.Queue();ps=[ctx.Process(target=claim_worker,args=(self.path,gate,out,False)) for _ in range(6)]
        try:
            for p in ps:p.start()
            gate.set();results=[out.get(timeout=10) for _ in ps]
            self.assertEqual(sum(r is not None for r in results),1)
            for p in ps:p.join(10);self.assertEqual(p.exitcode,0)
        finally:
            for p in ps:
                if p.is_alive():p.kill();p.join()
            out.close();out.join_thread()
    def test_actual_worker_kill(self):
        self.l.submit('a',1,1);self.l.submit('b',1,1);self.l.submit('cpu',1,0)
        ctx=mp.get_context('spawn');gate=ctx.Event();out=ctx.Queue();p=ctx.Process(target=claim_worker,args=(self.path,gate,out,True));p.start()
        try:
            gate.set();id,t=out.get(timeout=10);self.assertEqual(id,'a');p.kill();p.join(10);self.assertLess(p.exitcode,0)
            self.l.close();self.l=Ledger(self.path);self.assertTrue(self.l.unknown(id,t));self.assertEqual(self.l.claim(True)[0],'cpu');self.assertIsNone(self.l.claim(True))
            with self.assertRaises(ValueError):self.l.finish(id,t)
            self.assertTrue(self.l.finish(id,t,True));self.assertEqual(self.l.claim(True)[0],'b');self.assertFalse(self.l.finish(id,t,True))
        finally:
            if p.is_alive():p.kill();p.join()
            out.close();out.join_thread()
    def test_legacy(self):
        old=self.path.with_name('legacy.db');c=sqlite3.connect(old);c.executescript("PRAGMA user_version=1; CREATE TABLE jobs(id TEXT PRIMARY KEY,project TEXT,argv TEXT,state TEXT,created_at TEXT,started_at TEXT,finished_at TEXT,exit_code INTEGER,error TEXT); CREATE TABLE task_reviews(job TEXT,revision INTEGER,body TEXT,PRIMARY KEY(job,revision));")
        for state in ('pending','running','succeeded','failed','cancelled','interrupted'):c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)',(state,'sample','[]',state,'t',None,None,None,None))
        c.execute('INSERT INTO task_reviews VALUES(?,?,?)',('succeeded',1,'{"outcome":"partial"}'));c.commit();c.close()
        before=hashlib.sha256(old.read_bytes()).hexdigest();self.assertEqual(self.l.import_legacy(old),(6,1));self.assertEqual(self.l.import_legacy(old),(6,1));self.assertEqual(before,hashlib.sha256(old.read_bytes()).hexdigest());self.assertEqual(self.l.db.execute('SELECT COUNT(*) FROM legacy').fetchone()[0],6);self.assertIsNone(self.l.claim(True))
        c=sqlite3.connect(old);c.execute("UPDATE jobs SET error='changed' WHERE id='failed'");c.commit();c.close()
        with self.assertRaises(ValueError):self.l.import_legacy(old)
    def test_unknown_schema(self):
        old=self.path.with_name('legacy.db');c=sqlite3.connect(old);c.execute('PRAGMA user_version=2');c.close()
        with self.assertRaises(ValueError):self.l.import_legacy(old)

if __name__=='__main__':unittest.main(verbosity=2)
