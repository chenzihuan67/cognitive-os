"""Disposable trusted-local integration experiment. NOT a sandbox or product."""
import contextlib, csv, hashlib, json, os, shutil, sqlite3, subprocess, sys, uuid
from pathlib import Path


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


class Lab:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / 'lab.sqlite3', timeout=5, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS tools(id TEXT PRIMARY KEY, revision TEXT NOT NULL, approved INTEGER NOT NULL, grant_id TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, spec TEXT NOT NULL, folder TEXT NOT NULL,
        state TEXT NOT NULL, token TEXT, result TEXT, error TEXT);
        ''')
        self.programs = {'table': [sys.executable], 'image': [shutil.which('ffmpeg'), shutil.which('ffprobe')]}

    @contextlib.contextmanager
    def tx(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction: self.db.execute('ROLLBACK')
            raise

    def fingerprint(self, tool):
        paths = self.programs[tool]
        if not all(paths): raise ValueError('dependency unavailable')
        # Includes this prototype's code, not dynamic libraries or full runtime environment.
        return canonical([digest(__file__), *[(str(Path(p).resolve()), digest(p)) for p in paths]])

    def discover(self, tool):
        rev = self.fingerprint(tool)
        with self.tx():
            self.db.execute('''INSERT INTO tools VALUES(?,?,0,NULL) ON CONFLICT(id) DO UPDATE SET
            approved=CASE WHEN revision=excluded.revision THEN approved ELSE 0 END,
            grant_id=CASE WHEN revision=excluded.revision THEN grant_id ELSE NULL END,revision=excluded.revision''',(tool,rev))
        return rev

    def approve(self, tool, revision):
        with self.tx():
            if self.fingerprint(tool)!=revision: raise ValueError('changed resource')
            if self.db.execute('UPDATE tools SET approved=1,grant_id=COALESCE(grant_id,?) WHERE id=? AND revision=?',(uuid.uuid4().hex,tool,revision)).rowcount!=1:
                raise ValueError('not discovered')

    def revoke(self, tool):
        with self.tx(): self.db.execute('UPDATE tools SET approved=0,grant_id=NULL WHERE id=?',(tool,))

    def check(self, spec):
        t=self.db.execute('SELECT * FROM tools WHERE id=?',(spec['tool'],)).fetchone()
        if not t or not t['approved'] or t['revision']!=spec['revision'] or t['grant_id']!=spec['grant_id'] or self.fingerprint(spec['tool'])!=spec['revision']:
            raise ValueError('resource not approved at expected revision')

    def submit(self, request, tool, source):
        source=Path(source); rev=self.fingerprint(tool)
        grant=self.db.execute('SELECT grant_id FROM tools WHERE id=?',(tool,)).fetchone()
        spec={'tool':tool,'revision':rev,'grant_id':grant[0] if grant else None,'input_sha':digest(source)}
        payload=canonical(spec); folder=uuid.uuid4().hex; target=self.root/folder
        target.mkdir()
        try:
            shutil.copyfile(source,target/'input')
            if digest(target/'input')!=spec['input_sha'] or digest(source)!=spec['input_sha']:
                raise ValueError('source changed')
            with self.tx():
                self.check(spec)
                existing=self.db.execute('SELECT spec FROM jobs WHERE id=?',(request,)).fetchone()
                if existing:
                    if existing['spec']!=payload: raise ValueError('request conflict')
                else:
                    self.db.execute("INSERT INTO jobs VALUES(?,?,?,'queued',NULL,NULL,NULL)",(request,payload,folder))
                    return request
        except BaseException:
            shutil.rmtree(target); raise
        shutil.rmtree(target)
        return request

    def row(self, request):
        r=self.db.execute('SELECT * FROM jobs WHERE id=?',(request,)).fetchone()
        if not r: raise ValueError('unknown request')
        return dict(r)

    def claim(self, request):
        with self.tx():
            r=self.row(request)
            if r['state']!='queued': return None
            spec=json.loads(r['spec']); self.check(spec)
            if digest(self.root/r['folder']/'input')!=spec['input_sha']: raise ValueError('input changed')
            token=uuid.uuid4().hex
            self.db.execute("UPDATE jobs SET state='running',token=? WHERE id=?",(token,request))
            return token

    def verify(self, tool, source, output):
        if not output.is_file() or output.is_symlink() or not output.stat().st_size:
            raise ValueError('missing output')
        if tool=='table':
            # Independent expected calculation: preserve string IDs and missingness.
            with source.open(encoding='utf-8',newline='') as f:
                records=list(csv.DictReader(f))
            expected={}
            for r in records:
                key=r['id']; pair=expected.setdefault(key,[0,0])
                if r['amount']=='': pair[1]+=1
                else: pair[0]+=int(r['amount'])
            if json.loads(output.read_text(encoding='utf-8'))!=expected: raise ValueError('incorrect report')
        else:
            def dims(p):
                data=json.loads(subprocess.check_output([self.programs['image'][1],'-v','error','-select_streams','v:0','-show_entries','stream=width,height,codec_name','-of','json',str(p)],timeout=10))
                s=data['streams'][0]; return (s['width'],s['height'],s['codec_name'])
            if dims(output)!=(*dims(source)[:2],'png'): raise ValueError('incorrect image format or dimensions')
            # Independent complete decode and pixel comparison, not merely metadata.
            def pixels(p):
                return subprocess.check_output([self.programs['image'][0],'-v','error','-i',str(p),'-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-threads','1','-'],timeout=10)
            if pixels(source)!=pixels(output): raise ValueError('pixel mismatch')
        return {'sha256':digest(output),'bytes':output.stat().st_size,'name':output.name}

    def execute(self, request, token, fault=None):
        r=self.row(request); spec=json.loads(r['spec']); tool=spec['tool']
        with self.tx():
            if self.db.execute("UPDATE jobs SET state='executing' WHERE id=? AND token=? AND state='running'",(request,token)).rowcount!=1:
                raise ValueError('stale attempt')
        folder=self.root/r['folder']; source=folder/'input'; output=folder/('report.json' if tool=='table' else 'image.png')
        try:
            self.check(spec)
            if digest(source)!=spec['input_sha']: raise ValueError('input changed')
            if fault=='empty': cmd=[sys.executable,'-c','pass']
            elif fault=='timeout': cmd=[sys.executable,'-c','import time; time.sleep(3)']
            elif tool=='table': cmd=[sys.executable,str(Path(__file__).resolve()),'worker',str(source),str(output)]
            else: cmd=[self.programs[tool][0],'-nostdin','-v','error','-y','-i',str(source),'-frames:v','1','-threads','1',str(output)]
            subprocess.run(cmd,check=True,timeout=.1 if fault=='timeout' else 15,stdin=subprocess.DEVNULL,capture_output=True)
            result=self.verify(tool,source,output)
            if fault=='revoke': self.revoke(tool)
            if fault=='crash': return 'simulated loss before publish'
            with self.tx():
                self.check(spec)
                if digest(source)!=spec['input_sha'] or digest(output)!=result['sha256']: raise ValueError('bytes changed')
                if self.db.execute("UPDATE jobs SET state='verified',result=? WHERE id=? AND token=? AND state='executing'",(canonical(result),request,token)).rowcount!=1:
                    raise ValueError('stale attempt')
            return 'verified'
        except (OSError,ValueError,subprocess.SubprocessError,KeyError,IndexError) as e:
            with self.tx(): self.db.execute("UPDATE jobs SET state='failed',error=? WHERE id=? AND token=? AND state='executing'",(type(e).__name__,request,token))
            return 'failed'

    def recover(self, request, confirmed_stopped=False):
        # A caller must independently establish that no owned process is still active.
        if not confirmed_stopped: raise ValueError('process outcome unknown')
        with self.tx():
            if self.db.execute("UPDATE jobs SET state='interrupted' WHERE id=? AND state IN ('running','executing')",(request,)).rowcount!=1:
                raise ValueError('not running')

    def read_result(self, request):
        r=self.row(request)
        if r['state']!='verified': raise ValueError('not published')
        # Owner access to a committed artifact is independent of executor authorization.
        # This lab has no multi-user access control.
        result=json.loads(r['result']); p=self.root/r['folder']/result['name']
        if not p.is_file() or p.is_symlink() or digest(p)!=result['sha256']: raise ValueError('damaged result')
        return p.read_bytes()

    def close(self): self.db.close()


def worker(source, output):
    # Actual child process computes report by grouping sorted IDs.
    import itertools
    with open(source,encoding='utf-8',newline='') as f: rows=sorted(csv.DictReader(f),key=lambda r:r['id'])
    result={}
    for key, group in itertools.groupby(rows,key=lambda r:r['id']):
        values=[r['amount'] for r in group]
        result[key]=[sum(int(v) for v in values if v!=''),values.count('')]
    Path(output).write_text(canonical(result),encoding='utf-8')

if __name__=='__main__' and len(sys.argv)==4 and sys.argv[1]=='worker':
    worker(sys.argv[2],sys.argv[3])
