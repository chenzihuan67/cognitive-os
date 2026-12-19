"""Synthetic single-writer research probe; not a production vault."""
import hashlib, json, sqlite3, time, statistics, tempfile, shutil, os, re
from pathlib import Path


def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


def digest(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def h(x):
    return hashlib.sha256(canon(x)).hexdigest()


def connect(path):
    c = sqlite3.connect(path)
    c.executescript('''CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, spec TEXT, state TEXT);
    CREATE TABLE IF NOT EXISTS staged(batch TEXT, ordinal INTEGER, digest TEXT, PRIMARY KEY(batch,ordinal));
    CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, prev TEXT, body TEXT, hash TEXT);
    CREATE TABLE IF NOT EXISTS state(kind TEXT, id TEXT, body TEXT, PRIMARY KEY(kind,id));''')
    return c


def head(c):
    return c.execute('SELECT seq,hash FROM events ORDER BY seq DESC LIMIT 1').fetchone() or (0, '0'*64)


def event(c, kind, id, value):
    # Caller is sole writer. One transaction for event and state projection.
    with c:
        seq, prev = head(c)
        if kind == 'withdrawn' and value is not True:
            raise ValueError('withdrawal irreversible in probe')
        body = dict(kind=kind,id=id,value=value)
        record = (seq+1,prev,canon(body).decode(),h([seq+1,prev,body]))
        c.execute('INSERT INTO events VALUES(?,?,?,?)',record)
        c.execute('INSERT OR REPLACE INTO state VALUES(?,?,?)',(kind,id,canon(value).decode()))
    return record


def verify_history(c):
    seq, prev = 0, '0'*64
    expected = {}
    for n,p,b,d in c.execute('SELECT * FROM events ORDER BY seq'):
        body=json.loads(b)
        if n!=seq+1 or p!=prev or d!=h([n,p,body]): raise ValueError('damaged snapshot history')
        if body['kind'] not in ('withdrawn','method','correction','grant') or (body['kind']=='withdrawn' and body['value'] is not True): raise ValueError('invalid snapshot event')
        expected[body['kind'],body['id']]=canon(body['value']).decode()
        seq,prev=n,d
    if expected!={(k,i):b for k,i,b in c.execute('SELECT * FROM state')}: raise ValueError('snapshot projection mismatch')


def replay(c, rows, anchor):
    # External anchor must be obtained independently; cannot infer freshness.
    with c:
        verify_history(c)
        seq, prev = head(c)
        for n,p,b,d in rows:
            body=json.loads(b)
            if n!=seq+1 or p!=prev or d!=h([n,p,body]):
                raise ValueError('broken history')
            if body['kind'] not in ('withdrawn','method','correction','grant') or (body['kind']=='withdrawn' and body['value'] is not True):
                raise ValueError('unknown or invalid event')
            c.execute('INSERT INTO events VALUES(?,?,?,?)',(n,p,b,d))
            c.execute('INSERT OR REPLACE INTO state VALUES(?,?,?)',(body['kind'],body['id'],canon(body['value']).decode()))
            seq,prev=n,d
        if (seq,prev)!=anchor:
            raise ValueError('missing latest history')
    return 'isolated-review-only'


def snapshot(c, path):
    with sqlite3.connect(path) as out:
        c.backup(out)
        assert out.execute('PRAGMA integrity_check').fetchone()==('ok',)
        return head(out)


def ingest(c, root, batch, paths, stop_after=None):
    # Whole-file checkpoint only; no partial byte offset resume.
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',batch): raise ValueError('invalid batch')
    root=Path(root); root.mkdir(exist_ok=True)
    spec=[(str(p),digest(p)) for p in paths]; body=canon(spec).decode()
    with c:
        c.execute("INSERT OR IGNORE INTO requests VALUES(?,?,'pending')",(batch,body))
        saved,state=c.execute('SELECT spec,state FROM requests WHERE id=?',(batch,)).fetchone()
        if saved!=body: raise ValueError('source or request changed')
    copied=0
    for i,(source,d) in enumerate(spec):
        p=root/f'{batch}-{i}'
        row=c.execute('SELECT digest FROM staged WHERE batch=? AND ordinal=?',(batch,i)).fetchone()
        if row:
            if row!=(d,) or not p.is_file() or digest(p)!=d: raise ValueError('checkpoint damaged')
        else:
            tmp=p.with_suffix('.tmp');shutil.copyfile(source,tmp)
            if digest(tmp)!=d or digest(source)!=d: raise ValueError('source changed during copy')
            with tmp.open('rb') as f: os.fsync(f.fileno())
            tmp.replace(p)
            fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
            try: os.fsync(fd)
            finally: os.close(fd)
            with c: c.execute('INSERT INTO staged VALUES(?,?,?)',(batch,i,d))
            copied+=1
            if copied==stop_after: return copied
    if any(digest(p)!=d for p,d in spec): raise ValueError('source changed before publication')
    with c: c.execute("UPDATE requests SET state='published' WHERE id=?",(batch,))
    return copied


def benchmark(path):
    c=sqlite3.connect(path)
    c.execute('CREATE TABLE occurrences(id INTEGER PRIMARY KEY,scope TEXT,batch INTEGER,name TEXT)')
    t=time.perf_counter();c.executemany('INSERT INTO occurrences VALUES(?,?,?,?)',((i,'private' if i%2==0 else 'project',i//100,'資料'+str(i%10000)) for i in range(100000)));c.commit()
    print('records=100000 insert_seconds=%.4f'%(time.perf_counter()-t))
    q='SELECT id FROM occurrences WHERE scope=? AND name=? ORDER BY id'
    args=[('private','資料'+str(2*i)) for i in range(100)]
    def run():
        t=time.perf_counter();results=[c.execute(q,a).fetchall() for a in args];return time.perf_counter()-t,results
    pre=[run() for _ in range(3)];p0=Path(path).stat().st_size
    print('scan_plan',c.execute('EXPLAIN QUERY PLAN '+q,args[0]).fetchall())
    t=time.perf_counter();c.execute('CREATE INDEX ix ON occurrences(scope,name,id)');c.commit();print('index_seconds=%.4f'%(time.perf_counter()-t))
    post=[run() for _ in range(3)];p1=Path(path).stat().st_size
    assert all(r==pre[0][1] for _,r in pre+post)
    print('index_plan',c.execute('EXPLAIN QUERY PLAN '+q,args[0]).fetchall())
    print('100_exact_queries_median_ms scan=%.3f indexed=%.3f bytes_before=%d bytes_after=%d'%(1000*statistics.median(t for t,_ in pre),1000*statistics.median(t for t,_ in post),p0,p1))
    c.close()


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as d: benchmark(Path(d)/'bench.db')
