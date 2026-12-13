"""Single-owner, single-writer synthetic Linux research probe. Not production."""
import hashlib, json, os, re, shutil, sqlite3, sys, uuid
from pathlib import Path


def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def canon(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def key(s):
    if not isinstance(s,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',s): raise ValueError('invalid ID')
    return s

def syncdir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

def write(p,data):
    with p.open('xb') as f: f.write(data);f.flush();os.fsync(f.fileno())
    syncdir(p.parent)

def copy(src,dst,fail=None):
    if src.is_symlink() or not src.is_file(): raise ValueError('not regular source')
    with src.open('rb') as f, dst.open('xb') as g:
        before=os.fstat(f.fileno()); h=hashlib.sha256();n=0
        while b:=f.read(65536):
            g.write(b); h.update(b); n+=len(b)
            if fail=='full': raise OSError(28,'injected disk full')
            if callable(fail): fail(); fail=None
        g.flush();os.fsync(g.fileno());after=os.fstat(f.fileno())
    attrs=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
    if attrs(before)!=attrs(after) or attrs(after)!=attrs(src.stat()) or n!=after.st_size: raise ValueError('source changed')
    if sha(dst)!=h.hexdigest():raise ValueError('copy mismatch')
    return h.hexdigest(),n

class Vault:
    def __init__(self,root):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        for d in ('objects','manifests','stage'): (self.root/d).mkdir(exist_ok=True)
        self.db=sqlite3.connect(self.root/'vault.db')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, manifest TEXT NOT NULL, digest TEXT NOT NULL); CREATE TABLE IF NOT EXISTS withdrawn(id TEXT PRIMARY KEY);''')
    def close(self):self.db.close()
    def ingest(self,id,scope,sources,fault=None):
        id,scope=key(id),key(scope)
        if self.db.execute('SELECT 1 FROM withdrawn WHERE id=?',(id,)).fetchone():raise ValueError('withdrawn')
        paths=[Path(p).absolute() for p in sources]
        if not paths:raise ValueError('empty batch')
        stage=self.root/'stage'/uuid.uuid4().hex;stage.mkdir(); entries=[]
        try:
            for i,p in enumerate(paths):
                if p.resolve().is_relative_to(self.root):raise ValueError('source inside vault')
                temp=stage/str(i);digest,size=copy(p,temp,fault if i==0 and (fault=='full' or callable(fault)) else None)
                objdir=self.root/'objects'/scope;objdir.mkdir(exist_ok=True);syncdir(objdir.parent)
                obj=objdir/digest
                if obj.exists():
                    if obj.is_symlink() or sha(obj)!=digest:raise ValueError('damaged existing object')
                    temp.unlink()
                else:os.replace(temp,obj);syncdir(objdir)
                entries.append(dict(occurrence=f'{id}:{i}',name=p.name,source=str(p),sha256=digest,bytes=size))
            manifest=dict(version=1,batch=id,scope=scope,entries=entries)
            body=canon(manifest);md=hashlib.sha256(body.encode()).hexdigest();mp=self.root/'manifests'/md
            if mp.exists():
                if mp.is_symlink() or sha(mp)!=md:raise ValueError('damaged manifest')
            else:write(mp,body.encode())
            if fault=='before':os._exit(71)
            with self.db:
                old=self.db.execute('SELECT digest FROM batches WHERE id=?',(id,)).fetchone()
                if old and old[0]!=md:raise ValueError('request conflict')
                self.db.execute('INSERT OR IGNORE INTO batches VALUES(?,?,?)',(id,body,md))
            if fault=='after':os._exit(72)
            return manifest
        finally:shutil.rmtree(stage)
    def list(self):
        out=[]
        for b,d in self.db.execute('SELECT manifest,digest FROM batches WHERE id NOT IN (SELECT id FROM withdrawn) ORDER BY id'):
            p=self.root/'manifests'/d
            if p.is_symlink() or not p.is_file() or sha(p)!=d or hashlib.sha256(b.encode()).hexdigest()!=d:raise ValueError('damaged committed manifest '+d)
            out.append(json.loads(b))
        return out
    def read(self,id,index):
        rows=[m for m in self.list() if m['batch']==id]
        if not rows:raise ValueError('not visible')
        m=rows[0];e=m['entries'][index];p=self.root/'objects'/m['scope']/e['sha256'];data=p.read_bytes()
        if p.is_symlink() or hashlib.sha256(data).hexdigest()!=e['sha256'] or len(data)!=e['bytes']:raise ValueError('damaged object')
        return data
    def withdraw(self,id):
        with self.db:self.db.execute('INSERT OR IGNORE INTO withdrawn VALUES(?)',(key(id),))
    def export(self,destination):
        # Only one owner writer; no simultaneous mutation/GC supported in this probe.
        dst=Path(destination).resolve()
        if dst.is_relative_to(self.root) or self.root.is_relative_to(dst):raise ValueError('overlap')
        dst.mkdir();(dst/'objects').mkdir();rows=self.list();files={}
        for m in rows:
            for i,e in enumerate(m['entries']):
                data=self.read(m['batch'],i);rel=f"objects/{m['scope']}/{e['sha256']}";p=dst/rel
                if rel not in files:p.parent.mkdir(exist_ok=True);write(p,data);files[rel]=e['sha256']
        snapshot=dict(version=1,mode='isolated-review-only',batches=rows,withdrawn=[x for x, in self.db.execute('SELECT id FROM withdrawn ORDER BY id')],files=files)
        write(dst/'manifest.json',canon(snapshot).encode())
        inspect(dst)
        return snapshot


def inspect(dst):
    """Independent read-only package verification; no database or model."""
    dst=Path(dst);m=json.loads((dst/'manifest.json').read_text(encoding='utf-8'))
    if m['version']!=1 or m['mode']!='isolated-review-only':raise ValueError('unsupported format')
    expected={};ids=set();occ=set()
    for b in m['batches']:
        if b['version']!=1:raise ValueError('unknown batch version')
        bid=key(b['batch']);scope=key(b['scope'])
        if bid in ids or bid in m['withdrawn']:raise ValueError('invalid batch visibility')
        ids.add(bid)
        for e in b['entries']:
            d=e['sha256'];oid=e['occurrence']
            if not re.fullmatch('[0-9a-f]{64}',d) or oid in occ:raise ValueError('invalid entry')
            occ.add(oid);rel=f'objects/{scope}/{d}';p=dst/rel
            if any(x.is_symlink() for x in (dst/'objects',p.parent,p)) or sha(p)!=d or p.stat().st_size!=e['bytes']:raise ValueError('bad payload '+rel)
            expected[rel]=d
    if expected!=m['files']:raise ValueError('manifest mismatch')
    actual={p.relative_to(dst).as_posix() for p in (dst/'objects').rglob('*') if p.is_file() or p.is_symlink()}
    if actual!=set(expected):raise ValueError('unexpected payload')
    return m

def restore_isolated(src,dst,expected_manifest_sha,latest_withdrawn=()):
    # Caller-supplied digest and withdrawal list must come from independent trusted records.
    src=Path(src).resolve();dst=Path(dst).resolve()
    if dst.is_relative_to(src) or src.is_relative_to(dst):raise ValueError('overlap')
    if sha(src/'manifest.json')!=expected_manifest_sha:raise ValueError('manifest digest mismatch')
    m=inspect(src)
    if set(latest_withdrawn)&{b['batch'] for b in m['batches']}:raise ValueError('newer withdrawal blocks restoration')
    dst.mkdir();(dst/'objects').mkdir()
    for rel,d in m['files'].items():
        p=dst/rel;p.parent.mkdir(exist_ok=True);got,_=copy(src/rel,p)
        if got!=d:raise ValueError('restore copy mismatch')
    body=canon(m).encode()
    if hashlib.sha256(body).hexdigest()!=expected_manifest_sha:raise ValueError('manifest changed')
    write(dst/'manifest.json',body)
    return inspect(dst)

if __name__=='__main__':
    v=Vault(sys.argv[1]);v.ingest('crash','private',[sys.argv[2]],sys.argv[3]);v.close()
