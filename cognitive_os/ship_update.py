"""Signed, fixed-repository release staging and transactional selection.

Remote callers can submit an owner-signed release, never select an executable,
command, external URL, filesystem path or trust key. The stable local launcher
performs a disposable actual Ship boot before selecting a version. It never
migrates the live instance during staging and never executes unsigned code.
"""
import argparse
import base64
from contextlib import closing, contextmanager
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
from zipfile import ZipFile, BadZipFile
from .private_state import require_live_access, state_database
from .vault_candidate import plain, syncdir, hashfile

REPOSITORY='chenzihuan67/cognitive-os'
MAX_ARCHIVE=8<<20
MAX_EXTRACTED=128<<20
INVALID_SLOT=(OSError,ValueError,KeyError,TypeError,BadZipFile,RuntimeError,EOFError)
SHA=re.compile(r'[a-f0-9]{40}\Z')
_PROBE_TIMEOUT_SIGNALS = frozenset(
    b"SHIP_HEALTH_TIMEOUT_" + stage + eol
    for stage in (b"DELIVERY", b"CONTROLS", b"HOST", b"LOOPBACK")
    for eol in (b"\n", b"\r\n")
)


class _ProbeTimedOut(Exception):
    """A required nested check timed out before the outer process deadline."""


# Keep this list in the supervisor. The read-only metadata tool can run
# without the rest of Studio, including the host diagnostics module.
STUDIO_WEB = frozenset({
    "dashboard.py", "dashboard_actions.py", "demand_runtime.py", "chat_page.py",
    "model_lab.py", "model_router.py", "owner_control.py", "hub_review.py", "cli.py",
    "knowledge.py", "model_provider.py", "registry.py", "worker.py", "queue.py",
    "policy.py", "vault_cli.py", "vault_page.py", "vault_jobs.py",
    "studio.html", "studio.js", "studio.css", "studio.py", "studio_server.py",
    "studio_tools.py", "remote_access.py", "remote_tools.html", "remote_tools.js",
    "remote.css", "remote_recovery.js", "remote_vault.html", "remote_vault.js",
    "performance.py", "performance.html", "performance.js", "model_install_queue.py",
    "studio_profiles.py", "studio_install.py", "ollama_adapter.py", "official_model_setup.py",
    "services.py", "studio_launch.py", "studio_import.py", "model_assets.py",
    "remote_assets.py", "instance_archive.py",
    "studio_image_setup.py", "studio_comfy.py", "studio_xl.py",
    "ship.py", "ship_update.py", "ship_handoff.py", "existing_ship.py", "host_check.py",
    "private_state.py", "vault_candidate.py", "signed_feed.py", "remote_tunnel.py",
})

# Compare the signed files that anchor the existing Studio, web pages,
# model selection and optional plugin. Directory names or the supervisor's own imports
# cannot stand in for files shipped by a candidate.
STUDIO_ENTRIES=frozenset({
    *('cognitive_os/' + name for name in STUDIO_WEB),
    # Compare only entries actually carried by the signed predecessor.
    # A standalone kit need not have the Windows launchers. Do not import
    # optional research modules or execute a launcher to check continuity.
    'check_instance.py', 'init_instance.py', 'launch-local.py',
    'start-local.cmd', 'start-studio.cmd', 'start-dashboard.cmd', 'start-ship.cmd',
    'start-all.cmd', 'start-existing-ship.cmd', 'start-managed-ship.cmd',
    'start-remote-prerequisites.cmd', 'requirements-remote.txt',
    'host-check/Check-PC.cmd', 'studio_kit/Start.cmd',
    'start-image.cmd', 'start-image-local.cmd', 'start-ollama.cmd',
    # A previous probe may not exercise the Butler console. Retain the
    # original package and its eager imports, including evidence readers.
    'cognitive_os/butler/__init__.py', 'cognitive_os/butler/__main__.py',
    'cognitive_os/butler/owner.py', 'cognitive_os/butler/contract.py',
    'cognitive_os/butler/transport.py', 'cognitive_os/butler/migration.py',
    'cognitive_os/butler/report_evidence.py', 'cognitive_os/butler/archive_evidence.py',
    'cognitive_os/butler/lesson_evidence.py',
    'cognitive_os/file_parsers.py', 'cognitive_os/file_memory.py',
    'cognitive_os/file_ocr.py', 'cognitive_os/independent_ocr.py',
    'cognitive_os/knowledge_hybrid.py', 'cognitive_os/knowledge_vector.py',
    'cognitive_os/knowledge_index.py', 'cognitive_os/research_agent.py',
    # Preserve the actual readers behind the legacy entries, including
    # workers only loaded on explicit use and the Vault history verifier.
    'cognitive_os/file_cli.py', 'cognitive_os/file_retrieval.py', 'cognitive_os/file_stream.py',
    'cognitive_os/file_workflow.py', 'cognitive_os/file_semantic.py', 'cognitive_os/vault_history.py',
    'cognitive_os/ocr_worker.py', 'cognitive_os/independent_ocr_worker.py',
    'cognitive_os/worker_transport.py', 'cognitive_os/worker_limits.py',
    'cognitive_os/linux_worker_policy.py',
    'studio_kit/start.py','studio_kit/ship_status.py','project_lab/teaching.py','media_lab/library.py',
    'mini_center/__init__.py','mini_center/owner.py','mini_center/workspace.py','mini_center/host.py',
    # Older candidates may pass their own probe without opening a saved
    # lesson. Preserve the signed menu, review and recovery routes too.
    'mini_center/resume.py','project_lab/study_console.py',
    'project_lab/sample_console.py','project_lab/recovery.py','project_lab/study_rebuild.py',
})

# Keep the declared path spelling in the comparison set on both platforms.
_WINDOWS_ENTRIES = {path.casefold(): path for path in STUDIO_ENTRIES}


def entry_contract():
    # A launch declaration, never a signature, permission or live check.
    names = "\n".join(sorted(STUDIO_ENTRIES)).encode("utf-8")
    return "retain-v1-" + hashlib.sha256(names).hexdigest()


def _entry_name(name, *, windows):
    if windows:
        return _WINDOWS_ENTRIES.get(name.casefold())
    return name if name in STUDIO_ENTRIES else None


def require(ok,message='Invalid release'):
    if not ok:raise ValueError(message)


def needs_newer_windows_python():
    return os.name == "nt" and sys.version_info < (3, 13)


class WindowsRuntimeRequired(ValueError):
    """The signed candidate could not start its private workspace checks."""


def _runtime_hold(db, commit):
    # Keep the existing deferred state readable by older launchers. This
    # optional annotation records a reason, never authority to switch.
    if not commit or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_runtime_hold'").fetchone():
        return False
    return db.execute("SELECT commit_id FROM release_runtime_hold WHERE id=1").fetchone() == (commit,)


def check_selection(active,previous,automatic,pending,trial):
    for commit in (active,previous,pending,trial):
        require(commit is None or (type(commit) is str and SHA.fullmatch(commit)))
    require(type(automatic) is int and automatic in (0,1))
    require(trial is None or trial==active)
    require(previous is None or (active is not None and previous!=active))
    require(pending is None or pending not in (active,previous))


def _qualified(db,commit):
    if commit is None:return ()  # Locally installed base, no signed slot.
    return db.execute("SELECT tree,sha FROM releases WHERE commit_id=? AND state='qualified'",
                      (commit,)).fetchone()


def selection_records(db, active, previous):
    """Registration only, from the same snapshot as selection. No slot or key access."""
    require(db.in_transaction)
    result = {}
    for name, commit in (("active", active), ("previous", previous)):
        state = "not_selected"
        if commit is not None:
            rows = db.execute("SELECT state FROM releases WHERE commit_id=? COLLATE BINARY",
                              (commit,)).fetchmany(2)
            require(len(rows) <= 1)
            state = ("missing" if not rows else
                     "qualified" if rows[0][0] == "qualified" else "not_qualified")
        result[name] = dict(commit=commit, state=state)
    return result


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')


def child_environment():
    omit=('PYTHONPATH','PYTHONHOME','PYTHONSTARTUP','COGNITIVE_SHIP_RELEASE','COGNITIVE_SHIP_FEED_START',
          'COGNITIVE_SHIP_ENTRY_START')
    env={k:v for k,v in os.environ.items() if k.upper() not in omit}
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
        require_live_access(directory)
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
              INSERT OR IGNORE INTO runtime VALUES(1,NULL,'stopped');
              CREATE TABLE IF NOT EXISTS release_intent(id INTEGER PRIMARY KEY CHECK(id=1),
                pending TEXT,trial TEXT);
              INSERT OR IGNORE INTO release_intent VALUES(1,NULL,NULL);''')
            # Import only an unconsumed latest staged row from an old client.
            # A historical qualification is never itself a request to deploy.
            db.execute('BEGIN IMMEDIATE')
            db.execute('''UPDATE release_intent SET pending=(
                SELECT commit_id FROM releases WHERE rowid=(SELECT max(rowid) FROM releases)
                AND state IN ('staged','deferred') AND commit_id IS NOT (SELECT active FROM selection)
                AND commit_id IS NOT (SELECT previous FROM selection))
                WHERE pending IS NULL AND trial IS NULL''')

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

    def status(self, *, include_records=False):
        with closing(self.db()) as db:
            db.execute('BEGIN')
            intent=db.execute('SELECT pending,trial FROM release_intent WHERE id=1').fetchone()
            selection=db.execute('SELECT active,previous,automatic FROM selection WHERE id=1').fetchone()
            runtime=db.execute('SELECT commit_id,state FROM runtime WHERE id=1').fetchone()
            require(intent is not None and selection is not None and runtime is not None)
            pending,trial=intent
            active,previous,automatic=selection
            check_selection(active,previous,automatic,pending,trial)
            extra = (dict(selection_records=selection_records(db, active, previous))
                     if include_records else {})
            rows=[dict(commit=c,tree=t,state=s) for c,t,s in db.execute('SELECT commit_id,tree,state FROM releases ORDER BY rowid DESC LIMIT 20')]
            for row in rows:
                if row['commit']==pending and row['state']=='deferred' and _runtime_hold(db,pending):
                    row['reason']='windows_python_313_required'
            live,phase=runtime
            require(live is None or (type(live) is str and SHA.fullmatch(live)))
            require(phase in ('starting','ready','stopped'))
        return dict(active=active,previous=previous,pending=pending,trial=trial,automatic=bool(automatic),trusted=self.key.is_file(),releases=rows,
                    last_supervised_start=dict(commit=live,state=phase), **extra)

    def runtime(self,commit,state):
        with closing(self.db()) as db,db:
            db.execute('UPDATE runtime SET commit_id=?,state=? WHERE id=1',(commit,state))
            if state=='ready':
                db.execute('UPDATE release_intent SET trial=NULL WHERE trial=?',(commit,))

    def public_key(self):
        require(self.key.exists(),'Owner has not configured release trust')
        p=plain(self.key);require(p.stat().st_nlink==1 and p.stat().st_size==32)
        return p.read_bytes()

    def slot(self,commit):
        require(isinstance(commit,str) and SHA.fullmatch(commit))
        return self.root/commit

    def stage(self,manifest,signature,archive,*,only_if_idle=False,expected_selection=None):
        verified_manifest(self.public_key(),manifest,signature,archive);commit=manifest['commit'];slot=self.slot(commit)
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            active,previous,automatic=db.execute('SELECT active,previous,automatic FROM selection').fetchone()
            pending,trial=db.execute('SELECT pending,trial FROM release_intent').fetchone()
            check_selection(active,previous,automatic,pending,trial)
            if only_if_idle:
                require(automatic==1 and pending is None and trial is None,
                        'Automatic publication no longer authorized or idle')
            if expected_selection is not None:
                require(only_if_idle and (active,previous)==expected_selection,
                        'Selection changed since automatic download')
            existing=db.execute('SELECT tree,sha FROM releases WHERE commit_id=?',(commit,)).fetchone()
            if existing:
                require(expected_selection is None,'Automatic release already recorded')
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
            db.execute("UPDATE releases SET state='superseded' WHERE commit_id=(SELECT pending FROM release_intent)")
            db.execute('UPDATE release_intent SET pending=?',(commit,))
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

    def validate(self,commit,*,record=None,entries=None):
        slot=plain(self.slot(commit));code=plain(slot/'code')
        archive=plain(slot/'archive.zip').read_bytes();manifest=json.loads(plain(slot/'manifest.json').read_bytes())
        require(manifest['commit']==commit)
        verified_manifest(self.public_key(),manifest,plain(slot/'signature').read_bytes(),archive)
        if record is not None:
            require(record==(manifest['tree'],manifest['sha256']),'Signed release differs from selection ledger')
        expected=set()
        bundled=set()
        with ZipFile(io.BytesIO(archive)) as z:
            for entry,p in safe_entries(z):
                if entry.is_dir():continue
                target=plain(code.joinpath(*p.parts));expected.add(target)
                name=_entry_name(p.as_posix(), windows=os.name=='nt')
                require(target.is_file() and target.stat().st_nlink==1 and target.stat().st_size==entry.file_size)
                with z.open(entry) as f:require(hashlib.file_digest(f,'sha256').hexdigest()==hashfile(target),'Release code changed')
                if entries is not None and name is not None and entry.file_size:
                    with z.open(entry) as f:
                        if any(block.strip() for block in iter(lambda: f.read(65536), b'')):
                            bundled.add(name)
        for p in code.rglob('*'):
            plain(p)
            if p.is_file():require(p in expected,'Unexpected release file')
        if entries is not None:entries.update(bundled)
        return code

    def probe(self,commit):
        code=self.validate(commit)
        # A real isolated instance, no provider/model configuration or local
        # owner data. Do not run dependency installers in the update process.
        with tempfile.TemporaryDirectory(dir=self.root,prefix='probe-') as temp:
            env=child_environment()
            p=subprocess.run([sys.executable,'-m','cognitive_os.ship','--health-probe','--instance',str(Path(temp)/'instance')],
                cwd=code,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
            if (p.returncode==3 and not p.stderr and needs_newer_windows_python()
                    and p.stdout in (b'SHIP_WINDOWS_PYTHON_313_REQUIRED\n', b'SHIP_WINDOWS_PYTHON_313_REQUIRED\r\n')
                    and (code/'studio_kit/start.py').is_file() and (code/'mini_center/workspace.py').is_file()):
                raise WindowsRuntimeRequired
            if p.returncode == 1 and p.stderr == b"" and p.stdout in _PROBE_TIMEOUT_SIGNALS:
                raise _ProbeTimedOut
            return p.returncode==0 and p.stdout.strip()==b'SHIP_HEALTH_OK'

    def activate(self,commit,automatic=False):
        # A manual activation also consumes one explicit pending intent.
        state=self.status()
        require(not automatic or state['automatic'],'Automatic deployment not approved locally')
        require(state['trial'] is None,'Confirm or roll back the current trial before switching')
        require(state['pending']==commit,'Release not pending')
        require(not task_hold(self.instance),'Task state unavailable or unresolved')
        if not self.qualify(commit):
            pending=self.status()
            if pending['pending']==commit and any(r['commit']==commit and
                    r.get('reason')=='windows_python_313_required' for r in pending['releases']):
                raise ValueError('Integrated Studio requires Windows Python 3.13+. Candidate remains staged.')
            raise ValueError('Candidate startup probe failed or was superseded')
        if not self.select_qualified(commit,state['active'],automatic=automatic):
            require(not self._deferred(commit),'Switch deferred; verify the current rollback version locally')
            raise ValueError('Selection changed or switch on hold')
        return self.status()

    def qualify(self,commit):
        state=self.status()
        if not commit or state['pending']!=commit or state['trial'] is not None:return False
        # A separate SQLite lease dies with the owner process. Keep the
        # selection database writable for revocation and supersession.
        lease=plain(self.root)/'qualification.sqlite3'
        if lease.exists() or lease.is_symlink():require(plain(lease).stat().st_nlink==1)
        with closing(sqlite3.connect(lease,timeout=0)) as guard:
            try:guard.execute('BEGIN IMMEDIATE')
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode==sqlite3.SQLITE_BUSY:return False
                raise
            return self._probe_once(commit)

    def _probe_once(self,commit):
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT pending,trial FROM release_intent').fetchone()!=(commit,None):return False
            row=db.execute('SELECT state FROM releases WHERE commit_id=?',(commit,)).fetchone()
            if row==('probing',):
                # No live lease holder can still be checking this intent.
                db.execute("UPDATE releases SET state='interrupted' WHERE commit_id=?",(commit,))
                db.execute('UPDATE release_intent SET pending=NULL')
                return False
            if row not in (('staged',),('deferred',),('qualified',)):return False
            if _runtime_hold(db,commit):
                db.execute('UPDATE release_runtime_hold SET commit_id=NULL WHERE id=1')
            db.execute("UPDATE releases SET state='probing' WHERE commit_id=?",(commit,))
        result='interrupted'
        recorded=False
        try:
            result='qualified' if self.probe(commit) else 'rejected'
        except WindowsRuntimeRequired:result='deferred'
        except (subprocess.TimeoutExpired, _ProbeTimedOut):result='timed_out'
        except INVALID_SLOT:result='rejected'
        finally:
            with closing(self.db()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                if db.execute('SELECT pending FROM release_intent').fetchone()==(commit,):
                    recorded=db.execute("UPDATE releases SET state=? WHERE commit_id=? AND state='probing'",
                                        (result,commit)).rowcount==1
                    if recorded and result=='deferred':
                        db.execute('''CREATE TABLE IF NOT EXISTS release_runtime_hold(
                            id INTEGER PRIMARY KEY CHECK(id=1), commit_id TEXT)''')
                        db.execute('''INSERT INTO release_runtime_hold VALUES(1,?)
                            ON CONFLICT(id) DO UPDATE SET commit_id=excluded.commit_id''',(commit,))
                    elif recorded and result!='qualified':
                        db.execute('UPDATE release_intent SET pending=NULL')
        return recorded and result=='qualified'

    def _deferred(self,commit):
        with closing(self.db()) as db:
            return db.execute("SELECT state FROM releases WHERE commit_id=?",(commit,)).fetchone()==('deferred',)

    def _rollback_record(self,commit,*,entries=None):
        if commit is None:return ()
        with closing(self.db()) as db:
            record=_qualified(db,commit)
        require(record is not None,'Rollback version has no qualification record')
        self.validate(commit,record=record,entries=entries)
        return record

    def _start_selected(self,commit,previous,base,*,pinned):
        # Ordinary restarts are not new trials. A missing qualification
        # must not cause an implicit rollback or select the local base.
        with closing(self.db()) as db:
            record=_qualified(db,commit)
        require(record is not None,'Selected version has no qualification record')
        code=self.validate(commit,record=record) if commit is not None else base
        # Leave staging writable during archive verification. Bind the
        # starting marker to the same selection in one short transaction.
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('''SELECT active,previous,automatic,pending,trial
                              FROM selection JOIN release_intent USING(id) WHERE id=1''').fetchone()
            require(row is not None,'Missing restart state')
            active,prior,automatic,pending,trial=row
            check_selection(active,prior,automatic,pending,trial)
            require((active,prior)==(commit,previous) and trial is None and
                    (not pinned or pending is None) and _qualified(db,commit)==record,
                    'Selection or qualification changed during restart')
            require(db.execute("UPDATE runtime SET commit_id=?,state='starting' WHERE id=1",(commit,)).rowcount==1)
        return code

    def _trial_code(self,commit,previous):
        # A trial can survive an interruption or a change of supervisor.
        # A bad candidate is recoverable. An uncertain fallback is not.
        existing=set()
        record=self._rollback_record(previous,entries=existing)
        with closing(self.db()) as db:
            target=_qualified(db,commit)
        incoming=set()
        try:
            require(target is not None)
            code=self.validate(commit,record=target,entries=incoming)
        except INVALID_SLOT:
            code=None
        with closing(self.db()) as db:
            db.execute('BEGIN')
            require(db.execute('SELECT active,previous FROM selection').fetchone()==(commit,previous)
                    and db.execute('SELECT trial FROM release_intent').fetchone()==(commit,)
                    and _qualified(db,previous)==record and _qualified(db,commit)==target,
                    'Trial or recovery record changed during validation')
        return code if existing.issubset(incoming) else None

    def switch_proof(self,commit,expected):
        # Recheck the candidate both before asking a live child to stop and
        # before changing the selection. Qualification alone is local to one
        # version and a standalone Ship may pass that check on its own.
        with closing(self.db()) as db:
            target=_qualified(db,commit)
        if not commit or target is None:return None
        incoming=set()
        try:self.validate(commit,record=target,entries=incoming)
        except INVALID_SLOT:incoming=None
        # The running version must still be usable as a fallback. A problem
        # with that slot must not reject or consume the new candidate.
        existing=set()
        if incoming is not None:
            if task_hold(self.instance):return None
            try:
                record=self._rollback_record(expected,entries=existing)
            except INVALID_SLOT:
                record=None
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            if (_qualified(db,commit)!=target or
                db.execute('SELECT active FROM selection').fetchone()!=(expected,) or
                db.execute('SELECT pending,trial FROM release_intent').fetchone()!=(commit,None)):
                return None
            if incoming is not None:
                if record is None or _qualified(db,expected)!=record:
                    db.execute("UPDATE releases SET state='deferred' WHERE commit_id=? AND state='qualified'",(commit,))
                    return None
                if existing.issubset(incoming):return record,target
            db.execute("UPDATE releases SET state='rejected' WHERE commit_id=?",(commit,))
            db.execute('UPDATE release_intent SET pending=NULL')
            return None

    def select_qualified(self,commit,expected,*,automatic=True):
        state=self.status()
        if (not commit or state['active']!=expected or state['pending']!=commit or
            state['trial'] is not None or (automatic and not state['automatic'])):return False
        proof=self.switch_proof(commit,expected)
        if proof is None:return False
        record,target=proof
        # Validation can take time. Recheck the original ledgers after it,
        # leaving the pending candidate intact if a switch is no longer safe.
        if (update_hold if automatic else task_hold)(self.instance):return False
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            active,previous,allowed=db.execute('SELECT active,previous,automatic FROM selection').fetchone()
            if type(allowed) is not int or allowed not in (0,1) or (automatic and not allowed):return False
            if active!=expected or previous!=state['previous'] or _qualified(db,active)!=record:return False
            if db.execute('SELECT pending,trial FROM release_intent').fetchone()!=(commit,None):return False
            if _qualified(db,commit)!=target:return False
            db.execute('UPDATE selection SET previous=active,active=? WHERE id=1',(commit,))
            db.execute('UPDATE release_intent SET pending=NULL,trial=?',(commit,))
        return True

    def rollback(self,*,failed_trial=None):
        state=self.status()
        require(not task_hold(self.instance),'Task state unavailable or unresolved')
        record=self._rollback_record(state['previous'])
        with closing(self.db()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            # Validation can take time. Never discard a newer owner's intent.
            require(db.execute('SELECT pending,trial FROM release_intent').fetchone()==
                    (state['pending'],state['trial']),'Rollback intent changed')
            require(not task_hold(self.instance),'Task state unavailable or unresolved')
            require(db.execute('SELECT active,previous FROM selection').fetchone()==(state['active'],state['previous']))
            require(_qualified(db,state['previous'])==record,'Rollback record changed')
            if failed_trial is not None:
                require(state['active']==failed_trial and
                        db.execute('SELECT trial FROM release_intent').fetchone()==(failed_trial,),
                        'Trial has changed')
                db.execute('UPDATE release_intent SET trial=NULL')
            else:
                db.execute("UPDATE releases SET state='superseded' WHERE commit_id=(SELECT pending FROM release_intent)")
                db.execute('UPDATE release_intent SET pending=NULL,trial=NULL')
            db.execute('UPDATE selection SET active=previous,previous=NULL WHERE id=1')
            if state['active']:db.execute("UPDATE releases SET state='rejected' WHERE commit_id=?",(state['active'],))
        return self.status()


def unresolved(instance, *, control_gpu_only=False):
    # Read the durable ledgers, never inspect arbitrary host paths.
    from .task_core import inspection
    path = inspection.existing(instance)
    if path is not None:
        # No legacy companion may start engine work in a core instance.
        return control_gpu_only or inspection.update_unresolved(path)
    for filename,query in (('studio.sqlite3',"SELECT 1 FROM tasks WHERE state IN ('running','unknown') LIMIT 1"),
                           ('jobs.sqlite3',None)):
        if control_gpu_only and filename != 'jobs.sqlite3':
            continue
        p=state_database(instance,filename)
        if control_gpu_only and not p.exists():
            return True  # A running companion should already have its own ledger.
        if p.exists():
            require(plain(p).stat().st_nlink==1, 'Unexpected ledger link')
            with closing(sqlite3.connect(plain(p).as_uri()+'?mode=ro',uri=True)) as db:
                db.execute('PRAGMA trusted_schema=OFF')
                db.execute('BEGIN')
                if filename=='studio.sqlite3':
                    from .studio import verify_schema
                    verify_schema(db)
                else:
                    scope = "j.project IN ('llm_chat','llm_sample','sd_sample') AND " if control_gpu_only else ""
                    interrupted = "j.state='interrupted'"
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stopped_workers'").fetchone():
                        interrupted += """ AND NOT EXISTS (
                            SELECT 1 FROM stopped_workers s WHERE s.job=j.id AND s.started=j.started_at
                              AND s.finished=j.finished_at AND length(s.confirmed)>0)"""
                    query = "SELECT 1 FROM jobs j WHERE " + scope + "(j.state='running' OR (" + interrupted + ")) LIMIT 1"
                if db.execute(query).fetchone():return True
    return False


def remote_hold(instance):
    """An unattended restart must not discard a non-restorable remote entry."""
    path=state_database(instance,'remote-access.sqlite3')
    if not path.exists():return None
    with closing(sqlite3.connect(plain(path).as_uri()+'?mode=ro',uri=True)) as db:
        expires,resume=db.execute('SELECT expires,resume FROM settings').fetchone()
        if expires<=time.time():return None
        if not resume:return 'origin_resume_disabled'
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vault_transfers'").fetchone():
            if db.execute("SELECT 1 FROM vault_transfers WHERE state='verifying'").fetchone():
                return 'vault_verifying'
    folder=path.parent/'remote-tunnel'
    config=folder/'connector.json'
    if config.exists():
        settings=json.loads(plain(config).read_bytes())
        if settings.get('resume') is not True or not (folder/'token.dpapi').is_file():
            return 'connector_resume_disabled'
    return None


def task_hold(instance):
    """A health probe on a fresh candidate cannot validate the existing ledger."""
    try:
        if unresolved(instance):return 'unresolved_tasks'
        return model_install_hold(instance)
    except (ImportError,OSError,ValueError,sqlite3.Error):
        return 'state_unavailable'


def installation_record_hold(db):
    """Read only the operation state on an already scoped read-only connection."""
    ledger=db.execute("SELECT type FROM sqlite_master WHERE name='personal_model_install' COLLATE NOCASE").fetchone()
    if not ledger:
        return None
    if ledger!=('table',):return 'state_unavailable'
    if db.execute("SELECT 1 FROM personal_model_install WHERE state IS NULL OR state COLLATE BINARY NOT IN "
                  "('verified','closed_unapproved','unconfirmed','cleanup_pending') LIMIT 1").fetchone():
        return 'state_unavailable'
    if db.execute("SELECT 1 FROM personal_model_install WHERE state IN ('unconfirmed','cleanup_pending') LIMIT 1").fetchone():
        return 'model_install_pending'
    return None


def model_install_hold(instance, *, integrated=False):
    """A lost pull reply can outlive the HTTP request and its action lock."""
    try:
        # The owner can install while the remote listener is disabled or
        # expired. Read only its operation state, never account or model data.
        path=state_database(instance,'remote-access.sqlite3')
        if not path.exists():
            # RemoteAccess creates this database even with the listener disabled.
            return 'state_unavailable' if integrated else None
        require(plain(path).stat().st_nlink==1)
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=0.25)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('BEGIN')
            if integrated and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
                return 'state_unavailable'
            return installation_record_hold(db)
    except (ImportError,OSError,ValueError,sqlite3.Error):
        return 'state_unavailable'


def update_hold(instance):
    try:
        return task_hold(instance) or remote_hold(instance)
    except (OSError,ValueError,sqlite3.Error):
        return 'state_unavailable'


def launch_options(base,software_root=None,disks=(),remote_port=51191):
    # Paths are supplied only by the stable local launcher. Never derive them
    # from a signed slot's working directory or accept them in remote requests.
    require(1<=remote_port<=65535,'Invalid remote port')
    base=Path(base).resolve()
    options=[] if remote_port==51191 else ['--remote-port',str(remote_port)]
    if software_root is None and base.parent.name.casefold()=='projects':
        software_root=base.parent.parent
    if software_root is not None:
        options.extend(['--software-root',str(Path(software_root).absolute())])
    for disk in disks:options.extend(['--disk',str(Path(disk).absolute())])
    return options


@contextmanager
def supervisor_lease(store):
    """Serialize local control across trial, drain and child restart."""
    lease=store.root/'supervisor.sqlite3'
    if lease.exists() or lease.is_symlink():require(plain(lease).stat().st_nlink==1)
    with closing(sqlite3.connect(lease,timeout=0)) as guard:
        guard.execute('BEGIN IMMEDIATE')
        studio=state_database(store.instance,'studio-session.sqlite3')
        if studio.exists():
            with closing(sqlite3.connect(plain(studio),timeout=0)) as session:
                session.execute('BEGIN IMMEDIATE')
        yield


def managed_launch(store,directory,base,*,stop_event=None,no_browser=False,
                   software_root=None,disks=(),remote_port=51191,follow_signed_releases=False):
    with supervisor_lease(store):
        options=launch_options(base,software_root,disks,remote_port)
        return _supervise(store,directory,base,options,software_root,stop_event,no_browser,follow_signed_releases)


def _live_decision(store,active,deferred,stop_event,feed):
    """Return a candidate to drain for, or a slot to hold until the next launch."""
    if feed is not None:
        feed.poll(store)
    current=store.status()
    pending=current['pending']
    if (not pending or pending==deferred or not current['automatic'] or current['trial'] or
        current['active']!=active or update_hold(store.instance)):
        return None,deferred
    if not store.qualify(pending):
        return None,pending if store._deferred(pending) else deferred
    if stop_event is not None and stop_event.is_set():
        return None,deferred
    if store.switch_proof(pending,active) is None:
        return None,pending if store._deferred(pending) else deferred
    now=store.status()
    if (now['pending']==pending and now['automatic'] and not now['trial'] and
        now['active']==active and not update_hold(store.instance)):
        return pending,deferred
    return None,deferred


def _supervise(store,directory,base,options,software_root,stop_event,no_browser,follow_signed_releases=False,*,pinned=None):
    """Opt-in signed update stream, real boot probe, graceful drain and rollback.

    Selection is independent of the running process and can only be changed by
    this locally launched stable supervisor or a local owner command.
    """
    if pinned is not None:require(SHA.fullmatch(pinned) and not follow_signed_releases)
    feed=None
    if follow_signed_releases:
        from .signed_feed import SignedFeed
        feed=SignedFeed()
    initial=True
    check_on_entry=True
    deferred=None
    while True:
        state=store.status()
        pending=state['pending']
        if pinned is not None:
            require(state['active']==pinned and state['trial'] is None and pending is None)
        # Check before the first boot only. After a failed trial, restore
        # the fallback child before considering a separately staged version.
        if check_on_entry and pinned is None and pending and not state['trial'] and state['automatic'] and not update_hold(store.instance):
            passed=store.qualify(pending)
            if stop_event is not None and stop_event.is_set():return 0
            if not passed and store._deferred(pending):
                deferred=pending
            if passed and not update_hold(store.instance):
                if not store.select_qualified(pending,state['active']) and store._deferred(pending):
                    deferred=pending
            state=store.status()
        check_on_entry=False
        new_selection=state['trial'] is not None and state['trial']==state['active']
        if new_selection:
            code=store._trial_code(state['active'],state['previous'])
            if code is None:
                store.rollback(failed_trial=state['active'])
                continue
        env=child_environment()
        env['COGNITIVE_SHIP_IMAGE_ROOT']=str(Path(software_root).absolute() if software_root else Path(base).resolve().parent.parent)
        if state['active']:
            env['COGNITIVE_SHIP_RELEASE']=state['active']
            # A local observation of this launch only. Never an update permission.
            mode='pinned' if pinned is not None else ('requested' if feed is not None else 'not_requested')
            env['COGNITIVE_SHIP_FEED_START']=f"{os.getpid()}:{state['active']}:{mode}"
            env['COGNITIVE_SHIP_ENTRY_START']=env['COGNITIVE_SHIP_FEED_START']+":"+entry_contract()
        argv=[sys.executable,'-m','cognitive_os.ship','--instance',str(directory.absolute()),'--managed-child',*options]
        if not initial or no_browser:argv.append('--no-browser')
        if new_selection:
            store.runtime(state['active'],'starting')
        else:
            code=store._start_selected(state['active'],state['previous'],base,pinned=pinned is not None)
        try:
            child=subprocess.Popen(argv,cwd=code,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                   text=True,encoding='utf-8',errors='replace',bufsize=1)
        except OSError:
            store.runtime(state['active'],'stopped')
            if not new_selection:raise
            store.rollback(failed_trial=state['active'])
            print('Trial process could not start; restored previous selection.',flush=True)
            continue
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
                    if pinned is None:
                        try:
                            candidate,deferred=_live_decision(store,state['active'],deferred,stop_event,feed)
                        except (ValueError,sqlite3.Error,OSError):
                            # A failed read must not take the working child down.
                            candidate=None
                        if stop_event is not None and stop_event.is_set():
                            child.stdin.write('STOP\n');child.stdin.flush();break
                        if candidate:
                            child.stdin.write('UPDATE\n');child.stdin.flush()
                            break
                    time.sleep(1)
            code_status=child.wait()
            reader.join(timeout=5)
        except KeyboardInterrupt:
            # An owner keyboard interrupt is not a remotely initiated update.
            if child.poll() is None:
                try:
                    child.stdin.write('STOP\n');child.stdin.flush()
                except BrokenPipeError:
                    pass
                child.wait()
            reader.join(timeout=5)
            return 0
        finally:
            child.stdin.close();child.stdout.close()
            store.runtime(state['active'],'stopped')
        if candidate and code_status==75:
            # No activation after an unresolved effect or failed shutdown.
            if stop_event is not None and stop_event.is_set():return 0
            if (not update_hold(store.instance) and not store.select_qualified(candidate,state['active'])
                and store._deferred(candidate)):
                deferred=candidate
            continue
        if new_selection and not ready.is_set():
            store.rollback(failed_trial=state['active']);new_selection=False
            print('Candidate failed to start; restored previous code selection.',flush=True)
            continue
        return code_status


def main(argv=None):
    from .ship import default_instance,instance_config
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--instance',type=Path,default=default_instance())
    a.add_argument('--software-root',type=Path)
    a.add_argument('--disk',action='append',type=Path,default=[])
    a.add_argument('--remote-port',type=int,default=51191)
    a.add_argument('--no-browser',action='store_true')
    a.add_argument('--follow-signed-releases',action='store_true',help='Owner opt-in to fixed signed GitHub publication channel')
    sub=a.add_subparsers(dest='command',required=True)
    trust=sub.add_parser('trust');trust.add_argument('public_key_hex');trust.add_argument('--automatic',action='store_true')
    sub.add_parser('status');sub.add_parser('rollback')
    local=sub.add_parser('activate');local.add_argument('commit')
    sub.add_parser('launch')
    args=a.parse_args(argv);config=instance_config(args.instance);store=ReleaseStore(config)
    if args.command=='trust':store.trust(bytes.fromhex(args.public_key_hex),args.automatic)
    elif args.command in ('activate','rollback'):
        with supervisor_lease(store):
            if args.command=='activate':store.activate(args.commit)
            else:store.rollback()
    elif args.command=='launch':
        return managed_launch(store,args.instance,Path(__file__).resolve().parents[1],
                              software_root=args.software_root,disks=args.disk,
                              remote_port=args.remote_port,no_browser=args.no_browser,follow_signed_releases=args.follow_signed_releases)
    print(json.dumps(store.status(),ensure_ascii=False));return 0


if __name__=='__main__':raise SystemExit(main())
