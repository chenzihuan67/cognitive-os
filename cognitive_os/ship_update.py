"""Signed, fixed-repository release staging and transactional selection.

Remote callers can submit an owner-signed release, never select an executable,
command, external URL, filesystem path or trust key. The stable local launcher
performs a disposable actual Ship boot before selecting a version. It never
migrates the live instance during staging and never executes unsigned code.
"""
import argparse
import base64
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from zipfile import ZipFile
from .private_state import state_database
from .vault_candidate import plain, syncdir, hashfile

REPOSITORY='chenzihuan67/cognitive-os'
MAX_ARCHIVE=8<<20
MAX_EXTRACTED=128<<20
SHA=re.compile(r'[a-f0-9]{40}\Z')


def require(ok,message='Invalid release'):
    if not ok:raise ValueError(message)


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')


def child_environment():
    env={k:v for k,v in os.environ.items() if k.upper() not in ('PYTHONPATH','PYTHONHOME','PYTHONSTARTUP','COGNITIVE_SHIP_RELEASE')}
    env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1')
    return env


def verified_manifest(public,manifest,signature,archive):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    require(set(manifest)=={'repository','commit','tree','sha256','size','state_contract'} and
            manifest['repository']==REPOSITORY and manifest['state_contract']=='ship-v1' and
            all(isinstance(manifest[k],str) and SHA.fullmatch(manifest[k]) for k in ('commit','tree')) and
            type(manifest['size']) is int and 0<len(archive)==manifest['size']<=MAX_ARCHIVE and
            hashlib.sha256(archive).hexdigest()==manifest['sha256'])
    try:Ed25519PublicKey.from_public_bytes(public).verify(signature,canonical(manifest))
    except Exception:raise ValueError('Owner release signature not verified') from None


def safe_entries(z):
    entries=[];names=set();total=0
    for entry in z.infolist():
        name=entry.filename.rstrip('/');p=PurePosixPath(name)
        require(name and all(part not in ('','.','..') and part.rstrip(' .')==part and
            not PureWindowsPath(part).is_reserved() and not any(ord(c)<32 or c in '\\:*?"<>|' for c in part)
            for part in name.split('/')) and not p.is_absolute() and
            p.parts[0].casefold() not in ('.git','.cognitive-os','instance.toml','__pycache__'),
            'Unsafe release path')
        folded=name.casefold();require(folded not in names,'Duplicate Windows archive path');names.add(folded)
        mode=stat.S_IFMT(entry.external_attr>>16)
        require(mode in (0,stat.S_IFREG,stat.S_IFDIR) and not entry.flag_bits&1,'Archive link or encrypted member')
        total+=entry.file_size;require(total<=MAX_EXTRACTED and len(entries)<4096,'Archive limit')
        entries.append((entry,p))
    return entries


class ReleaseStore:
    def __init__(self,instance):
        self.instance=Path(instance).resolve()
        # Versioned executable code must be a sibling, never beneath the
        # instance. initialize() deliberately rejects data/code overlap.
        directory=self.instance.parent
        self.root=plain(directory.parent)/(directory.name+'.ship-versions')
        if not self.root.exists():
            self.root.mkdir(mode=0o700)
            with (self.root/'owner-instance.json').open('xb') as f:
                f.write(canonical({'instance':str(self.instance)}));f.flush();os.fsync(f.fileno())
            syncdir(self.root)
        plain(self.root)
        marker=plain(self.root/'owner-instance.json')
        require(marker.stat().st_nlink==1 and json.loads(marker.read_bytes())=={'instance':str(self.instance)},
                'Version directory does not belong to this instance')
        self.key=self.root/'owner-release.pub';self.database=self.root/'selection.sqlite3'
        if self.database.exists():require(plain(self.database).stat().st_nlink==1)
        with closing(self.db()) as db,db:
            db.executescript('''CREATE TABLE IF NOT EXISTS releases(commit_id TEXT PRIMARY KEY, tree TEXT NOT NULL,
              sha TEXT NOT NULL, state TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS selection(id INTEGER PRIMARY KEY CHECK(id=1), active TEXT, previous TEXT,
              automatic INTEGER NOT NULL DEFAULT 0); INSERT OR IGNORE INTO selection VALUES(1,NULL,NULL,0);
              CREATE TABLE IF NOT EXISTS runtime(id INTEGER PRIMARY KEY CHECK(id=1), commit_id TEXT, state TEXT NOT NULL);
              INSERT OR IGNORE INTO runtime VALUES(1,NULL,'stopped');''')

    def db(self):
        plain(self.root)
        if self.database.exists():require(plain(self.database).stat().st_nlink==1)
        return sqlite3.connect(self.database,timeout=5)

    def trust(self,public,automatic=False):
        require(len(public)==32 and type(automatic) is bool,'Ed25519 owner public key required')
        if self.key.exists():require(plain(self.key).read_bytes()==public,'Key replacement requires separate local recovery')
        else:
            with self.key.open('xb') as f:f.write(public);f.flush();os.fsync(f.fileno())
            syncdir(self.root)
        with closing(self.db()) as db,db:db.execute('UPDATE selection SET automatic=? WHERE id=1',(int(automatic),))

    def status(self):
        with closing(self.db()) as db:
            active,previous,automatic=db.execute('SELECT active,previous,automatic FROM selection').fetchone()
            rows=[dict(commit=c,tree=t,state=s) for c,t,s in db.execute('SELECT commit_id,tree,state FROM releases ORDER BY rowid DESC LIMIT 20')]
            live,phase=db.execute('SELECT commit_id,state FROM runtime').fetchone()
        return dict(active=active,previous=previous,automatic=bool(automatic),trusted=self.key.is_file(),releases=rows,
                    last_supervised_start=dict(commit=live,state=phase))

    def runtime(self,commit,state):
        with closing(self.db()) as db,db:db.execute('UPDATE runtime SET commit_id=?,state=? WHERE id=1',(commit,state))

    def public_key(self):
        require(self.key.exists(),'Owner has not configured release trust')
        p=plain(self.key);require(p.stat().st_nlink==1 and p.stat().st_size==32)
        return p.read_bytes()

    def slot(self,commit):
        require(isinstance(commit,str) and SHA.fullmatch(commit))
        return self.root/commit

    def stage(self,manifest,signature,archive):
        verified_manifest(self.public_key(),manifest,signature,archive);commit=manifest['commit'];slot=self.slot(commit)
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT tree,sha FROM releases WHERE commit_id=?',(commit,)).fetchone()
            if existing:
                require(existing==(manifest['tree'],manifest['sha256']),'Conflicting release for commit')
                return self.status()
            require(not slot.exists(),'Previous incomplete release needs local recovery')
            with ZipFile(io.BytesIO(archive)) as z:
                entries=safe_entries(z)
                require(any(p.as_posix()=='cognitive_os/ship.py' for _,p in entries),'Missing Ship entry')
            with tempfile.TemporaryDirectory(dir=self.root,prefix='stage-') as tmp:
                p=Path(tmp);(p/'archive.zip').write_bytes(archive);(p/'manifest.json').write_bytes(canonical(manifest))
                (p/'signature').write_bytes(signature);(p/'code').mkdir()
                self.extract(p)
                # All signed material is staged together, not in the live app.
                os.replace(p,slot);syncdir(self.root)
            db.execute('INSERT INTO releases VALUES(?,?,?,\'staged\')',(commit,manifest['tree'],manifest['sha256']))
        return self.status()

    def extract(self,slot):
        archive=plain(slot/'archive.zip').read_bytes()
        verified_manifest(self.public_key(),json.loads(plain(slot/'manifest.json').read_bytes()),
                          plain(slot/'signature').read_bytes(),archive)
        code=plain(slot/'code')
        with ZipFile(io.BytesIO(archive)) as z:
            for entry,p in safe_entries(z):
                target=code.joinpath(*p.parts)
                if entry.is_dir():target.mkdir(parents=True,exist_ok=True);plain(target);continue
                target.parent.mkdir(parents=True,exist_ok=True);plain(target.parent)
                with z.open(entry) as inp,target.open('xb') as out:shutil.copyfileobj(inp,out,1<<20)
        return code

    def validate(self,commit):
        slot=plain(self.slot(commit));code=plain(slot/'code')
        archive=plain(slot/'archive.zip').read_bytes();manifest=json.loads(plain(slot/'manifest.json').read_bytes())
        require(manifest['commit']==commit)
        verified_manifest(self.public_key(),manifest,plain(slot/'signature').read_bytes(),archive)
        expected=set()
        with ZipFile(io.BytesIO(archive)) as z:
            for entry,p in safe_entries(z):
                if entry.is_dir():continue
                target=plain(code.joinpath(*p.parts));expected.add(target)
                require(target.is_file() and target.stat().st_nlink==1 and target.stat().st_size==entry.file_size)
                with z.open(entry) as f:require(hashlib.file_digest(f,'sha256').hexdigest()==hashfile(target),'Release code changed')
        for p in code.rglob('*'):
            plain(p)
            if p.is_file():require(p in expected,'Unexpected release file')
        return code

    def probe(self,commit):
        code=self.validate(commit)
        # A real isolated instance, no provider/model configuration or local
        # owner data. Do not run dependency installers in the update process.
        with tempfile.TemporaryDirectory(dir=self.root,prefix='probe-') as temp:
            env=child_environment()
            p=subprocess.run([sys.executable,'-m','cognitive_os.ship','--health-probe','--instance',str(Path(temp)/'instance')],
                cwd=code,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
            return p.returncode==0 and p.stdout.strip()==b'SHIP_HEALTH_OK'

    def activate(self,commit,automatic=False):
        # The stable launcher may use this only when the live process is stopped.
        state=self.status()
        require(not automatic or state['automatic'],'Automatic deployment not approved locally')
        require(any(r['commit']==commit and r['state'] in ('staged','qualified') for r in state['releases']),'Release not staged')
        passed=self.qualify(commit)
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            if passed:
                require(db.execute('SELECT active FROM selection').fetchone()[0]==state['active'],'Active release changed')
                db.execute('UPDATE selection SET previous=active,active=? WHERE id=1',(commit,))
        require(passed,'Candidate startup probe failed; active release unchanged')
        return self.status()

    def qualify(self,commit):
        try:passed=self.probe(commit)
        except (OSError,ValueError,subprocess.TimeoutExpired):passed=False
        with closing(self.db()) as db,db:
            db.execute('UPDATE releases SET state=? WHERE commit_id=?',('qualified' if passed else 'rejected',commit))
        return passed

    def select_qualified(self,commit,expected):
        self.validate(commit)
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            active,allowed=db.execute('SELECT active,automatic FROM selection').fetchone()
            require(active==expected and allowed,'Release selection changed')
            require(db.execute('SELECT state FROM releases WHERE commit_id=?',(commit,)).fetchone()==('qualified',))
            db.execute('UPDATE selection SET previous=active,active=? WHERE id=1',(commit,))

    def rollback(self):
        state=self.status()
        if state['previous']:self.validate(state['previous'])
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            require(db.execute('SELECT active,previous FROM selection').fetchone()==(state['active'],state['previous']))
            db.execute('UPDATE selection SET active=previous,previous=NULL WHERE id=1')
            if state['active']:db.execute("UPDATE releases SET state='rejected' WHERE commit_id=?",(state['active'],))
        return self.status()


def unresolved(instance):
    # Read the durable ledgers, never inspect arbitrary host paths.
    for filename,query in (('studio.sqlite3',"SELECT 1 FROM tasks WHERE state IN ('running','unknown') LIMIT 1"),
                           ('jobs.sqlite3',"SELECT 1 FROM jobs WHERE state IN ('running','interrupted') LIMIT 1")):
        p=state_database(instance,filename)
        if p.exists():
            with closing(sqlite3.connect(plain(p))) as db:
                if db.execute(query).fetchone():return True
    return False


def managed_launch(store,directory,base,*,stop_event=None,no_browser=False):
    """Opt-in signed update stream, real boot probe, graceful drain and rollback.

    Selection is independent of the running process and can only be changed by
    this locally launched stable supervisor or a local owner command.
    """
    initial=True;new_selection=False
    while True:
        state=store.status()
        if state['automatic'] and not unresolved(store.instance):
            pending=next((r for r in state['releases'] if r['state'] in ('staged','qualified') and r['commit']!=state['active'] and r['commit']!=state['previous']),None)
            # Handle a pending release after an earlier interrupted supervisor.
            if pending and store.qualify(pending['commit']):
                store.select_qualified(pending['commit'],state['active']);new_selection=True;state=store.status()
        code=store.validate(state['active']) if state['active'] else base
        env=child_environment()
        if state['active']:env['COGNITIVE_SHIP_RELEASE']=state['active']
        argv=[sys.executable,'-m','cognitive_os.ship','--instance',str(directory.absolute()),'--managed-child']
        if not initial or no_browser:argv.append('--no-browser')
        store.runtime(state['active'],'starting')
        child=subprocess.Popen(argv,cwd=code,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                               text=True,encoding='utf-8',errors='replace',bufsize=1)
        ready=Event()
        def output():
            for line in child.stdout:
                if line.strip()=='SHIP_MANAGED_READY':
                    store.runtime(state['active'],'ready');ready.set()
                else:print(line,end='',flush=True)
        reader=Thread(target=output,daemon=True);reader.start();initial=False
        candidate=None
        try:
            while child.poll() is None:
                if ready.wait(1):
                    new_selection=False
                    if stop_event is not None and stop_event.is_set():
                        child.stdin.write('STOP\n');child.stdin.flush();break
                    current=store.status()
                    if current['automatic'] and not unresolved(store.instance):
                        candidate=next((r for r in current['releases'] if r['state']=='staged' and
                                        r['commit']!=current['active']),None)
                        if candidate and store.qualify(candidate['commit']):
                            child.stdin.write('UPDATE\n');child.stdin.flush()
                            break
                        candidate=None
                    time.sleep(1)
            code_status=child.wait()
            reader.join(timeout=5)
        except KeyboardInterrupt:
            # An owner keyboard interrupt is not a remotely initiated update.
            if child.poll() is None:
                child.stdin.close()
                child.wait()
            return 0
        finally:
            child.stdin.close();child.stdout.close()
            store.runtime(state['active'],'stopped')
        if candidate and code_status==75:
            # No activation after an unresolved effect or failed shutdown.
            if unresolved(store.instance):
                print('Update deferred: unresolved task/effect; restarting previous release.',flush=True)
                with closing(store.db()) as db,db:db.execute("UPDATE releases SET state='deferred' WHERE commit_id=?",(candidate['commit'],))
            else:store.select_qualified(candidate['commit'],state['active']);new_selection=True
            continue
        if new_selection and not ready.is_set():
            store.rollback();new_selection=False
            print('Candidate failed to start; restored previous code selection.',flush=True)
            continue
        return code_status


def main(argv=None):
    from .ship import default_instance,instance_config
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--instance',type=Path,default=default_instance())
    sub=a.add_subparsers(dest='command',required=True)
    trust=sub.add_parser('trust');trust.add_argument('public_key_hex');trust.add_argument('--automatic',action='store_true')
    sub.add_parser('status');sub.add_parser('rollback')
    local=sub.add_parser('activate');local.add_argument('commit')
    sub.add_parser('launch')
    args=a.parse_args(argv);config=instance_config(args.instance);store=ReleaseStore(config)
    if args.command=='trust':store.trust(bytes.fromhex(args.public_key_hex),args.automatic)
    elif args.command=='activate':store.activate(args.commit)
    elif args.command=='rollback':store.rollback()
    elif args.command=='launch':
        return managed_launch(store,args.instance,Path(__file__).resolve().parents[1])
    print(json.dumps(store.status(),ensure_ascii=False));return 0


if __name__=='__main__':raise SystemExit(main())
