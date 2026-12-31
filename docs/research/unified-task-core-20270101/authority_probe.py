"""SYNTHETIC architecture experiment. No production code, credentials, process launch, network or device I/O."""
import sqlite3, tempfile, hashlib, json, uuid, unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier

SCHEMA = '''
CREATE TABLE tasks(id TEXT PRIMARY KEY, project TEXT NOT NULL, spec_hash TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('queued','running','unknown','review','accepted','failed','cancelled')),
 attempt TEXT, output_hash TEXT);
CREATE TABLE attempts(id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id), node TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('running','unknown','complete','stopped')));
CREATE TABLE leases(resource TEXT PRIMARY KEY, attempt TEXT NOT NULL REFERENCES attempts(id));
CREATE TABLE events(seq INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id), action TEXT NOT NULL);
CREATE TABLE approvals(task TEXT PRIMARY KEY REFERENCES tasks(id), output_hash TEXT NOT NULL);
'''
class Ledger:
 def __init__(self, path): self.path=path
 def connect(self):
  db=sqlite3.connect(self.path,timeout=10,isolation_level=None);db.execute('PRAGMA foreign_keys=ON');return db
 @contextmanager
 def tx(self):
  db=self.connect()
  try:
   db.execute('BEGIN IMMEDIATE');yield db;db.commit()
  except BaseException:db.rollback();raise
  finally:db.close()
 def init(self):
  with self.connect() as d:d.executescript(SCHEMA)
 def submit(self,id,project,spec):
  h=hashlib.sha256(json.dumps(spec,sort_keys=True).encode()).hexdigest()
  with self.tx() as d:
   old=d.execute('SELECT project,spec_hash FROM tasks WHERE id=?',(id,)).fetchone()
   if old:
    if old!=(project,h):raise ValueError('conflict')
    return id
   d.execute("INSERT INTO tasks VALUES(?,?,?,'queued',NULL,NULL)",(id,project,h));d.execute("INSERT INTO events(task,action) VALUES(?,'queued')",(id,))
  return id
 def claim(self,id,node,resources):
  if not resources or len(resources)!=len(set(resources)):raise ValueError('resources')
  attempt=uuid.uuid4().hex
  with self.tx() as d:
   row=d.execute('SELECT state FROM tasks WHERE id=?',(id,)).fetchone()
   if row!=('queued',):return None
   if any(d.execute('SELECT 1 FROM leases WHERE resource=?',(r,)).fetchone() for r in resources):return None
   d.execute("INSERT INTO attempts VALUES(?,?,?,'running')",(attempt,id,node))
   d.executemany('INSERT INTO leases VALUES(?,?)',[(r,attempt) for r in sorted(resources)])
   d.execute("UPDATE tasks SET state='running',attempt=? WHERE id=?",(attempt,id));d.execute("INSERT INTO events(task,action) VALUES(?,'running')",(id,))
  return attempt
 def lose(self,id,attempt):
  with self.tx() as d:
   if d.execute('SELECT state,attempt FROM tasks WHERE id=?',(id,)).fetchone()!=('running',attempt):raise ValueError('stale')
   d.execute("UPDATE tasks SET state='unknown' WHERE id=?",(id,));d.execute("UPDATE attempts SET state='unknown' WHERE id=?",(attempt,));d.execute("INSERT INTO events(task,action) VALUES(?,'unknown')",(id,))
 def reconcile(self,id,attempt,proof):
  # Synthetic proof fixture, NOT a trust/authentication implementation.
  if proof != ('confirmed-stopped',id,attempt):raise ValueError('no exact proof')
  with self.tx() as d:
   if d.execute('SELECT state,attempt FROM tasks WHERE id=?',(id,)).fetchone()!=('unknown',attempt):raise ValueError('stale')
   d.execute("UPDATE attempts SET state='stopped' WHERE id=?",(attempt,));d.execute('DELETE FROM leases WHERE attempt=?',(attempt,));d.execute("UPDATE tasks SET state='failed' WHERE id=?",(id,));d.execute("INSERT INTO events(task,action) VALUES(?,'failed')",(id,))
 def finish(self,id,attempt,body):
  h=hashlib.sha256(body).hexdigest()
  with self.tx() as d:
   if d.execute('SELECT state,attempt FROM tasks WHERE id=?',(id,)).fetchone()!=('running',attempt):raise ValueError('stale')
   d.execute("UPDATE attempts SET state='complete' WHERE id=?",(attempt,));d.execute('DELETE FROM leases WHERE attempt=?',(attempt,));d.execute("UPDATE tasks SET state='review',output_hash=? WHERE id=?",(h,id));d.execute("INSERT INTO events(task,action) VALUES(?,'review')",(id,))
  return h
 def accept(self,id,h):
  with self.tx() as d:
   if d.execute('SELECT state,output_hash FROM tasks WHERE id=?',(id,)).fetchone()!=('review',h):raise ValueError('invalid review')
   d.execute('INSERT INTO approvals VALUES(?,?)',(id,h));d.execute("UPDATE tasks SET state='accepted' WHERE id=?",(id,));d.execute("INSERT INTO events(task,action) VALUES(?,'accepted')",(id,))
 def state(self,id):
  with self.connect() as d:return d.execute('SELECT state FROM tasks WHERE id=?',(id,)).fetchone()[0]
 def leases(self):
  with self.connect() as d:return d.execute('SELECT resource,attempt FROM leases ORDER BY resource').fetchall()
class Checks(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.l=Ledger(Path(self.tmp.name)/'lab.sqlite3');self.l.init()
 def add(self,*ids):
  for id in ids:self.l.submit(id,'synthetic',{'goal':id})
 def test_idempotence_and_conflict(self):
  self.add('a');self.add('a')
  with self.assertRaises(ValueError):self.l.submit('a','other',{'goal':'a'})
  with self.assertRaises(ValueError):self.l.submit('a','synthetic',{'goal':'changed'})
  with self.l.connect() as d:self.assertEqual(d.execute('SELECT count(*) FROM tasks').fetchone(),(1,))
 def test_concurrent_three_origins_share_gpu(self):
  self.add('old-cli','studio','installer');barrier=Barrier(3)
  def work(t):barrier.wait();return self.l.claim(t,t,['gpu:0','ollama:owner'])
  with ThreadPoolExecutor(3) as p:results=list(p.map(work,['old-cli','studio','installer']))
  self.assertEqual(sum(bool(x) for x in results),1);self.assertEqual(len(self.l.leases()),2)
 def test_cpu_independent(self):
  self.add('gpu','cpu');self.assertTrue(self.l.claim('gpu','local',['gpu:0']));self.assertTrue(self.l.claim('cpu','local',['cpu:1']))
 def test_multi_resource_atomic(self):
  self.add('held','other');self.l.claim('held','local',['gpu:0']);self.assertIsNone(self.l.claim('other','local',['cpu:1','gpu:0']));self.assertEqual([r for r,_ in self.l.leases()],['gpu:0'])
 def test_unknown_survives_reopen_and_blocks(self):
  self.add('a','b');a=self.l.claim('a','local',['gpu:0']);self.l.lose('a',a);reopen=Ledger(self.l.path);self.assertEqual(reopen.state('a'),'unknown');self.assertIsNone(reopen.claim('b','other',['gpu:0']));self.assertIsNone(reopen.claim('a','other',['gpu:0']))
 def test_bad_proof_denied_then_valid_releases(self):
  self.add('a','b');a=self.l.claim('a','local',['gpu:0']);self.l.lose('a',a)
  with self.assertRaises(ValueError):self.l.reconcile('a',a,('confirmed-stopped','other',a))
  self.assertIsNone(self.l.claim('b','other',['gpu:0']));self.l.reconcile('a',a,('confirmed-stopped','a',a));self.assertTrue(self.l.claim('b','other',['gpu:0']))
 def test_late_completion_cannot_change_new_task(self):
  self.add('a','b');a=self.l.claim('a','local',['gpu:0']);self.l.lose('a',a);self.l.reconcile('a',a,('confirmed-stopped','a',a));b=self.l.claim('b','other',['gpu:0']);
  with self.assertRaises(ValueError):self.l.finish('a',a,b'late')
  self.assertEqual(self.l.leases(),[('gpu:0',b)]);self.assertEqual(self.l.state('b'),'running')
 def test_execution_and_acceptance_separate(self):
  self.add('a');a=self.l.claim('a','local',['cpu:1']);h=self.l.finish('a',a,b'output');self.assertEqual(self.l.state('a'),'review')
  with self.assertRaises(ValueError):self.l.accept('a','wrong')
  self.l.accept('a',h);self.assertEqual(self.l.state('a'),'accepted')
 def test_duplicate_claim_cannot_spawn_second_attempt(self):
  self.add('a');barrier=Barrier(2)
  def work(r):barrier.wait();return self.l.claim('a','local',[r])
  with ThreadPoolExecutor(2) as p:results=list(p.map(work,['cpu:1','cpu:2']))
  self.assertEqual(sum(bool(x) for x in results),1)
if __name__=='__main__':unittest.main(verbosity=2)
