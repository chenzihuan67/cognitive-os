"""Trusted synthetic integration lab. Not a production scheduler or sandbox."""
import contextlib, http.client, json, sqlite3, uuid
from pathlib import Path


def request(port, path, body=None):
    """Fixed loopback fixture; bounded response, no redirects or retries."""
    c = http.client.HTTPConnection('127.0.0.1', port, timeout=0.3)
    try:
        c.request('GET' if body is None else 'POST', path,
                  None if body is None else json.dumps(body),
                  {'Content-Type': 'application/json'})
        r = c.getresponse()
        if r.status != 200: raise ValueError('HTTP status '+str(r.status))
        declared = r.getheader('Content-Length')
        raw = r.read(65537)
        if declared is not None and int(declared) != len(raw): raise ValueError('incomplete or oversized response')
        if len(raw) > 65536: raise ValueError('response too large')
        return json.loads(raw)
    finally: c.close()


def generate(port, model, prompt):
    r = request(port, '/api/generate', dict(model=model,prompt=prompt,stream=False))
    if not isinstance(r,dict) or r.get('model')!=model or r.get('done') is not True or not isinstance(r.get('response'),str) or not r['response'].strip():
        raise ValueError('unverified response')
    return r['response']


def loaded(port):
    r = request(port, '/api/ps')
    if not isinstance(r,dict) or not isinstance(r.get('models'),list): raise ValueError('unknown residency')
    out = {}
    for m in r['models']:
        if not isinstance(m,dict): raise ValueError('unknown residency')
        n=m.get('name'); v=m.get('size_vram')
        if not isinstance(n,str) or not n or n in out or type(v) is not int or v<0: raise ValueError('unknown residency')
        out[n]=v
    return out


class Ledger:
    def __init__(self,path):
        self.db=sqlite3.connect(path,timeout=5,isolation_level=None)
        self.db.executescript('''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,cpu INTEGER,gpu INTEGER,priority INTEGER,state TEXT,token TEXT);
        CREATE TABLE IF NOT EXISTS legacy(id TEXT PRIMARY KEY,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS legacy_reviews(job TEXT,revision INTEGER,body TEXT,PRIMARY KEY(job,revision));''')
    @contextlib.contextmanager
    def tx(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise
    def submit(self,id,cpu,gpu,priority=0):
        if type(cpu) is not int or type(gpu) is not int or cpu<0 or gpu<0 or cpu+gpu==0 or cpu>4 or gpu>1 or type(priority) is not int: raise ValueError('invalid resource request')
        with self.tx(): self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,'queued',NULL)",(id,cpu,gpu,priority))
    def claim(self,observed_gpu_free):
        # Logical capacities only: 4 CPU slots, 1 exclusive GPU slot.
        with self.tx():
            used=self.db.execute("SELECT COALESCE(SUM(cpu),0),COALESCE(SUM(gpu),0) FROM jobs WHERE state IN ('running','unknown')").fetchone()
            for id,cpu,gpu in self.db.execute("SELECT id,cpu,gpu FROM jobs WHERE state='queued' ORDER BY priority DESC,rowid").fetchall():
                if cpu+used[0]>4 or gpu+used[1]>1 or (gpu and observed_gpu_free is not True): continue
                token=uuid.uuid4().hex
                self.db.execute("UPDATE jobs SET state='running',token=? WHERE id=?",(token,id))
                return id,token
    def unknown(self,id,token):
        with self.tx(): return self.db.execute("UPDATE jobs SET state='unknown' WHERE id=? AND token=? AND state='running'",(id,token)).rowcount==1
    def finish(self,id,token,stopped=False):
        if not stopped: raise ValueError('no stop evidence')
        with self.tx(): return self.db.execute("UPDATE jobs SET state='stopped' WHERE id=? AND token=? AND state IN ('running','unknown')",(id,token)).rowcount==1
    def import_legacy(self,path):
        # Read-only snapshot; no imported row ever enters the dispatch table.
        src=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
        try:
            src.row_factory=sqlite3.Row;src.execute('BEGIN')
            if src.execute('PRAGMA user_version').fetchone()[0]!=1: raise ValueError('unsupported schema')
            rows=[dict(r) for r in src.execute('SELECT * FROM jobs')]
            reviews=[]
            if src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_reviews'").fetchone():
                reviews=[tuple(r) for r in src.execute('SELECT job,revision,body FROM task_reviews')]
            with self.tx():
                for r in rows:
                    body=json.dumps(r,sort_keys=True,ensure_ascii=False)
                    self.db.execute('INSERT OR IGNORE INTO legacy VALUES(?,?)',(r['id'],body))
                    if self.db.execute('SELECT body FROM legacy WHERE id=?',(r['id'],)).fetchone()[0]!=body: raise ValueError('legacy conflict')
                for j,v,b in reviews:
                    self.db.execute('INSERT OR IGNORE INTO legacy_reviews VALUES(?,?,?)',(j,v,b))
                    if self.db.execute('SELECT body FROM legacy_reviews WHERE job=? AND revision=?',(j,v)).fetchone()[0]!=b: raise ValueError('review conflict')
            return len(rows),len(reviews)
        finally:src.close()
    def close(self):self.db.close()
