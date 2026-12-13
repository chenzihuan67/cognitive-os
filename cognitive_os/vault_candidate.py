"""A/B integrated storage candidate, disposable copies only; not production.
Single owner, serialized calls, trusted local paths. No AI dependencies.
"""
import hashlib, json, os, re, shutil, sqlite3, uuid
from pathlib import Path
from contextlib import closing
from . import vault_history


def raw(v):
    return json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()


def hashfile(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()


def key(v):
    if not isinstance(v,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',v): raise ValueError('bad ID')
    return v


def plain(p):
    for x in (p,*p.parents):
        s=x.lstat()
        if x.is_symlink() or getattr(s,'st_file_attributes',0)&0x400: raise ValueError('redirected path')
    return p


def syncdir(p):
    if os.name!='nt':
        fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)


def put(p,body):
    with p.open('xb') as f: f.write(body); f.flush(); os.fsync(f.fileno())
    syncdir(p.parent)


def copy(src,dst,expected):
    plain(src)
    with src.open('rb') as f,dst.open('xb') as g:
        shutil.copyfileobj(f,g,1024*1024);g.flush();os.fsync(g.fileno())
    if hashfile(dst)!=expected or hashfile(src)!=expected: raise ValueError('copy changed')
    syncdir(dst.parent)


def plan(source):
    source=Path(os.path.abspath(source));plain(source)
    out=[]
    def walk(p):
        plain(p); rel=p.relative_to(source).as_posix()
        if p.is_dir():
            out.append(dict(path=rel,kind='dir'))
            for child in sorted(p.iterdir(),key=lambda x:x.name):walk(child)
        elif p.is_file():out.append(dict(path=rel,kind='file',sha=hashfile(p),size=p.stat().st_size))
        else:raise ValueError('unsupported source')
    walk(source);return str(source),out


class Vault:
    @classmethod
    def readonly_view(cls, root, connection):
        """Borrow a read-only connection without opening or migrating the instance."""
        view = cls.__new__(cls)
        view.root, view.c = root, connection
        return view

    def __init__(self,root):
        self.root=Path(os.path.abspath(root));self.root.mkdir(exist_ok=True);plain(self.root)
        if (self.root/'manifest.json').exists() or (self.root/'INCOMPLETE').exists():raise ValueError('isolated package cannot be activated')
        for d in ('objects','manifests','stage'):
            (self.root/d).mkdir(exist_ok=True);plain(self.root/d)
        db=self.root/'vault.db'
        if db.exists() or db.is_symlink():plain(db)
        self.c=sqlite3.connect(db)
        self.c.execute('PRAGMA synchronous=FULL')
        version=self.c.execute('PRAGMA user_version').fetchone()[0]
        if version not in (0,1,2):self.c.close();raise ValueError('unknown schema')
        if version==0 and self.c.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():self.c.close();raise ValueError('unknown unversioned database')
        if version==0:self.c.executescript('''CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,scope TEXT,plan TEXT,state TEXT,manifest TEXT);
        CREATE TABLE IF NOT EXISTS staged(id TEXT,ordinal INTEGER,PRIMARY KEY(id,ordinal));
        CREATE TABLE IF NOT EXISTS occurrences(id TEXT PRIMARY KEY,batch TEXT,scope TEXT,path TEXT,sha TEXT,size INTEGER,kind TEXT);
        CREATE INDEX IF NOT EXISTS lookup ON occurrences(scope,path,id);
        CREATE TABLE IF NOT EXISTS withdrawn(id TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS notes(kind TEXT,id TEXT,version INTEGER,body TEXT,PRIMARY KEY(kind,id,version));
        PRAGMA user_version=1;''')
        try:
            if version in (0,1):
                # Validate the visible v1 manifest/projection before recording its baseline.
                for bid, in self.c.execute("SELECT id FROM requests WHERE state='published' AND id NOT IN (SELECT id FROM withdrawn)"):
                    self.manifest(bid)
                vault_history.migrate(self.c)
            else:
                vault_history.verify(self.c)  # Missing/corrupt history fails closed on open.
        except BaseException:
            self.c.close();raise
    def close(self): self.c.close()
    def ingest(self,id,scope,source,stop=None,previous=None,progress=None):
        key(id);key(scope)
        if previous is not None:key(previous)
        sp=Path(source).resolve();rp=self.root.resolve()
        if sp==rp or sp in rp.parents or rp in sp.parents:raise ValueError('source overlap')
        if progress:progress('扫描来源',0,0)
        source,entries=plan(source)
        body=raw([source,entries]).decode()
        with self.c:
            if self.c.execute('SELECT 1 FROM withdrawn WHERE id=?',(id,)).fetchone():raise ValueError('withdrawn')
            self.c.execute("INSERT OR IGNORE INTO requests(id,scope,plan,state,manifest,predecessor) VALUES(?,?,?,'pending',NULL,?)",(id,scope,body,previous))
            r=self.c.execute('SELECT scope,plan,state,predecessor FROM requests WHERE id=?',(id,)).fetchone()
            if r[:2]!=(scope,body) or r[3]!=previous:raise ValueError('request conflict')
            if r[2]!='published' and previous is not None:self.check_predecessor(id,scope,previous)
        if r[2]=='published':self.verify(id);return 0
        d=self.root/'objects'/scope;d.mkdir(exist_ok=True);plain(d);syncdir(d.parent)
        copied=0
        staged={r[0] for r in self.c.execute('SELECT ordinal FROM staged WHERE id=?',(id,))}
        pending=[]
        total=sum(e['kind']=='file' for e in entries)
        processed=0
        def checkpoint():
            with self.c:
                self.c.executemany('INSERT OR IGNORE INTO staged VALUES(?,?)', pending)
            pending.clear()
        if progress:progress('归档文件',0,total)
        for i,e in enumerate(entries):
            if e['kind']!='file':continue
            dest=d/e['sha'];done=i in staged
            if dest.exists():
                plain(dest)
                if hashfile(dest)!=e['sha'] or dest.stat().st_size!=e['size']:raise ValueError('bad object')
            elif done:raise ValueError('missing checkpoint')
            else:
                temp=self.root/'stage'/uuid.uuid4().hex
                copy(Path(source)/e['path'],temp,e['sha']);os.replace(temp,dest);syncdir(d);copied+=1
            if not done:pending.append((id,i))
            processed+=1
            if len(pending)>=128:checkpoint()
            if progress:progress('归档文件',processed,total)
            if stop is not None and copied>=stop:
                checkpoint()
                return copied
        checkpoint()
        if progress:progress('复核来源与清单',processed,total)
        if plan(source)!=(source,entries):raise ValueError('source changed')
        m=dict(version=1,batch=id,scope=scope,source=source,entries=[dict(e,occurrence=f'{id}:{i}') for i,e in enumerate(entries)])
        b=raw(m);h=hashlib.sha256(b).hexdigest();p=self.root/'manifests'/h
        if p.exists():
            if hashfile(plain(p))!=h:raise ValueError('bad manifest')
        else:put(p,b)
        with self.c:
            if self.c.execute('SELECT 1 FROM withdrawn WHERE id=?',(id,)).fetchone():raise ValueError('withdrawn')
            if previous is not None:self.check_predecessor(id,scope,previous)
            self.c.execute('CREATE INDEX IF NOT EXISTS occurrence_batch ON occurrences(batch,id)')
            self.c.executemany('INSERT INTO occurrences VALUES(?,?,?,?,?,?,?)',
                ((e['occurrence'],id,scope,e['path'],e.get('sha'),e.get('size'),e['kind']) for e in m['entries']))
            self.c.execute("UPDATE requests SET state='published',manifest=? WHERE id=?",(h,id))
            vault_history.append(self.c,'publish',[id,scope,h,previous])
        return copied
    def check_predecessor(self,id,scope,previous):
        r=self.c.execute("SELECT scope FROM requests WHERE id=? AND state='published' AND id NOT IN (SELECT id FROM withdrawn)",(previous,)).fetchone()
        if id==previous or r!=(scope,):raise ValueError('invalid predecessor')
        self.manifest(previous)
    def history(self):
        state,anchor=vault_history.verify(self.c)
        return {'head':list(anchor),'batches':len(state['batches']),'notes':len(state['notes']),'withdrawn':len(state['withdrawn'])}
    def manifest(self,id):
        r=self.c.execute("SELECT scope,manifest,plan FROM requests WHERE id=? AND state='published' AND id NOT IN (SELECT id FROM withdrawn)",(id,)).fetchone()
        if not r:raise ValueError('not visible')
        scope,h,body=r;key(scope)
        if not isinstance(h,str) or not re.fullmatch('[0-9a-f]{64}',h):raise ValueError('bad manifest reference')
        p=self.root/'manifests'/h
        b=plain(p).read_bytes()
        if hashlib.sha256(b).hexdigest()!=h:raise ValueError('bad manifest')
        m=json.loads(b)
        if (m['version'],m['batch'],m['scope'])!=(1,id,scope):raise ValueError('manifest identity')
        if raw([m['source'],[{k:v for k,v in e.items() if k!='occurrence'} for e in m['entries']]]).decode()!=body:raise ValueError('manifest plan mismatch')
        expected=sorted((e['occurrence'],id,scope,e['path'],e.get('sha'),e.get('size'),e['kind']) for e in m['entries'])
        actual=self.c.execute('SELECT * FROM occurrences WHERE batch=? ORDER BY id',(id,)).fetchall()
        if expected!=actual:raise ValueError('projection mismatch')
        return m,h
    def verify(self,id):
        m,h=self.manifest(id)
        for e in m['entries']:
            if e['kind']=='file':
                p=plain(self.root/'objects'/m['scope']/e['sha'])
                if hashfile(p)!=e['sha'] or p.stat().st_size!=e['size']:raise ValueError('bad payload')
        return h
    def search(self,scope,path):
        # Metadata lookup, not a byte-integrity claim.
        return self.c.execute("SELECT id,batch,path FROM occurrences WHERE scope=? AND path=? AND batch IN (SELECT id FROM requests WHERE state='published') AND batch NOT IN (SELECT id FROM withdrawn) ORDER BY id",(key(scope),path)).fetchall()
    def note(self,kind,id,value,expected_version=None):
        if kind not in ('method','correction','grant'):raise ValueError('unsupported kind')
        with self.c:
            v=self.c.execute('SELECT COALESCE(MAX(version),0)+1 FROM notes WHERE kind=? AND id=?',(kind,key(id))).fetchone()[0]
            if expected_version is not None and (type(expected_version) is not int or expected_version!=v-1):raise ValueError('note revision conflict')
            self.c.execute('INSERT INTO notes VALUES(?,?,?,?)',(kind,id,v,vault_history.encode(value).decode()))
            vault_history.append(self.c,'note',[kind,id,v,value])
        return v
    def withdraw(self,id):
        with self.c:
            if self.c.execute('INSERT OR IGNORE INTO withdrawn VALUES(?)',(key(id),)).rowcount:
                vault_history.append(self.c,'withdraw',id)
    def backup(self,dst):
        # Caller serializes all operations; no concurrent writer/cleanup supported.
        dst=Path(os.path.abspath(dst));a=dst.resolve();b=self.root.resolve()
        if a==b or a in b.parents or b in a.parents:raise ValueError('backup overlap')
        plain(dst.parent)
        state,anchor=vault_history.verify(self.c)
        dst.mkdir();put(dst/'INCOMPLETE',b'not verified')
        files={};batches=[]
        for id, in self.c.execute("SELECT id FROM requests WHERE state='published' AND id NOT IN (SELECT id FROM withdrawn) ORDER BY id"):
            m,h=self.manifest(id);batches.append(m)  # copy checks source and destination hashes, inspect checks each size
            for e in m['entries']:
                if e['kind']=='file':
                    if not re.fullmatch('[0-9a-f]{64}',e['sha']):raise ValueError('bad digest')
                    rel=f"objects/{m['scope']}/{e['sha']}"
                    if rel not in files:
                        p=dst/rel;p.parent.mkdir(parents=True,exist_ok=True);copy(self.root/rel,p,e['sha']);files[rel]=e['sha']
        # Snapshot is historical evidence, never activated. Includes private metadata.
        with closing(sqlite3.connect(dst/'state.db')) as out:self.c.backup(out)
        with (dst/'state.db').open('r+b') as saved:os.fsync(saved.fileno())
        files['state.db']=hashfile(dst/'state.db')
        m=dict(version=1,mode='isolated-review-only',history=list(anchor),batches=batches,files=files,withdrawn=[x for x, in self.c.execute('SELECT id FROM withdrawn ORDER BY id')])
        body=raw(m);put(dst/'manifest.json',body);h=hashlib.sha256(body).hexdigest()
        inspect(dst,h,allow_incomplete=True)
        for directory,_,_ in os.walk(dst,topdown=False):syncdir(Path(directory))
        (dst/'INCOMPLETE').unlink();syncdir(dst);syncdir(dst.parent)
        return h


def inspect(dst,anchor,allow_incomplete=False):
    dst=Path(dst);plain(dst)
    if not allow_incomplete and (dst/'INCOMPLETE').exists():raise ValueError('incomplete')
    body=plain(dst/'manifest.json').read_bytes()
    if hashlib.sha256(body).hexdigest()!=anchor:raise ValueError('bad anchor')
    m=json.loads(body)
    if (m['version'],m['mode'])!=(1,'isolated-review-only'):raise ValueError('unknown format')
    expected={'state.db':m['files']['state.db']};ids=set();occ=set()
    for b in m['batches']:
        bid=key(b['batch']);scope=key(b['scope'])
        if bid in ids or bid in m['withdrawn'] or b['version']!=1:raise ValueError('invalid batch')
        ids.add(bid)
        for e in b['entries']:
            if e['occurrence'] in occ:raise ValueError('duplicate occurrence')
            occ.add(e['occurrence'])
            if e['kind']=='file':
                if not re.fullmatch('[0-9a-f]{64}',e['sha']):raise ValueError('bad digest')
                rel=f"objects/{scope}/{e['sha']}";expected[rel]=e['sha']
                if plain(dst/rel).stat().st_size!=e['size']:raise ValueError('bad size')
            elif e['kind']!='dir':raise ValueError('unknown kind')
    if m['files']!=expected:raise ValueError('membership mismatch')
    for rel,d in expected.items():
        if hashfile(plain(dst/rel))!=d:raise ValueError('bad backup file')
    actual={p.relative_to(dst).as_posix() for p in dst.rglob('*') if p.is_file() or p.is_symlink()}
    if actual!=set(expected)|{'manifest.json'}|({'INCOMPLETE'} if allow_incomplete else set()):raise ValueError('unexpected backup file')
    with closing(sqlite3.connect((dst/'state.db').resolve().as_uri()+'?mode=ro',uri=True)) as c:
        if c.execute('PRAGMA integrity_check').fetchone()!=('ok',):raise ValueError('bad database')
        schema=c.execute('PRAGMA user_version').fetchone()[0]
        if schema not in (1,2):raise ValueError('unknown state schema')
        if [x for x, in c.execute('SELECT id FROM withdrawn ORDER BY id')]!=m['withdrawn']:raise ValueError('withdrawal mismatch')
        for b in m['batches']:
            expected_rows=sorted((e['occurrence'],b['batch'],b['scope'],e['path'],e.get('sha'),e.get('size'),e['kind']) for e in b['entries'])
            if expected_rows!=c.execute('SELECT * FROM occurrences WHERE batch=? ORDER BY id',(b['batch'],)).fetchall():raise ValueError('snapshot mismatch')
            if c.execute('SELECT scope,manifest FROM requests WHERE id=?',(b['batch'],)).fetchone()!=(b['scope'],hashlib.sha256(raw(b)).hexdigest()):raise ValueError('snapshot manifest mismatch')
            expected_plan=raw([b['source'],[{k:v for k,v in e.items() if k!='occurrence'} for e in b['entries']]]).decode()
            if c.execute('SELECT plan FROM requests WHERE id=?',(b['batch'],)).fetchone()!=(expected_plan,):raise ValueError('snapshot plan mismatch')
        if ids!={x for x, in c.execute("SELECT id FROM requests WHERE state='published' AND id NOT IN (SELECT id FROM withdrawn)")}:raise ValueError('snapshot membership mismatch')
        if schema==2:
            _,anchor=vault_history.verify(c)
            if m.get('history')!=list(anchor):raise ValueError('snapshot history head mismatch')
        elif 'history' in m:raise ValueError('unexpected legacy history')
    return m


def restore(src,dst,anchor,latest_withdrawn):
    # Independent trustworthy latest restrictions required; never activate snapshot.
    if not isinstance(latest_withdrawn,(list,tuple,set,frozenset)):raise ValueError('unknown latest restrictions')
    latest={key(i) for i in latest_withdrawn}
    m=inspect(src,anchor)
    if not set(m['withdrawn'])<=latest:raise ValueError('incomplete latest restrictions')
    if latest&{b['batch'] for b in m['batches']}:raise ValueError('stale backup restriction')
    src=Path(src).resolve();dst=Path(os.path.abspath(dst));plain(dst.parent)
    dst=dst.parent.resolve(strict=True)/dst.name
    if src==dst or src in dst.parents or dst in src.parents:raise ValueError('restore overlap')
    dst.mkdir();put(dst/'INCOMPLETE',b'not verified')
    for rel,d in m['files'].items():
        p=dst/rel;p.parent.mkdir(parents=True,exist_ok=True);copy(src/rel,p,d)
    put(dst/'manifest.json',raw(m));inspect(dst,anchor,allow_incomplete=True)
    for directory,_,_ in os.walk(dst,topdown=False):syncdir(Path(directory))
    (dst/'INCOMPLETE').unlink();syncdir(dst);syncdir(dst.parent)
    return inspect(dst,anchor)
