"""Opt-in, loopback-only remote qualification origin. Never proxy owner HTTP APIs.

An authenticated HTTPS transport (e.g. Cloudflare Access + Tunnel) is an
additional deployment requirement, not supplied or activated by this module.
The local owner controls the listener, accounts and model pins. Requests can
only reach typed, scoped application operations; there is no shell or path API.
"""
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from hashlib import pbkdf2_hmac, sha256
from html import escape
from http.cookies import SimpleCookie
import base64
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, RLock, Thread
import time
from urllib.parse import parse_qs, quote
from uuid import uuid4

from . import ollama_adapter, studio_import, studio_tools, studio_server
from .studio_profiles import LOCAL_TEXT, annotate, managed, profile
from .private_state import state_database
from .vault_candidate import key, plain
from .vault_cli import opened
from .remote_identity import AccessVerifier, GatewayAssertionRejected, config as access_config, identity as access_identity, role_allowed, GATEWAY_TEAM


COOKIE = '__Host-CognitiveRemote'
ITERATIONS = 600_000
FILE_LIMIT = 8 << 20
BODY_LIMIT = 12 << 20
TEST_SCOPE = 'remote-test'
IDENT = re.compile(r'[a-f0-9]{32}\Z')
USER = re.compile(r'[A-Za-z0-9_-]{1,40}\Z')
PIN = re.compile(r'(?:sha256:)?[a-fA-F0-9]{64}\Z')
HOST = re.compile(r'(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}\Z')


class Denied(ValueError):
    pass


class IdentityDenied(Denied):
    def __init__(self, stage):
        self.stage=stage
        super().__init__('Access identity rejected')


class LaneBusy(Denied):
    pass


class ApprovalRefused(Denied):
    """This submission was refused before dispatch and its ID was unused."""


def need(condition, message='Request denied'):
    if not condition:
        raise Denied(message)


def _page_html(file, body, csrf, role):
    """Expand an authenticated page. Delivery checks use synthetic values only."""
    if file in ("studio.html", "remote_tools.html"):
        body = body.replace(b'<script ', b'<script src="/remote-recovery.js"></script><script ', 1)
        if role == "test":
            body = body.replace(b'id="performanceLink"', b'id="performanceLink" hidden', 1)
    metadata = ('<head><meta name="remote-csrf" content="' + escape(csrf, quote=True) +
                '"><meta name="remote-role" content="' + escape(role, quote=True) + '">')
    return body.replace(b'<head>', metadata.encode(), 1)


def password_hash(password, salt):
    need(isinstance(password, str) and 16 <= len(password) <= 256,
         'Password must contain 16–256 characters')
    return pbkdf2_hmac('sha256', password.encode('utf-8'), salt, ITERATIONS)


def fields(args, required=(), optional=()):
    need(type(args) is dict and set(required) <= set(args) <= set(required) | set(optional))


def identifier(value):
    need(isinstance(value, str) and IDENT.fullmatch(value))
    return value


def model_pins(value):
    need(type(value) is dict and len(value) <= 32)
    for name, pin in value.items():
        need(isinstance(name, str) and 0 < len(name) <= 160 and
             all(c.isprintable() for c in name) and isinstance(pin, str) and PIN.fullmatch(pin))
    return value


def installation_records(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_model_grants'").fetchone():
        return {}
    return {name:(identity,revision) for name,identity,revision in
            db.execute('SELECT name,identity,revision FROM personal_model_grants')}


def usable_revision(record):
    return record[1] if record and isinstance(record[1],str) and IDENT.fullmatch(record[1]) else None


def installation_states(db, records):
    """Reconcile one snapshot. Only absence from all three maps means no setup history."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                      "AND name IN ('personal_model_install','personal_model_receipts')")}
    history = (dict(db.execute("SELECT name,state FROM personal_model_install"))
               if 'personal_model_install' in tables else {})
    receipts = (dict(db.execute("SELECT name,pin FROM personal_model_receipts"))
                if 'personal_model_receipts' in tables else {})
    states = {}
    for name in history.keys() | receipts.keys() | records.keys():
        state = history.get(name)
        record = records.get(name)
        if state in ('unconfirmed','closed_unapproved') and name not in receipts and name not in records:
            states[name] = state
        elif (state == 'verified' and profile(name, receipts.get(name)) and usable_revision(record)
              and isinstance(record[0],str) and re.fullmatch('[a-f0-9]{64}',record[0])):
            states[name] = 'verified'
        elif name in history and state not in ('verified','closed_unapproved'):
            # Never clear the global unfinished-transfer hold on contradictory data.
            states[name] = 'incomplete_pending'
        else:
            states[name] = 'incomplete'
    return states


def reviewed_catalog(models, records, history, checked, *, grants):
    """Apply a bounded check only to the exact record that was checked."""
    def review(model):
        name = model['name']
        origin = model.get('studio_origin')
        state = history.get(name)
        if origin == 'verified':
            if state == 'verified' and records[name] == checked.get(name):
                return model
        elif origin != 'existing':
            return model
        elif state is None and any(name in role and role[name]==model.get('digest') for role in grants):
            # Existing permission has no installation stamp. The exact grant
            # must still be present after the (potentially slow) file checks.
            return model
        held = {k:v for k,v in model.items() if not k.startswith('official_') and k!='approval_version'}
        held['studio_origin'] = 'unverified'
        if state=='verified':
            held['file_hold'] = True
        return held
    return [review(m) for m in models] if models else models


def edit_revision(record):
    """An invalid revision can still be compared for revocation, never restored or repaired."""
    if record is None:
        return None
    return usable_revision(record) or 'incomplete-' + sha256(repr(record).encode('utf-8')).hexdigest()


def existing_allowed(db, spec, pins):
    """Old exact role maps have no installation revision. Never pool remote grants."""
    name, pin = spec['name'], spec['pin']
    stamp = spec.get('model_grant')
    if stamp is None and spec.get('local_model_owner') is True:
        return any(values.get(name) == pin for values in pins.values())
    if stamp in ('existing:personal', 'existing:test'):
        return pins[stamp.split(':')[1]].get(name) == pin
    if stamp is not None:
        return False
    # Before the role was recorded, only a registered test task could rely
    # on the test mapping. Do not relabel or rewrite an old queue entry.
    if spec['kind'] == 'unload':
        return True
    scoped = db.execute("SELECT 1 FROM scope WHERE kind='task' AND id=?", (spec.get('request'),)).fetchone()
    if scoped:
        return pins['test'].get(name) == pin and bool(db.execute(
            "SELECT 1 FROM scope WHERE kind='project' AND id=?", (spec.get('project'),)).fetchone())
    return pins['personal'].get(name) == pin


def rotate_grant(db, name, revision):
    if not isinstance(revision,str) or not IDENT.fullmatch(revision):
        return  # Do not turn a damaged revision into a usable grant on removal.
    need(db.execute("UPDATE personal_model_grants SET revision=? WHERE name=? AND revision=?",
                    (uuid4().hex,name,revision)).rowcount == 1, 'Model permissions changed')


def approval_version(revision):
    """Display staleness only. Do not expose the owner edit revision."""
    return sha256(("personal-model-view:"+identifier(revision)).encode("ascii")).hexdigest()


def import_versions(db):
    """Opaque edit generations, independent of official installation receipts."""
    versions = {(role, tag):identifier(stamp) for role, tag, stamp in
                db.execute('SELECT role,tag,stamp FROM import_versions')}
    need(('base','') in versions and ('self','') in versions)
    return versions


def import_version(versions, role, name, pin, derived=False):
    ident = studio_import.task_id(name)
    need(ident and name == 'studio-'+ident+':latest' and role in ('personal','test'))
    value = [role, name, pin, versions['base',''], versions.get((role,ident))]
    if derived:
        value.append(versions['self',''])
    return sha256(json.dumps(value, separators=(',', ':')).encode('ascii')).hexdigest()


def import_permission(db, spec, pins, versions, *, submitting=False):
    """Compare only the original role. No task contents or filesystem reads here."""
    binding = spec['model']['import_grant']
    name, pin, role = spec['name'], spec['pin'], binding['role']
    if role == 'owner':
        return binding == {'role':'owner'}
    need(role in ('personal','test'))
    if role == 'test':
        if not submitting and not db.execute("SELECT 1 FROM scope WHERE kind='task' AND id=?",
                                             (spec['request'],)).fetchone():
            return False
        if not db.execute("SELECT 1 FROM scope WHERE kind='project' AND id=?", (spec['project'],)).fetchone():
            return False
    derived = name not in pins[role]
    if derived:
        if (role != 'test' or not db.execute("SELECT self_models FROM settings WHERE id=1").fetchone()[0]
                or any(ollama_adapter.catalog_key(k)==ollama_adapter.catalog_key(name) for k in pins[role])
                or not db.execute("SELECT 1 FROM scope WHERE kind='task' AND id=?",
                                  (studio_import.task_id(name),)).fetchone()):
            return False
    elif pins[role][name] != pin:
        return False
    return binding.get('version') == import_version(versions, role, name, pin, derived)


def models_revision(db, models):
    stamps = {k:edit_revision(record) for k,record in installation_records(db).items()}
    payload = json.dumps([models,stamps,sorted(import_versions(db).items())],
                         sort_keys=True, separators=(',', ':')).encode('ascii')
    return sha256(payload).hexdigest()


def check_pin_edit(db, proposed, revision):
    """Compare both role maps inside the same transaction as the settings write."""
    saved = json.loads(db.execute('SELECT models FROM settings WHERE id=1').fetchone()[0])
    fields(saved, ('test','personal'))
    for values in saved.values():
        model_pins(values)
    # Older local clients may resubmit unchanged maps, never blind changes.
    need((saved == proposed if revision is None else revision == models_revision(db, saved)),
         'Model permissions changed')
    for role, values in proposed.items():
        for name, pin in values.items():
            if saved[role].get(name) == pin:
                continue
            need(not managed(name, pin), 'Model requires verified local install')
    for name, (_,stamp) in installation_records(db).items():
        if name in saved['personal'] and name not in proposed['personal']:
            rotate_grant(db,name,stamp)


@dataclass
class Handoff:
    """Per-login observations, never an authorization grant or bearer token.

    Only successful, scoped calls can advance the check. The short-lived job
    ID is public to the test client. It cannot resume or identify a session.
    """
    task: str = ''
    deadline: float = 0
    stage: str = ''
    project: str = ''
    batch: str = ''
    confirmed: int = 0

    def start(self):
        self.task, self.deadline = uuid4().hex, time.monotonic()+300
        self.stage, self.project, self.batch, self.confirmed = 'project', '', '', 0
        return {'task':self.task}

    def observe(self, action, args, result):
        if not self.task or self.stage != action or time.monotonic() >= self.deadline:
            return
        if action == 'project':
            self.project = result
            self.stage = 'submit'
        elif (action == 'submit' and result == self.task and args.get('kind') == 'report'
              and args.get('project') == self.project):
            self.stage = 'run'
        elif action == 'run' and args.get('ident') == self.task:
            self.stage = 'decide'
        elif action == 'decide' and args.get('ident') == self.task and args.get('action') == 'accept':
            self.stage = 'close'
        elif action == 'close' and args.get('project') == self.project:
            self.stage = 'result'
        elif action == 'result' and args.get('ident') == self.task:
            expected = studio_tools.report(b'id,amount\na,9\na,\na,-2\n')
            if result['data'] == base64.b64encode(expected).decode():
                self.stage = 'vaultUpload'
        elif action == 'vaultUpload' and result['sha'] == sha256(('Cognitive OS test '+self.task).encode()).hexdigest():
            self.batch = result['batch']
            self.stage = 'vaultSearchContent'
        elif (action == 'vaultSearchContent' and args.get('query') == self.task
              and len(args['selection']) == 1 and args['selection'][0][0] == self.batch
              and result.get('hits')):
            self.stage = 'download'

    def downloaded(self, batch):
        if self.stage == 'download' and batch == self.batch:
            self.stage = 'confirm'

    def confirm(self, args):
        fields(args, ('task','batch'))
        need(self.stage == 'confirm' and time.monotonic() < self.deadline
             and args['task'] == self.task and args['batch'] == self.batch)
        self.stage = 'done'
        self.confirmed = int(time.time())
        return {'confirmed': self.confirmed}


class RemoteAccess:
    """Persist opt-in/account expiry; process-local sessions are revoked on restart."""

    def __init__(self, instance, app, port=51191, control=None):
        self.instance, self.app, self.port = Path(instance), app, port
        self.control=control
        self.path = state_database(instance, 'remote-access.sqlite3')
        self.lock = RLock()
        self.management = RLock()
        self.sessions = {}
        self.last_contact = None
        self.inflight={'personal':0,'test':0}
        self.attempts = []
        self.http = self.thread = None
        self.listener_error = False
        self.verifier = None
        from .task_core.inspection import reopen_legacy, selecting
        with selecting(self.path), closing(
                reopen_legacy(self.path, timeout=5, initializing=True)) as db, db:
            db.executescript('''CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1),
                host TEXT NOT NULL, expires INTEGER NOT NULL, models TEXT NOT NULL,
                resume INTEGER NOT NULL CHECK(resume IN (0,1)), team TEXT NOT NULL, audience TEXT NOT NULL);
                INSERT OR IGNORE INTO settings(id,host,expires,models,resume,team,audience)
                    VALUES(1,'',0,'{"test":{},"personal":{}}',0,'','');
                CREATE TABLE IF NOT EXISTS accounts(name TEXT PRIMARY KEY, salt BLOB NOT NULL,
                  proof BLOB NOT NULL, expires INTEGER NOT NULL, enabled INTEGER NOT NULL,
                  role TEXT NOT NULL CHECK(role IN ('test','personal')), identity TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS scope(kind TEXT NOT NULL, id TEXT NOT NULL,
                  PRIMARY KEY(kind,id));
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, stamp INTEGER NOT NULL,
                  actor TEXT NOT NULL, action TEXT NOT NULL, status TEXT NOT NULL);''')
            if 'self_models' not in {r[1] for r in db.execute('PRAGMA table_info(settings)')}:
                db.execute('ALTER TABLE settings ADD COLUMN self_models INTEGER NOT NULL DEFAULT 0 CHECK(self_models IN (0,1))')
            if 'shared_release' not in {r[1] for r in db.execute('PRAGMA table_info(settings)')}:
                db.execute('ALTER TABLE settings ADD COLUMN shared_release INTEGER NOT NULL DEFAULT 0 CHECK(shared_release IN (0,1))')
            # Keep withdrawal atomic even if the owner edits the map from
            # a previous release. Only changed, previously present entries
            # need rotation. Removing a shadowing alias also ends the old
            # self-model generation. Never write in a task or catalog read.
            db.executescript("""
                CREATE TABLE IF NOT EXISTS import_versions(
                    role TEXT, tag TEXT, stamp TEXT NOT NULL, PRIMARY KEY(role,tag));
                INSERT OR IGNORE INTO import_versions VALUES('base','',lower(hex(randomblob(16))));
                INSERT OR IGNORE INTO import_versions VALUES('self','',lower(hex(randomblob(16))));
                CREATE TRIGGER IF NOT EXISTS studio_import_switch AFTER UPDATE OF self_models ON settings
                WHEN OLD.self_models IS NOT NEW.self_models
                BEGIN
                    UPDATE import_versions SET stamp=lower(hex(randomblob(16))) WHERE role='self';
                END;
                CREATE TRIGGER IF NOT EXISTS studio_import_pin AFTER UPDATE OF models ON settings
                WHEN OLD.models IS NOT NEW.models AND json_valid(OLD.models) AND json_valid(NEW.models)
                BEGIN
                    INSERT OR REPLACE INTO import_versions(role,tag,stamp)
                    SELECT roles.key,substr(lower(entry.key),instr(lower(entry.key),'studio-')+7,32),
                           lower(hex(randomblob(16)))
                    FROM json_each(OLD.models) AS roles, json_each(roles.value) AS entry
                    WHERE roles.key IN ('personal','test') AND instr(lower(entry.key),'studio-')>0
                      AND NOT EXISTS (SELECT 1 FROM json_each(NEW.models,'$.'||roles.key) AS updated
                                      WHERE updated.key=entry.key AND updated.value=entry.value);
                END;
            """)
        from .remote_assets import RemoteAssets
        from .remote_tunnel import Tunnel
        from .ship_update import ReleaseStore
        from .remote_vault import VaultTransfers
        from .official_model_setup import OfficialSetup
        self.assets=RemoteAssets(self)
        self.transfers=VaultTransfers(self)
        self.tunnel=Tunnel(self.path.parent)
        self.releases=ReleaseStore(instance)
        self.setup=OfficialSetup(self)
        from .model_install_queue import ModelInstallQueue
        self.model_install_queue=ModelInstallQueue(self)
        # Reboot restoration is opt-in and time-limited; no session survives.
        host, expiry, _, resume, team, audience = self.config()
        if host and resume and expiry > time.time():
            try:
                self.verifier=AccessVerifier(team,audience)
                self.start_listener()
            except (OSError,ImportError,ValueError): self.listener_error=True
            else:
                try:self.tunnel.start()
                except (OSError,ValueError):self.tunnel.last_error=True

    @contextmanager
    def db(self):
        from .task_core.inspection import reopen_legacy
        with closing(reopen_legacy(self.path, timeout=5)) as db, db:
            yield db

    def log(self, actor, action, status):
        with self.db() as db:
            db.execute('INSERT INTO audit(stamp,actor,action,status) VALUES(?,?,?,?)',
                       (int(time.time()), actor, action, status))
            db.execute('DELETE FROM audit WHERE id NOT IN (SELECT id FROM audit ORDER BY id DESC LIMIT 1000)')

    def config(self):
        with self.db() as db:
            host, expiry, models, resume, team, audience = db.execute('SELECT host,expires,models,resume,team,audience FROM settings').fetchone()
        pins=json.loads(models); fields(pins,('test','personal'))
        return host, expiry, {k:model_pins(v) for k,v in pins.items()}, bool(resume),team,audience

    def invalidate(self, name=None):
        self.sessions = {k: v for k, v in self.sessions.items() if name is not None and v[0] != name}

    def status(self):
        with self.lock, self.db() as db:
            host, expiry, models, resume, team, audience = self.config()
            accounts = [dict(name=n, expires=e, enabled=bool(a), role=r, identity=i) for n, e, a, r, i in db.execute(
                'SELECT name,expires,enabled,role,identity FROM accounts ORDER BY name')]
            now = int(time.time())
            self.sessions = {k: v for k, v in self.sessions.items() if v[2] > now}
            versions = self.releases.status()
            try:
                from jwt import PyJWKClient
                from jwt.algorithms import RSAAlgorithm
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
                auth_ready = all((PyJWKClient, RSAAlgorithm, Ed25519PublicKey))
            except (ImportError, OSError):
                auth_ready = False
            return dict(host=host, expires=expiry, models=models, accounts=accounts,resume=resume,team=team,audience=audience,
                        models_revision=models_revision(db, models),
                        managed_models={name:preset.digest for name,preset in LOCAL_TEXT.items()},
                        automatic=versions['automatic'], trusted=versions['trusted'], auth_ready=auth_ready,
                        self_models=bool(db.execute('SELECT self_models FROM settings').fetchone()[0]),
                        shared_release=bool(db.execute('SELECT shared_release FROM settings').fetchone()[0]),
                        listening=self.http is not None and expiry > now, listener_error=self.listener_error,
                        port=self.http.server_port if self.http else self.port,
                        last_contact=self.last_contact, tunnel=self.tunnel.status(),vault_cleanup_pending=len(self.transfers.pending_cleanup),
                        sessions=[dict(name=v[0], role=v[3], expires=min(expiry,v[2]), receipt=v[5].task[:8] if v[5].confirmed else '',
                                       checked_at=v[5].confirmed) for v in self.sessions.values() if expiry > now],
                        audit=[dict(stamp=t, actor=a, action=b, status=c) for t,a,b,c in db.execute(
                            'SELECT stamp,actor,action,status FROM audit ORDER BY id DESC LIMIT 50')])

    def owner(self, operation, **args):
        """Called exclusively by the existing local owner session."""
        if operation == 'personalModelStatus':
            fields(args)
            return [dict(row,queue_supported=True) for row in self.personal_models()]
        if operation == 'personalModelQueueStatus':
            fields(args)
            return self.model_install_queue.status()
        if operation == 'personalModelEnqueue':
            fields(args, ('name','pin','confirmed'))
            return self.model_install_queue.enqueue(**args)
        if operation == 'personalModelQueueCancel':
            fields(args, ('id',))
            return self.model_install_queue.cancel(**args)
        if operation == 'personalModelQueueRecover':
            fields(args, ('id','name','pin','confirmed'))
            return self.model_install_queue.recover(**args)
        if operation in ('personalModelDiscardNamed','personalModelDiscardCheck','personalModelDiscardEmptyOrphans'):
            from .model_cleanup import discard_named, check_discard, discard_empty_orphans
            fields(args, ('id','name','pin','confirmed'))
            return {'personalModelDiscardNamed':discard_named,'personalModelDiscardCheck':check_discard,
                    'personalModelDiscardEmptyOrphans':discard_empty_orphans}[operation](self,**args)
        if operation == 'personalModelQueueRetryClean':
            fields(args, ('id','name','pin','confirmed'))
            return self.model_install_queue.retry_clean(**args)
        if operation == 'personalModelQueueResume':
            fields(args, ('confirmed',))
            return self.model_install_queue.resume(**args)
        if operation in ('personalModel', 'personalModelClose', 'personalModelReapprove', 'enable', 'firstTest'):
            if not self.management.acquire(blocking=False):
                raise ValueError("有本机管理操作正在进行。本次未排队，请刷新核对。")
            try:
                return self._owner(operation, **args)
            finally:
                self.management.release()
        with self.management:
            return self._owner(operation,**args)

    def _owner(self, operation, **args):
        if operation == 'status':
            fields(args)
            return self.status()
        if operation == 'personalModel':
            fields(args, ('name', 'pin', 'approve'), ('revision',))
            return self.set_personal_model(**args)
        if operation == 'personalModelReapprove':
            fields(args, ('name','pin','revision','confirmed'))
            need(args.pop('confirmed') is True)
            return self.set_personal_model(**args,approve=True,restore=True)
        if operation == 'personalModelClose':
            fields(args, ('name', 'pin', 'confirmed'))
            return self.close_personal_install(**args)
        if operation=='connectorCheck':
            fields(args)
            return {'sha':self.tunnel.available(),'status':self.tunnel.status()}
        if operation=='connectorStart':
            fields(args,('token','sha','resume'))
            need(self.status()['listening'],'Enable authenticated origin first')
            self.tunnel.configure(**args)
            self.log('owner',operation,'ok')
            return self.status()
        if operation=='connectorStop':
            fields(args)
            self.tunnel.stop(forget=True)
            self.log('owner',operation,'ok')
            return self.status()
        if operation=='retireTest':
            fields(args,('confirm',))
            need(args['confirm']=='RETIRE_TEST_SCOPE','Explicit local test-scope retirement required')
            return self.retire_test()
        if operation=='releaseTrust':
            fields(args,('public_key','automatic'))
            need(isinstance(args['public_key'],str) and re.fullmatch('[a-fA-F0-9]{64}',args['public_key']))
            self.releases.trust(bytes.fromhex(args['public_key']),args['automatic'])
            self.log('owner','releaseTrust','ok')
            return self.releases.status()
        if operation == 'disable':
            fields(args)
            self.stop()
            self.tunnel.stop(forget=True)
            with self.db() as db:
                db.execute('UPDATE settings SET expires=0,resume=0 WHERE id=1')
            self.log('owner', 'disable', 'ok')
            return self.status()
        with self.lock:
            if operation == 'pauseTest':
                fields(args)
                with self.db() as db:
                    db.execute("UPDATE accounts SET enabled=0 WHERE role='test'")
                self.sessions = {k:v for k,v in self.sessions.items() if v[3]!='test'}
            elif operation == 'account':
                fields(args, ('name','password','hours','role','identity'))
                name, hours, role = args['name'], args['hours'], args['role']
                identity=access_identity(args['identity'])
                need(role in ('test','personal') and isinstance(name,str) and USER.fullmatch(name) and
                     type(hours) is int and 1 <= hours <= (168 if role=='test' else 8760))
                need(role_allowed(self.config()[4],role,identity),'Identity is not allowed for this role and transport')
                salt = secrets.token_bytes(32)
                proof = password_hash(args['password'], salt)
                with self.db() as db:
                    count = db.execute('SELECT count(*) FROM accounts WHERE name<>?', (name,)).fetchone()[0]
                    need(count < 16, 'Account limit')
                    need(not db.execute('SELECT 1 FROM accounts WHERE identity=? AND name<>?',(identity,name)).fetchone(),
                         'One application account per Access identity')
                    db.execute('INSERT OR REPLACE INTO accounts VALUES(?,?,?,?,1,?,?)',
                               (name, salt, proof, int(time.time())+hours*3600,role,identity))
                self.invalidate(name)
            elif operation in ('revoke','delete','disable-account'):
                fields(args, ('name',))
                name = args['name']
                need(isinstance(name,str) and USER.fullmatch(name))
                self.invalidate(name)
                with self.db() as db:
                    if operation == 'delete':
                        db.execute('DELETE FROM accounts WHERE name=?',(name,))
                    elif operation == 'disable-account':
                        db.execute('UPDATE accounts SET enabled=0 WHERE name=?',(name,))
            elif operation in ('admitAsset','revokeAsset'):
                fields(args,('ident',)); ident=identifier(args['ident'])
                if operation=='admitAsset':
                    with self.app.assets.db() as db:
                        need(db.execute('SELECT 1 FROM assets WHERE id=? AND trash=0',(ident,)).fetchone())
                    need(len(self.assets.visible('test'))<400)
                    self.register('admitted-asset',ident)
                else:
                    with self.db() as db:db.execute("DELETE FROM scope WHERE kind='admitted-asset' AND id=?",(ident,))
            elif operation in ('enable','firstTest'):
                # Only an unconfigured local instance is eligible. No replacement
                # of existing accounts, test data, model pins or restart settings.
                first = operation == 'firstTest'
                if first:
                    fields(args, ('host','team','audience','hours','protected_transport','identity','password'))
                    identity = access_identity(args.pop('identity'))
                    need((role_allowed(args['team'],'test',identity) if args['team']==GATEWAY_TEAM else identity.startswith('email:')) and type(args['hours']) is int and 1 <= args['hours'] <= 168)
                    salt = secrets.token_bytes(32)
                    proof = password_hash(args.pop('password'), salt)
                    args.update(models={'test':{},'personal':{}}, resume=False)
                fields(args, ('host','hours','models','protected_transport','resume','team','audience'),
                       ('self_models','shared_release','models_revision'))
                host, hours, pins = args['host'], args['hours'], args['models']
                fields(pins,('test','personal')); pins={k:model_pins(v) for k,v in pins.items()}
                need(isinstance(host,str) and HOST.fullmatch(host) and not host.endswith('.localhost') and
                     type(hours) is int and 1 <= hours <= 8760 and args['protected_transport'] is True and type(args['resume']) is bool,
                     'Require a protected HTTPS hostname, limited expiry and local owner confirmation')
                need(type(args.get('self_models',False)) is bool and type(args.get('shared_release',False)) is bool)
                access_config(args['team'],args['audience'])
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    check_pin_edit(db, pins, args.get('models_revision'))
                    if args.get('models_revision') is None:
                        need(bool(db.execute('SELECT self_models FROM settings').fetchone()[0])
                             ==args.get('self_models',False), 'Model permissions changed')
                    try: verifier=AccessVerifier(args['team'],args['audience'])
                    except ImportError: raise Denied('Install requirements-remote.txt before enabling') from None
                    if first:
                        need(self.http is None and not db.execute('SELECT 1 FROM accounts').fetchone()
                             and not db.execute('SELECT 1 FROM scope').fetchone()
                             and db.execute("SELECT 1 FROM settings WHERE host='' AND expires=0").fetchone(),
                             'Already configured')
                        db.execute("INSERT INTO accounts VALUES('handoff',?,?,?,1,'test',?)",
                                   (salt,proof,int(time.time())+hours*3600,identity))
                    need(db.execute('SELECT 1 FROM accounts WHERE enabled=1 AND expires>?',
                                    (int(time.time()),)).fetchone(), 'Create an active test account first')
                    if self.http is None:
                        try:self.start_listener()
                        except OSError:raise Denied('Listener unavailable') from None
                    db.execute('UPDATE settings SET host=?,expires=?,models=?,resume=?,team=?,audience=?,self_models=?,shared_release=? WHERE id=1',
                               (host,int(time.time())+hours*3600,json.dumps(pins),int(args['resume']),args['team'],args['audience'],int(args.get('self_models',False)),int(args.get('shared_release',False))))
                self.verifier=verifier
                self.invalidate()
            else:
                raise Denied('Unknown owner operation')
            self.log('owner', operation, 'ok')
        return self.status()

    def retire_test(self):
        """Revoke contractors without affecting personal remote access.

        Withdraw test Vault batches using the existing evidence ledger, cancel
        staged upload bytes, delete exclusively test-owned Studio projects
        once quiescent. Never erase immutable Vault history or shared models.
        """
        with self.lock:
            with self.db() as db:
                names=[r[0] for r in db.execute("SELECT name FROM accounts WHERE role='test'")]
                db.execute("DELETE FROM accounts WHERE role='test'")
                db.execute("UPDATE settings SET self_models=0,shared_release=0 WHERE id=1")
                models=self.config()[2];models['test']={}
                db.execute('UPDATE settings SET models=? WHERE id=1',(json.dumps(models),))
                db.execute("DELETE FROM scope WHERE kind='admitted-asset'")
            for name in names:self.invalidate(name)
            need(self.inflight['test']==0 and not self.transfers.busy('test'),'Test accounts revoked; wait for already accepted operations before retirement')
            ids=self.scoped_ids('task');projects=self.scoped_ids('project')
            removed=[];blocked=[]
            with self.app.transaction() as db:
                for p in sorted(projects):
                    tasks=list(db.execute('SELECT id,state FROM tasks WHERE project=?',(p,)))
                    if any(r['id'] not in ids or r['state'] in ('running','unknown') for r in tasks):
                        blocked.append(p);continue
                    for r in tasks:
                        db.execute('DELETE FROM events WHERE task=?',(r['id'],))
                        db.execute('DELETE FROM tasks WHERE id=?',(r['id'],))
                    db.execute('DELETE FROM projects WHERE id=?',(p,));removed.append(p)
            with self.db() as db:
                for p in removed:db.execute("DELETE FROM scope WHERE kind='project' AND id=?",(p,))
                with self.app.transaction(False) as studio:
                    for i in ids:
                        if not studio.execute('SELECT 1 FROM tasks WHERE id=?',(i,)).fetchone():
                            db.execute("DELETE FROM scope WHERE kind='task' AND id=?",(i,))
            with opened(self.instance) as vault:
                batches=[r[0] for r in vault.c.execute("SELECT id FROM requests WHERE scope=? AND state='published' AND id NOT IN (SELECT id FROM withdrawn)",(TEST_SCOPE,))]
                for i in batches:vault.withdraw(i)
            transfers_cancelled=self.transfers.retire('test')
            with self.db() as db:
                outstanding=db.execute("SELECT id FROM uploads WHERE role='test' AND state NOT IN ('done','cancelled')").fetchall()
            uploads=[self.assets.sync('test',i) for i, in outstanding]
            cancelled=[];pending=[]
            for u in uploads:
                if u['state'] in ('receiving','failed','interrupted'):
                    self.assets.upload('test','assetUploadCancel',{'id':u['id']});cancelled.append(u['id'])
                elif u['state']=='importing':pending.append(u['id'])
            with self.db() as db:
                db.execute("DELETE FROM uploads WHERE role='test' AND state IN ('done','cancelled')")
            self.log('owner','retireTest','ok')
            return dict(accounts_revoked=len(names),projects_removed=len(removed),projects_blocked=blocked,
                        vault_withdrawn=len(batches),vault_transfers_cancelled=transfers_cancelled,vault_history_retained=True,uploads_cancelled=len(cancelled),
                        uploads_busy=pending,assets_to_review=sorted(self.scoped_ids('asset')),
                        shared_engine_cleanup_requires_owner=True)

    def contact(self, stage):
        # Owner-only hint. Never store request fields or use this as proof of access.
        with self.lock:
            self.last_contact = dict(stage=stage, stamp=int(time.time()))

    def start_listener(self):
        self.last_contact = None
        self.http = make_server(self, self.port)
        self.thread = Thread(target=self.http.serve_forever, name='remote-test-origin')
        self.thread.start()
        self.listener_error=False

    def stop(self):
        # No new request can authenticate after detaching the listener. Already
        # accepted tasks may finish, preserving the real task ledger.
        with self.lock:
            self.invalidate()
            server, thread = self.http, self.thread
            self.http = self.thread = None
            self.verifier = None
        if server:
            server.shutdown()
            server.server_close()
            thread.join()
        self.model_install_queue.stop()
        self.tunnel.stop()
        self.transfers.join()
        self.setup.join()

    def active(self, host):
        with self.lock:
            expected, expiry, _, _, _, _ = self.config()
            return self.http is not None and expiry > time.time() and expected == host

    def verified_identity(self, header):
        with self.lock:
            verifier=self.verifier
        need(verifier is not None)
        try:return verifier.verify(header)
        except GatewayAssertionRejected as exc:raise IdentityDenied(exc.stage) from None
        except ValueError:raise Denied('Access identity rejected') from None

    def login(self, name, password, identity, *, test_only=False):
        need(isinstance(name,str) and USER.fullmatch(name) and isinstance(password,str) and 16<=len(password)<=256)
        with self.lock:
            now = time.time()
            self.attempts = [t for t in self.attempts if t > now-60]
            need(len(self.attempts) < 8, 'Try again later')
            self.attempts.append(now)
            with self.db() as db:
                row = db.execute('SELECT salt,proof,expires,enabled,role,identity FROM accounts WHERE name=?',(name,)).fetchone()
            salt, proof, expiry, enabled, role, expected = row or (b'\0'*32,b'\0'*32,0,0,'test','')
            valid = secrets.compare_digest(password_hash(password,salt),proof)
            if not (valid and enabled and expiry > now and identity==expected and role_allowed(self.config()[4],role,identity) and (not test_only or role=='test')):
                self.log('anonymous','login','denied')
                raise Denied('Invalid account or password')
            self.sessions = {k:v for k,v in self.sessions.items() if v[2]>now}
            need(len(self.sessions)<32, 'Session limit')
            token = secrets.token_urlsafe(32)
            self.sessions[sha256(token.encode()).digest()] = (name,secrets.token_urlsafe(32),min(expiry,int(now)+8*3600),role,identity,Handoff())
            self.log(name, 'login', 'ok')
            return token

    def session(self, token, identity):
        if not isinstance(token,str) or len(token)>128:
            return None
        with self.lock:
            value = self.sessions.get(sha256(token.encode()).digest())
            if value and value[4]==identity and value[2]>time.time() and self.http is not None and self.config()[1]>time.time() and role_allowed(self.config()[4],value[3],identity):
                return value
            return None

    def logout(self, token):
        with self.lock:
            self.sessions.pop(sha256(token.encode()).digest(),None)

    def scoped(self, kind, ident):
        identifier(ident)
        with self.db() as db:
            need(db.execute('SELECT 1 FROM scope WHERE kind=? AND id=?',(kind,ident)).fetchone())

    def register(self, kind, ident):
        identifier(ident)
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO scope VALUES(?,?)',(kind,ident))

    def model_origin(self, name, pin):
        """Owner-local provenance only. Role checks are independent and still mandatory."""
        with self.lock, self.db() as db:
            db.execute("BEGIN")
            state = installation_states(db, installation_records(db)).get(name)
            if state is not None:
                return 'verified' if state == 'verified' and profile(name, pin) else 'unverified'
            # Existing role mappings may predate installation receipts. Retain
            # those exact mappings without implying a new Studio installation.
            pins = json.loads(db.execute('SELECT models FROM settings WHERE id=1').fetchone()[0])
            if pin and any(model_pins(pins[role]).get(name) == pin for role in ('personal','test')):
                return 'existing'
            return 'unverified'

    def _checked_files(self, names):
        """No registry call, weight reads or activation. Execution still rechecks."""
        from .studio_install import check_current_files
        checked = {}
        if not names:
            return checked
        with self.db() as db:
            db.execute('BEGIN')
            records = installation_records(db)
            history = installation_states(db,records)
        # Do not hold the settings transaction across a service probe.
        for name in names:
            if history.get(name)=='verified':
                try:
                    check_current_files(self,name,records[name][0])
                except (ValueError,RuntimeError):
                    continue
                checked[name] = records[name]
        return checked

    def _catalog_checks(self, models, pins=None):
        return self._checked_files({m['name'] for m in models or () if m.get('studio_origin')=='verified'
                                    and profile(m['name'],m.get('digest'))
                                    and (pins is None or pins.get(m['name'])==m['digest'])})

    def checked_catalog(self, models, pins=None):
        models = self.app.review_imports(models, pins)
        if not any(m.get('studio_origin') in ('verified','existing') for m in models or ()):
            return models
        checked = self._catalog_checks(models,pins)
        with self.db() as db:
            db.execute('BEGIN')
            records = installation_records(db)
            saved = json.loads(db.execute('SELECT models FROM settings WHERE id=1').fetchone()[0])
            grants = [model_pins(saved[role]) for role in ('personal','test')]
            return reviewed_catalog(models,records,installation_states(db,records),checked,grants=grants)

    def personal_models(self):
        """Only check previously registered presets. No general scan or account details."""
        checked = self._checked_files(LOCAL_TEXT)
        with self.lock, self.db() as db:
            db.execute('BEGIN')
            pins = model_pins(json.loads(db.execute("SELECT models FROM settings WHERE id=1").fetchone()[0])['personal'])
            records = installation_records(db)
            history = installation_states(db,records)
            rows = [dict(name=name, label=preset.label, current=pins.get(name), expected=preset.digest,
                         size=preset.size, suggested_free_mib=preset.minimum, license_name=preset.license_name, installation=history.get(name),
                         revision=edit_revision(records.get(name)),
                         recheck=name not in pins and history.get(name)=='verified',
                         conflict=name in pins and not profile(name, pins[name]))
                    for name, preset in LOCAL_TEXT.items()]
        from .model_cleanup import owner_cleanup_rows
        cleanup=owner_cleanup_rows(self)
        for row in rows:
            name = row['name']
            if row['installation'] in ('closed_unapproved','incomplete_pending') and name in cleanup and cleanup[name]['pin']==row['expected']:
                row['cleanup']=cleanup[name]
            if row['installation']=='incomplete_pending' and row.get('cleanup',{}).get('phase')=='requesting':
                try:
                    with self.gpu_guard(reconcile=True):row['cleanup_engine']=self._install_engine_state()
                except LaneBusy:row['cleanup_engine']='busy'
            if row['installation']=='verified' and records[name]!=checked.get(name):
                row['file_hold'] = True
                row['recheck'] = False
        # No settings lock during the probe. This preview is never sufficient
        # to close an attempt, even if the engine appears stopped.
        if 'unconfirmed' in history.values():
            try:
                with self.gpu_guard(reconcile=True):
                    evidence = self._install_engine_state()
            except LaneBusy:
                evidence = 'busy'
            for row in rows:
                if row['installation'] == 'unconfirmed':
                    row['engine_check'] = evidence
        if any(k not in LOCAL_TEXT and v in ('unconfirmed','incomplete_pending') for k,v in history.items()):
            for row in rows:
                row['other_pending'] = True
        return rows

    def _install_engine_state(self):
        """Local control lock held. Never infer process ownership from a port."""
        from .studio_install import supported
        if self.control is None or not supported(self.control.services.root):
            return 'unknown'
        try:
            service = self.control.services.status()
        except (OSError, ValueError, RuntimeError):
            return 'unknown'
        if (service.get("state") in ("stopped","exited") and service.get("owned") is False
                and "pid" in service and service["pid"] is None and service.get("port_busy") is False):
            return 'stopped'
        if service.get("owned") is True:
            return 'managed'
        if service.get("port_busy") is True:
            return 'occupied'
        return 'unknown'

    def grant_revision(self, name, *, check_files=False):
        with self.lock, self.db() as db:
            db.execute('BEGIN')
            records = installation_records(db)
            record = records.get(name)
            if check_files:
                need(installation_states(db,records).get(name) in (None,'verified'),
                     '模型安装记录不完整，不能核实原许可。')
        if record and check_files:
            from .studio_install import check_current_files
            check_current_files(self,name,record[0])
        # A local release can still unload a resident model without inference.
        return usable_revision(record)

    def import_grant(self, spec, role):
        if role is None:
            return dict(role='owner')
        name, pin = spec['name'], spec['pin']
        with self.lock:
            self.approved(role,name,pin)
            with self.db() as db:
                db.execute('BEGIN')
                pins = json.loads(db.execute('SELECT models FROM settings').fetchone()[0])
                versions = import_versions(db)
                grant = dict(role=role,version=import_version(versions,role,name,pin,name not in pins[role]))
                candidate = dict(spec,model=dict(spec['model'],import_grant=grant))
                need(import_permission(db,candidate,pins,versions,submitting=True))
                return grant

    def check_import_grant(self, spec):
        binding = spec['model'].get('import_grant')
        need(isinstance(binding,dict) and binding.get('role') in ('owner','personal','test'),
             '缺少原导入任务的提交角色或许可版本。')
        role = binding['role']
        if role == 'owner':
            need(binding == {'role':'owner'})
            return
        with self.lock:
            # Includes test asset ownership and verified import receipts.
            self.approved(role,spec['name'],spec['pin'])
            with self.db() as db:
                db.execute('BEGIN')
                pins = json.loads(db.execute('SELECT models FROM settings').fetchone()[0])
                need(import_permission(db,spec,pins,import_versions(db)), '原导入任务的模型许可已变化。')

    def check_existing_grant(self, spec):
        with self.lock, self.db() as db:
            db.execute('BEGIN')
            pins = json.loads(db.execute('SELECT models FROM settings WHERE id=1').fetchone()[0])
            fields(pins, ('test','personal'))
            for values in pins.values():
                model_pins(values)
            records = installation_records(db)
            need(spec['name'] not in records and
                 (spec['kind']=='unload' or spec['name'] not in installation_states(db,records))
                 and existing_allowed(db, spec, pins),
                 '原任务的模型许可已变化，不能改用其他角色的许可。')

    def snapshot_hints(self, data, role=None):
        """Report a shared installation hold separately from per-task permissions."""
        self.queue_hints(data['tasks'], role)
        self.install_hint(data, role)

    def install_hint(self, data, role=None):
        """Existing owner reads may reveal a hold, never another model or its grant."""
        if self.control is None or role not in (None, 'personal'):
            return
        # The pending transfer can belong to a different model and can
        # survive a restart. Read only its state, without probing the engine.
        from .ship_update import model_install_hold
        hold = model_install_hold(self.instance, integrated=True)
        if hold:
            data['install_hold'] = hold

    def queue_hints(self, tasks, role=None):
        """Annotate fresh, already scoped snapshot rows. Never grant or persist permission."""
        queue, imports = [], []
        for task in tasks:
            # A verified conversation anchor may be resumed, but only with
            # the precise approval version originally attached to that turn.
            # Read the existing spec; never derive continuity from today's grant.
            if role=='personal' and task.get('state') in ('review','accepted') and not task.get('revoked'):
                try:
                    previous=json.loads(task['spec'])
                    marker=previous.get('model',{}).get('chat_receipts',{})
                    if (previous.get('kind')=='text' and marker.get('version')==2 and marker.get('role')=='personal'
                            and previous.get('request')==task['id'] and previous.get('project')==task['project']):
                        stamp=previous.get('model_grant')
                        grant=previous['model'].get('import_grant',{})
                        if isinstance(stamp,str) and IDENT.fullmatch(stamp):
                            task['approval_version']=approval_version(stamp)
                        elif isinstance(grant,dict) and grant.get('role')=='personal' and re.fullmatch('[a-f0-9]{64}',str(grant.get('version',''))):
                            task['approval_version']=grant['version']
                except (ValueError,TypeError,KeyError,AttributeError):pass
            draft = role=='personal' and task['state'] in ('failed','abandoned')
            load_check = role=='personal' and not task['revoked'] and task['state'] in ('running','unknown','review')
            if not draft and not load_check and (task['state'] != 'queued' or task['revoked']):
                continue
            try:
                spec = json.loads(task['spec'])
            except (ValueError, TypeError):
                continue
            if (not draft and not load_check and role is not None and isinstance(spec,dict)
                    and isinstance(spec.get("model"),dict) and "chat_receipts" in spec["model"]):
                chat = spec["model"]["chat_receipts"]
                if not isinstance(chat,dict) or chat.get("role") != role:
                    task['run_hold'] = 'original_role'
                    continue
            if task.get('run_hold')=='context_changed':
                continue
            if load_check and (not isinstance(spec,dict) or spec.get('kind')!='load'):
                continue
            if (role is not None and isinstance(spec,dict) and isinstance(spec.get("model"),dict)
                    and 'answer_reference' in spec['model']):
                if not draft:
                    task['run_hold'] = 'owner_only'
                continue
            # A catalog refresh may precede the next task snapshot. Bind
            # the row to its original approval, even across re-approval.
            if role=='personal' and not task['revoked'] and isinstance(spec,dict):
                stamp = spec.get('model_grant')
                if (isinstance(stamp,str) and IDENT.fullmatch(stamp)
                        and (spec.get('kind')=='text' or not draft and spec.get('kind') in ('load','embedding','unload'))
                        and spec.get('request')==task['id'] and spec.get('project')==task['project']):
                    task['approval_version'] = approval_version(stamp)
            if (isinstance(spec,dict) and isinstance(spec.get('model'),dict)
                    and 'import_receipt' in spec['model']):
                grant = spec['model'].get('import_grant')
                if role=='personal' and isinstance(grant,dict) and grant.get('role')=='personal':
                    task['approval_version'] = grant.get('version')
                if not draft and not load_check:
                    imports.append((task,spec))
                continue
            if draft or load_check:
                continue
            if (isinstance(spec,dict) and spec.get('kind') in ('text','load','unload','embedding')
                    and managed(spec.get('name'),spec.get('pin'))):
                queue.append((task,spec))
        if not queue and not imports:
            return
        # One consistent read for the whole page. No file verification, model
        # probes, task payloads or imported assets are needed to report a hold.
        try:
            need(plain(self.path).stat().st_nlink == 1)
            with closing(sqlite3.connect(self.path.absolute().as_uri()+'?mode=ro',
                                         uri=True,timeout=0.25)) as db:
                db.execute('BEGIN')
                raw, = db.execute('SELECT models FROM settings WHERE id=1').fetchone()
                pins = json.loads(raw)
                fields(pins,('test','personal'))
                for values in pins.values():
                    model_pins(values)
                if imports:
                    versions = import_versions(db)
                    for task,spec in imports:
                        grant = spec['model'].get('import_grant')
                        if grant is None:
                            # A previous queue format cannot establish who
                            # submitted an import. Never infer it from today's pins.
                            task['run_hold'] = 'original_role'
                        elif (not isinstance(grant,dict) or spec.get('request')!=task['id']
                                or spec.get('project')!=task['project']):
                            task['run_hold'] = 'unconfirmed'
                        elif role is not None and grant.get('role')!=role:
                            task['run_hold'] = 'owner_only' if grant.get('role')=='owner' else 'original_role'
                        elif not import_permission(db,spec,pins,versions):
                            # Only an exact personal binding can retire the
                            # corresponding choice and recover this tab's question.
                            personal = (role=='personal' and grant.get('role')=='personal'
                                        and set(grant)=={'role','version'}
                                        and isinstance(grant['version'],str)
                                        and re.fullmatch('[a-f0-9]{64}',grant['version'])
                                        and spec['model'].get('name')==spec.get('name')
                                        and spec['model'].get('digest')==spec.get('pin')
                                        and grant['version']!=import_version(versions,role,spec['name'],spec['pin']))
                            task['run_hold'] = 'grant_changed' if personal else 'original_role'
                if not queue:
                    return
                grants = installation_records(db)
                history = installation_states(db,grants)
                records = {k:usable_revision(record) for k,record in grants.items()}
                existing = {task['id']:existing_allowed(db, spec, pins) for task, spec in queue
                            if isinstance(spec.get('name'),str) and spec['name'] not in records
                            and isinstance(spec.get('pin'),str)}
        except (Denied,OSError,sqlite3.Error,ValueError,TypeError,KeyError):
            for task,_ in queue+imports:
                task['run_hold'] = 'unconfirmed'
            return
        for task,spec in queue:
            name, pin = spec.get('name'), spec.get('pin')
            if not isinstance(name,str) or not isinstance(pin,str) or not pin:
                task['run_hold'] = 'unconfirmed'
                continue
            current, stamp = records.get(name), spec.get('model_grant')
            if (stamp == 'owner' or spec.get('local_model_owner') is True) and role is not None:
                task['run_hold'] = 'owner_only'
            elif spec['kind'] != 'unload' and history.get(name) not in (None,'verified'):
                task['run_hold'] = 'unconfirmed'
            elif current is None and name in records:
                if role is not None or spec['kind']!='unload' or stamp is not None:
                    task['run_hold'] = 'unconfirmed'
            elif current is None:
                if not existing.get(task['id']) and stamp in (None,'existing:personal','existing:test'):
                    task['run_hold'] = 'original_role'
                elif not existing.get(task['id']) or (role is not None and pins[role].get(name) != pin):
                    task['run_hold'] = 'unconfirmed'
            elif stamp not in ('owner','test') and stamp != current:
                # A lost row or a legacy task is not proof of a new grant.
                known = isinstance(stamp,str) and IDENT.fullmatch(stamp)
                task['run_hold'] = 'grant_changed' if known else 'unconfirmed'
            elif ((role is not None and pins[role].get(name) != pin)
                  or (stamp == 'test' and pins['test'].get(name) != pin)
                  or (stamp == current and pins['personal'].get(name) != pin)):
                task['run_hold'] = 'unconfirmed'

    @staticmethod
    def _restore_record(db, name, revision):
        records = installation_records(db)
        need(installation_states(db,records).get(name)=='verified'
             and records[name][1] == identifier(revision), 'Model permissions changed')
        need(not db.execute("SELECT 1 FROM personal_model_install WHERE state IS NULL OR "
                            "state NOT IN ('verified','closed_unapproved')").fetchone())
        pin, = db.execute("SELECT pin FROM personal_model_receipts WHERE name=?", (name,)).fetchone()
        return pin,records[name][0]

    def close_personal_install(self, name, pin, confirmed):
        """Acknowledge an interrupted attempt only. Never adopt or remove files."""
        from .studio_install import supported
        need(confirmed is True and profile(name, pin) is not None and pin == LOCAL_TEXT[name].digest)
        need(self.control is not None and supported(self.control.services.root))
        with self.gpu_guard(reconcile=True), self.lock, self.db() as db:
            if self._install_engine_state() != 'stopped':
                raise ValueError("尚未确认原引擎已停止，保留安装记录。不会主动停止引擎。")
            db.execute("BEGIN IMMEDIATE")
            need(name not in self.pins("personal"))
            need(installation_states(db,installation_records(db)).get(name)=='unconfirmed')
            need(db.execute("UPDATE personal_model_install SET state='closed_unapproved' "
                            "WHERE name=? AND state='unconfirmed'", (name,)).rowcount == 1)
            db.execute("INSERT INTO audit(stamp,actor,action,status) VALUES(?,?,?,?)",
                       (int(time.time()), "owner", "personalModel:"+name, "closed_unapproved"))
        return self.personal_models()

    @staticmethod
    def _recover_record(db, name, pin, queue_id):
        """Exact prior admitted queue attempt, not an arbitrary local model."""
        records = installation_states(db, installation_records(db))
        state = records.get(name)
        need(state in ('unconfirmed','closed_unapproved'))
        need(not any(n != name and v in ('unconfirmed','incomplete_pending')
                     for n,v in records.items()))
        need(db.execute("SELECT name,pin,state,recovery FROM personal_model_queue WHERE id=?",
                        (queue_id,)).fetchone() == (name,pin,'running',1))
        # The worker's reservation is the only allowed source of recovery authority.
        return state

    def prepare_queued_install_engine(self, queue_id, name, pin, recovery, *, stopping):
        """Only a locally admitted running queue row may start the managed engine.

        A fresh startup cannot cross an unconfirmed-transfer hold. Existing
        owner/recovery guards still recheck the exact files and permit before pull.
        """
        from .model_install_queue import QueueEngineNotReady
        from .studio_install import supported
        if self.control is None or not supported(self.control.services.root):
            raise QueueEngineNotReady("missing")
        with self.gpu_guard(reconcile=recovery):
            if self.app.gpu_busy():raise LaneBusy('Studio GPU lane busy')
            with self.db() as db:
                db.execute('BEGIN')
                need(db.execute("SELECT name,pin,state,recovery FROM personal_model_queue WHERE id=?",(queue_id,)).fetchone()==
                     (name,pin,'running',int(recovery)))
                history=installation_states(db,installation_records(db))
                state=history.get(name)
                need(state in ('unconfirmed','closed_unapproved') if recovery else state is None)
                need(not any(n!=name and v in ('unconfirmed','incomplete_pending') for n,v in history.items()))
            hold=self.control.runtime.shared_hold()
            if hold not in (None,'model_install_pending' if recovery and state=='unconfirmed' else None):
                raise LaneBusy('Shared GPU state unresolved')
            self.prepare_managed_engine(hold,stopping=stopping)

    def prepare_managed_engine(self,hold,*,stopping):
        """Caller owns action and explicit management guards. No new permission."""
        from .model_install_queue import QueueEngineNotReady
        from .studio_install import report
        from .demand_runtime import START_TIMEOUT
        services=self.control.services;runtime=self.control.runtime
        try:before=services.status()
        except (OSError,ValueError,RuntimeError):
            raise QueueEngineNotReady("unknown") from None
        owned=before.get('owned') is True and type(before.get('pid')) is int and before['pid']>0
        if not owned and (hold or stopping() or before.get('owned') is not False or before.get('pid') is not None or
            before.get('port_busy') is not False or before.get('state') not in ('stopped','exited') or
            before.get('installed') is not True):
            raise QueueEngineNotReady("unconfirmed" if hold else "stopping" if stopping() else "external" if before.get("port_busy") is True else "missing" if before.get("installed") is False else "unknown")
        report('waiting_engine_ready' if owned else 'starting_engine')
        runtime.cancel_timer()
        try:
            if not owned:
                services.start()
                runtime.automatic=not runtime.pinned
            new_process=services.process
            end=time.monotonic()+START_TIMEOUT
            while not stopping() and time.monotonic()<end:
                current=services.status()
                if (current.get('owned') is not True or type(current.get('pid')) is not int or current['pid']<=0 or
                    services.process is not new_process):break
                if ollama_adapter.status()['api']=='ready':
                    after=services.status()
                    if (after.get('owned') is True and after.get('pid')==current['pid'] and
                        services.process is new_process):return
                    break
                time.sleep(.5)
        except (OSError,ValueError,RuntimeError):
            pass
        # Never terminate a process here, adopt PID, or retry the start.
        raise QueueEngineNotReady("stopping" if stopping() else "start_failed")

    def set_personal_model(self, name, pin, approve, revision=None, *, restore=False, recover_queue_id=None):
        """Mutate one exact role pin, never the listener, sessions or other roles."""
        need(type(approve) is bool and profile(name, pin) is not None)
        need(recover_queue_id is None or (approve and not restore and revision is None))
        with self.gpu_guard(reconcile=not approve or recover_queue_id is not None):
            if approve:
                from .studio_install import fresh_install, recheck_install, recover_install
                need(len(self.pins('personal')) < 32 and pin == LOCAL_TEXT[name].digest)
                if recover_queue_id is not None:
                    need(name not in self.pins('personal'))
                    expected_pin = pin
                    with self.db() as db:
                        db.execute('BEGIN')
                        recover_state = self._recover_record(db,name,expected_pin,recover_queue_id)
                    need(self.control.runtime.shared_hold() ==
                         ('model_install_pending' if recover_state=='unconfirmed' else None))
                    pin,identity,confirm_grant = recover_install(self,name)
                    need(pin.removeprefix('sha256:') == expected_pin)
                elif restore:
                    need(name not in self.pins('personal'))
                    with self.db() as db:
                        db.execute('BEGIN')
                        recorded,identity=self._restore_record(db,name,revision)
                    try:
                        pin,checked,confirm_grant = recheck_install(self,name,identity,True)
                    except Exception:
                        raise studio_tools.GrantNotIssued("未能核实原文件、引擎或执行许可。本次未授权也未重新下载。") from None
                    need((pin,checked)==(recorded,identity))
                else:
                    need(revision is None)
                    pin,identity,confirm_grant = fresh_install(self, name, True)
                need(profile(name, pin) is not None)
                # Complete engine I/O before starting the permission write.
                confirm_grant(identity)
            with self.lock, self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                raw = db.execute('SELECT models FROM settings WHERE id=1').fetchone()[0]
                pins = json.loads(raw)
                fields(pins, ('test', 'personal'))
                model_pins(pins['test'])
                personal = model_pins(pins['personal'])
                expected = None if approve else pin
                if personal.get(name) != expected:
                    raise ValueError('原许可与预览不符，请重新核对。未覆盖现有许可。')
                if restore:
                    need(self._restore_record(db,name,revision)==(pin,identity))
                    personal[name] = pin
                    model_pins(personal)
                    rotate_grant(db,name,revision)
                elif approve:
                    personal[name] = pin
                    model_pins(personal)
                    prior_state = 'unconfirmed'
                    if recover_queue_id is not None:
                        prior_state = self._recover_record(db,name,expected_pin,recover_queue_id)
                        need(prior_state == recover_state)
                    need(db.execute("UPDATE personal_model_install SET state='verified' WHERE name=? AND state=?",
                                    (name,prior_state)).rowcount == 1)
                    db.execute("CREATE TABLE IF NOT EXISTS personal_model_receipts(name TEXT PRIMARY KEY, pin TEXT NOT NULL)")
                    db.execute("INSERT INTO personal_model_receipts VALUES(?,?)", (name, pin))
                    db.execute("CREATE TABLE IF NOT EXISTS personal_model_grants("
                               "name TEXT PRIMARY KEY, identity TEXT NOT NULL, revision TEXT NOT NULL)")
                    db.execute("INSERT INTO personal_model_grants VALUES(?,?,?)", (name,identity,uuid4().hex))
                else:
                    record = installation_records(db).get(name)
                    need(revision == edit_revision(record), 'Model permissions changed')
                    if record:
                        rotate_grant(db,name,record[1])
                    del personal[name]
                db.execute('UPDATE settings SET models=? WHERE id=1', (json.dumps(pins),))
                db.execute('INSERT INTO audit(stamp,actor,action,status) VALUES(?,?,?,?)',
                           (int(time.time()), 'owner', 'personalModel:'+name,
                            'recovered' if recover_queue_id is not None else 'reapproved' if restore else 'approved' if approve else 'revoked'))
                if approve:
                    # Fail the whole transaction, including the receipt and
                    # audit entry, if the original verification is now stale.
                    confirm_grant(identity, committing=True)
        return self.personal_models()

    def scoped_ids(self, kind):
        with self.db() as db:
            return {r[0] for r in db.execute('SELECT id FROM scope WHERE kind=?',(kind,))}

    def approved(self, role, name, pin):
        need(isinstance(name,str) and isinstance(pin,str) and self.pins(role).get(name)==pin,
             'Model not approved for remote testing')

    def pins(self,role):
        pins=dict(self.config()[2][role])
        if role!='test':return pins
        with self.db() as db:
            if not db.execute('SELECT self_models FROM settings').fetchone()[0]:return pins
        return self._include_test_models(pins)

    def _include_test_models(self,pins,*,previous=None):
        # No arbitrary installed model name or client-supplied digest. Only
        # verified outputs of test-owned imports and test-owned image bindings.
        # Owner pins take precedence. Aliases can veto a derived permission,
        # never extend an explicit permission to a different spelling.
        reserved={ollama_adapter.catalog_key(name) for name in pins}
        tasks=self.scoped_ids('task')
        owned=self.scoped_ids('asset')
        if previous is not None:
            # Recheck only previously visible derived names, never widen a
            # device response to an import added while the engine was busy.
            tasks.intersection_update(studio_import.task_id(name) for name in previous)
        with self.app.transaction(False) as db:
            for ident in tasks:
                row=db.execute("SELECT spec FROM tasks WHERE id=? AND json_extract(spec,'$.kind')='import' AND state IN ('review','accepted') AND revoked=0",(ident,)).fetchone()
                if not row:continue
                spec=json.loads(row['spec'])
                if spec.get('asset') not in owned:continue
                # Result() verifies both hash and the persisted receipt.
                try:
                    _,body=self.app.result(ident,preview=True);r=json.loads(body);m=r['installed']
                    if (spec['name']=='studio-'+ident+':latest' and studio_import.checked_weight(r,spec['name'],spec['pin'])
                            and PIN.fullmatch(m['digest']) and ollama_adapter.catalog_key(m['name']) not in reserved):
                        pins[m['name']]=m['digest']
                except (ValueError,KeyError,TypeError):continue
        with self.app.assets.db() as db:
            for ident in owned:
                if previous is not None and 'cos-'+ident not in previous:continue
                row=db.execute('SELECT a.sha FROM assets a JOIN image_bindings b ON b.id=a.id AND b.sha=a.sha '
                               'WHERE a.id=? AND a.trash=0 AND b.ready=1',(ident,)).fetchone()
                if row:pins.setdefault('cos-'+ident,row[0])
        return pins

    @contextmanager
    def gpu_guard(self, *, reconcile=False):
        # Same instance as the existing local dashboard. Remote GPU work may
        # not start another model process while that worker is active.
        # A queued HTTP request can outlive its browser session or model grant.
        # Reject contention instead of running it after a long GPU call returns.
        lock = self.control.action_lock if self.control else None
        if lock is not None:
            if not lock.acquire(blocking=False):
                raise LaneBusy('Local job lane busy')
        try:
            if self.control:
                if self.control.worker.thread is not None or self.control.worker.closing:
                    raise LaneBusy('Local job lane busy')
                if not reconcile:
                    hold = self.control.runtime.shared_hold()
                    if hold == "model_install_pending":
                        raise LaneBusy("已有安装结果待核对，暂缓本次操作。")
                    if hold:
                        raise LaneBusy('Shared GPU state unresolved')
            yield
        finally:
            if lock is not None:lock.release()

    def model_info(self, role, kind, name, lora='', *, selection=None):
        pins = self.pins(role)
        need(kind in ('text','load','unload','image','comfy','embedding') and isinstance(name,str) and name in pins)
        need(isinstance(lora,str) and (not lora or kind=='comfy' and lora in pins))
        args={'kind':kind,'name':name}
        if lora:args['lora']=lora
        if kind in ('text','load','unload','embedding'):
            def check(pin):
                # Check on both sides of the engine read. A details request has
                # no task ID and must never enter the submission recovery path.
                with self.lock:
                    self.approved(role,name,pin)
                    if selection is not None:
                        if 'approval_version' in selection:
                            need(self._matches_approval_version(role,selection))
                        elif role=='personal':
                            self._require_unversioned_pin(name,pin)
            info = studio_server.inspect_model(self.app,name,check,
                                               expected_pin=selection['pin'] if selection else None)
        else:
            info = studio_server.dispatch(self.app,'describe',args)
        self.approved(role,name,info.get('digest'))
        if lora:self.approved(role,lora,(info.get('lora') or {}).get('digest'))
        return info

    def task_spec(self, role, ident):
        identifier(ident)
        if role=='test': self.scoped('task',ident)
        with self.app.transaction(False) as db:
            row = db.execute('SELECT project,spec FROM tasks WHERE id=?',(ident,)).fetchone()
        need(row)
        if role=='test': self.scoped('project',row['project'])
        return json.loads(row['spec'])

    def engine_readiness(self, models, pins):
        """Owner-only summary of the existing managed Ollama, never paths/PIDs.

        `None` means the API could not be verified; an empty list means a
        successful local catalog with no eligible model. Do not confuse either
        with the independent role allowlist.
        """
        if self.control is None:
            return dict(state='unavailable',can_start=False,available=None,approved=None)
        service = self.control.services.status(api_ready=models is not None)
        ready = models is not None
        if ready:
            state = 'ready' if service['owned'] else 'external_ready'
        elif service['owned']:
            state = 'starting'
        elif service.get('port_busy') is None:
            state = 'unavailable'
        elif service['port_busy']:
            state = 'port_busy'
        elif not service['installed']:
            state = 'missing'
        elif service['state']=='exited':
            state = 'exited'
        else:
            state = 'stopped'
        visible = [m for m in models or () if m['name'] in pins and pins[m['name']]==m.get('digest')]
        held = sum(m.get('studio_origin')=='unverified' for m in visible)
        result = dict(state=state,can_start=state in ('stopped','exited'),
                      available=len(models) if ready else None,
                      approved=len(visible)-held if ready else None)
        if held:
            result['unconfirmed'] = held
        return result

    def engine_start(self):
        """Start only the previously configured, loopback-only engine.

        No arguments, installer, model downloads, model grants, PID adoption,
        process kill or persistent startup changes. Use the existing companion
        ownership and action lock; never replay a startup automatically.
        """
        need(self.control is not None)
        def read():
            report = {}
            try: models = studio_tools.catalog(report=report)
            except Exception: models = None
            pins = self.pins('personal')
            models = self.checked_catalog(annotate(models,self.model_origin),pins)
            current = self.pins('personal')
            return dict(self.engine_readiness(models,{k:v for k,v in pins.items() if current.get(k)==v}), **report)
        with self.gpu_guard():
            current=read()
            if not current['can_start']:
                return current
            with self.app.transaction(False) as db:
                if db.execute("SELECT 1 FROM tasks WHERE lane='gpu' AND state IN ('running','unknown')").fetchone():
                    raise LaneBusy('Studio GPU lane busy')
            # The existing manual start pins the engine, so the companion's
            # idle timer cannot stop it during a Studio operation.
            self.control.runtime.manual_start()
            return read()

    def _require_unversioned_pin(self, name, pin):
        need(not studio_import.task_id(name) and
             not (profile(name,pin) and self.grant_revision(name)),
             'Refresh model permissions')

    def _matches_approval_version(self, role, args):
        """Called under the owner lock. Never use a view version as a grant."""
        name, pin, revision = args.get('name'), args.get('pin'), args['approval_version']
        need(role=='personal' and args['kind'] in ('text','load','unload','embedding'))
        need(isinstance(revision,str) and re.fullmatch('[0-9a-f]{64}',revision))
        if studio_import.task_id(name):
            with self.db() as db:
                current = import_version(import_versions(db),role,name,pin)
        else:
            need(profile(name,pin))
            stamp = self.grant_revision(name)
            current = approval_version(stamp) if stamp else None
        return current==revision and self.pins(role).get(name)==pin

    def _check_approval_version(self, role, args):
        if self._matches_approval_version(role,args):
            return
        # An interrupted earlier submission could already own this ID. Do not
        # classify an existing task, closed project or failed read as absent.
        with self.app.transaction(False) as db:
            need(db.execute('SELECT 1 FROM projects WHERE id=? AND closed=0 '
                            'AND NOT EXISTS (SELECT 1 FROM tasks WHERE id=?)',
                            (args['project'],args['request'])).fetchone())
        raise ApprovalRefused('Model approval no longer matches')

    def dispatch(self, role, action, args, *, browser=False):
        """Strict application capability boundary; never forwards arbitrary URLs."""
        need(role in ('test','personal') and isinstance(action,str) and type(args) is dict)
        app = self.app
        if action == 'performanceRead':
            need(role=='personal','Private performance history')
            fields(args,(),('start','end','window_seconds','buckets','task_limit','include_series'))
            from .performance import read
            return read(app,**args)
        if action == 'snapshot':
            fields(args)
            projects, tasks = self.scoped_ids('project'), self.scoped_ids('task')
            data = app.snapshot()
            if role=='test':
                data = dict(projects=[p for p in data['projects'] if p['id'] in projects],
                            tasks=[t for t in data['tasks'] if t['id'] in tasks and t['project'] in projects],
                            events=[e for e in data['events'] if e['task'] in tasks])
            self.snapshot_hints(data,role)
            return {**data,'build':studio_server.BUILD}
        if action == 'project':
            fields(args,('title',)); need(isinstance(args['title'],str))
            with self.lock:
                if role=='test': need(len(self.scoped_ids('project'))<64,'Test project quota')
                ident=app.project(args['title'])
                if role=='test': self.register('project',ident)
                return ident
        if action == 'submit':
            fields(args,('project','request','kind','data'),('name','minimum','source','license_note','pin','asset','lora','lora_pin','strength','negative','approval_version','chat_receipts','chat_thread'))
            identifier(args['project']); identifier(args['request'])
            if role=='test': self.scoped('project',args['project'])
            kind=args['kind']; need(kind in ('report','video','text','load','unload','image','comfy','import','embedding'))
            if 'chat_receipts' in args:
                refs=args['chat_receipts']
                need(kind=='text' and type(refs) is list and (0 if 'chat_thread' in args else 1)<=len(refs)<=4)
                if 'chat_thread' in args:identifier(args['chat_thread'])
                for ref in refs:
                    fields(ref,('task','hash','input_hash'))
                    identifier(ref['task'])
            if 'chat_thread' in args:need('chat_receipts' in args)
            versioned = 'approval_version' in args
            if versioned:
                need(role=='personal' and kind in ('text','load','unload','embedding'))
                need(not args.get('lora'))
            elif kind=='import':
                asset=identifier(args.get('asset'))
                self.assets.entitled(role,asset)
                self.app.assets.gguf(asset,args.get('pin'))
            elif kind not in ('report','video'):
                self.approved(role,args.get('name'),args.get('pin'))
                if args.get('lora'):self.approved(role,args['lora'],args.get('lora_pin'))
            else:
                need(not any(args.get(k) for k in ('name','pin','minimum','source','license_note')))
            with self.lock:
                if versioned:
                    self._check_approval_version(role,args)
                    args = dict(args)
                    del args['approval_version']
                if kind in ('text', 'load', 'unload', 'embedding'):
                    self.approved(role, args.get('name'), args.get('pin'))
                    if browser and role=='personal' and not versioned:
                        # An old page must not silently use a newer approval
                        # for an unchanged tag and weight digest. Original
                        # exact pins predate versioned installations.
                        self._require_unversioned_pin(args['name'],args['pin'])
                known=self.scoped_ids('task')
                # Ordinary first turns can predate role stamps. Do not let
                # a personal page attach a test turn, even in a shared project.
                need(all((ref['task'] in known)==(role=='test') for ref in args.get('chat_receipts',())))
                if role=='test':
                    with app.transaction(False) as db:
                        need(args['request'] in known or not db.execute('SELECT 1 FROM tasks WHERE id=?',
                                                                      (args['request'],)).fetchone())
                    need(args['request'] in known or len(known)<512,'Test task quota')
                ident=studio_server.dispatch(app,action,dict(args),request_role=role)
                if role=='test': self.register('task',ident)
                return ident
        if action=='conversationRead':
            fields(args,('project','anchor'));identifier(args['project']);identifier(args['anchor'])
            if role=='test':self.scoped('project',args['project'])
            self.task_spec(role,args['anchor'])
            allowed=self.scoped_ids('task') if role=='test' else None
            return app.conversation_read(args['project'],args['anchor'],request_role=role,allowed_ids=allowed)
        if action in ('run','result','decide','draft'):
            required=('ident','action') if action=='decide' else ('ident','project') if action=='draft' else ('ident',)
            optional=('note',) if action=='decide' else ('preview',) if action=='result' else ()
            fields(args,required,optional)
            spec=self.task_spec(role,args['ident'])
            if action in ('run','draft') and isinstance(spec.get('model'),dict):
                need('answer_reference' not in spec['model'], 'Local owner only')
                if 'chat_receipts' in spec['model']:
                    need(spec['model']['chat_receipts']['role']==role,'Original role required')
            if action=='run' and spec['kind']=='import':
                ident=identifier(spec.get('asset'))
                self.assets.entitled(role,ident)
                self.app.assets.gguf(ident,spec['pin'])
            elif action=='run' and spec['kind'] not in ('report','video'):
                need(spec['kind'] in ('text','load','unload','image','comfy','embedding')); self.approved(role,spec['name'],spec['pin'])
                lora=spec.get('model',{}).get('lora')
                if lora:self.approved(role,lora['name'],lora['digest'])
            if action=='decide':
                need(args['action'] in ('accept','revoke'), 'Unknown effects require local owner reconciliation')
            if action=='draft' and role=='test': self.scoped('project',args['project'])
            if action=='run' and spec['lane']=='gpu':
                if 'import_receipt' in spec.get('model',{}):
                    need(spec['model'].get('import_grant',{}).get('role')==role, 'Original role required')
                with self.gpu_guard():
                    if spec['kind'] in ('text', 'load', 'unload', 'embedding'):
                        self.approved(role, spec['name'], spec['pin'])
                        if managed(spec['name'],spec['pin']):
                            need(spec.get('local_model_owner') is not True, 'Local owner only')
                            current = self.grant_revision(spec['name'])
                            stamp = spec.get('model_grant')
                            if current is None and stamp in (None,'existing:personal','existing:test'):
                                self.check_existing_grant(spec)
                            elif stamp == 'test':
                                need(current, 'Missing model record')
                                self.approved('test',spec['name'],spec['pin'])
                            else:
                                need(stamp==current, 'Model permissions changed')
                    return studio_server.dispatch(app,action,dict(args))
            return studio_server.dispatch(app,action,dict(args))
        if action=='close':
            fields(args,('project',)); identifier(args['project'])
            if role=='personal':return app.close_project(args['project'])
            self.scoped('project',args['project'])
            known=self.scoped_ids('task')
            def guard(db):
                ids={r[0] for r in db.execute('SELECT id FROM tasks WHERE project=?',(args['project'],))}
                need(ids <= known,'Project includes local-owner tasks')
            return app.close_project(args['project'],guard=guard)
        if action=='diagnostics':
            fields(args,(),('legacy',)); pins=self.pins(role)
            info=studio_server.dispatch(app,'diagnostics',dict(args))
            info=dict(info, models=app.review_imports(info.get('models'), pins))
            checked = self._catalog_checks(info.get('models'),pins)
            with self.db() as db:
                db.execute('BEGIN')
                shared, raw, derived = db.execute('SELECT shared_release,models,self_models FROM settings WHERE id=1').fetchone()
                explicit = model_pins(json.loads(raw)[role])
                records = installation_records(db)
                history = installation_states(db,records)
                if role=='personal':
                    versions = import_versions(db)
            # Keep the intersection for this role only. A test import can
            # lose its receipt or owner scope even if the settings are unchanged.
            current = explicit
            if role=='test' and derived and pins:
                current = self._include_test_models(dict(explicit),previous=pins)
            pins = {k:v for k,v in pins.items() if current.get(k)==v}
            info = dict(info, models=reviewed_catalog(info.get('models'),records,history,checked,grants=(explicit,)))
            def visible(name,item):
                return name in pins and pins[name]==item.get('digest')
            def filtered(items):return None if items is None else [m for m in items if visible(m['name'],m)]
            result = dict(gpu=info['gpu'],models=filtered(info.get('models')),
                        loaded=None if info.get('loaded') is None else {n:m for n,m in info['loaded'].items() if visible(n,m)},
                        comfy=filtered(info.get('comfy')),images=filtered(info.get('images')),loras=filtered(info.get('loras')),
                        ffmpeg=info.get('ffmpeg',False),comfy_note='No approved image model is available',
                        shared_release=role=='personal' or bool(shared))
            if role=='personal':
                result['engine']=self.engine_readiness(info.get('models'),pins)
                if info.get('catalog_incomplete') is True:
                    result['engine']['catalog_incomplete'] = True
                if result['models']:
                    result['models'] = [dict(m) for m in result['models']]
                    for m in result['models']:
                        name = m['name']
                        if m.get('import_checked'):
                            m['approval_version'] = import_version(versions,role,name,m['digest'])
                            continue
                        if history.get(name) != 'verified' or not profile(name,m.get('digest')):
                            continue
                        # A held file is never eligible for inference. Keep
                        # the existing grant comparison for release only.
                        if m.get('studio_origin')=='verified':
                            m['approval_version'] = approval_version(records[name][1])
                        elif m.get('file_hold'):
                            m['release_version'] = approval_version(records[name][1])
                # Only attach known provenance to the exact already-approved
                # digest with a persisted successful installation receipt.
                receipt=self.setup.status().get('receipt')
                if receipt and result['models']:
                    from .official_model_setup import MODEL_SOURCE,MODEL_LICENSE,MODEL_NAME
                    result['models']=[dict(m,official_source=MODEL_SOURCE,official_license=MODEL_LICENSE)
                        if m['name']==MODEL_NAME and m.get('digest')==receipt.get('digest') else m
                        for m in result['models']]
                self.install_hint(result, role)
            return result
        if action=='engineSetupStatus':
            fields(args);need(role=='personal')
            result = dict(self.setup.status())
            self.install_hint(result, role)
            return result
        if action=='engineStart':
            fields(args);need(role=='personal')
            return self.engine_start()
        if action=='describe':
            fields(args,('kind','name'),('lora','pin','approval_version'))
            selection=None
            if 'pin' in args or 'approval_version' in args:
                need(args['kind'] in ('text','load','unload','embedding') and 'lora' not in args and
                     studio_server.valid_detail_pin(args.get('pin')))
                selection=args
            return self.model_info(role,args['kind'],args['name'],args.get('lora',''),selection=selection)
        if action=='freeComfy':
            fields(args)
            with self.db() as db:shared=db.execute('SELECT shared_release FROM settings').fetchone()[0]
            need(role=='personal' or shared,'Shared engine-wide release requires local explicit grant')
            with self.gpu_guard():return studio_server.dispatch(app,action,{})
        if action in ('vaultTransfers','vaultStart','vaultStatus','vaultFinish','vaultCancel'):
            return self.transfers.dispatch(role,action,args)
        if action in ('vaultList','vaultUpload','vaultVerify','vaultDownload','vaultSearchContent'):
            return self.vault(role,action,args)
        if action in ('assetPage','assetStart','assetStatus','assetCancel','assetUploads',
                      'assetUploadStart','assetUploadChunk','assetUploadStatus','assetUploadFinish','assetUploadCancel'):
            return self.assets.dispatch(role,action,args)
        if action=='updateStatus':
            from .ship_update import update_hold
            fields(args)
            status = dict(self.releases.status(include_records=True) if role == 'personal'
                          else self.releases.status(), restart_hold=update_hold(self.instance))
            if role == 'personal':
                responding = getattr(self, 'responding_release', None)
                status['responding_slot'] = ('unconfirmed' if responding is None else
                                             'selected' if responding == status['active'] else 'different')
                mode = getattr(self, 'feed_at_launch', 'unconfirmed')
                status['feed_at_launch'] = (mode if status['responding_slot'] == 'selected' and
                                            mode in ('requested', 'not_requested', 'pinned') else 'unconfirmed')
                last = status.get('last_supervised_start') or {}
                matched = (getattr(self, 'entry_checks_at_launch', None) == 'matching_v1' and
                           status['feed_at_launch'] != 'unconfirmed' and status.get('trial') is None and
                           last.get('commit') == responding and last.get('state') == 'ready')
                status['entry_checks_at_launch'] = 'matching_v1' if matched else 'unconfirmed'
            return status
        if action=='updateStage':
            fields(args,('manifest','signature','archive'))
            return self.releases.stage(args['manifest'],base64.b64decode(args['signature'],validate=True),
                                       base64.b64decode(args['archive'],validate=True))
        raise Denied('Not a remote test capability')

    def vault(self, role, action, args):
        # Test data occupies an independent Vault scope within this same instance.
        from .remote_vault import display_name, filename, scope_for, visible
        scope=scope_for(role)
        reservation=self.transfers.lock if action=='vaultUpload' else nullcontext()
        with reservation, opened(self.instance) as vault:
            if action=='vaultList':
                fields(args,(),('query','offset')); q=args.get('query','')
                offset=args.get('offset',0);need(type(offset) is int and 0<=offset<=2**31-1)
                need(isinstance(q,str) and len(q)<=200)
                # A local single-file batch stores '.' and may have an owner-defined ID.
                # Match only the displayed basename, never the archived source path.
                vault.c.create_function('vault_name',2,lambda b,n:display_name(vault,b,n))
                rows=vault.c.execute('''SELECT o.batch,o.path,o.sha,o.size,o.id FROM occurrences o
                    JOIN requests r ON o.batch=r.id WHERE o.scope=? AND r.scope=? AND r.state='published'
                    AND o.kind='file' AND instr(CASE WHEN o.path='.' THEN vault_name(o.batch,o.path) ELSE o.path END,?)>0 AND r.id NOT IN (SELECT id FROM withdrawn)
                    ORDER BY o.rowid DESC LIMIT 200 OFFSET ?''',(scope,scope,q,offset))
                return [dict(batch=b,name=display_name(vault,b,n),sha=s,size=z,occurrence=i) for b,n,s,z,i in rows]
            if action=='vaultSearchContent':
                from .file_retrieval import FileRetrieval
                fields(args,('selection','query'))
                selected=args['selection'];need(type(selected) is list and 1<=len(selected)<=8)
                kinds=[]
                for pair in selected:
                    need(type(pair) is list and len(pair)==2)
                    batch=key(pair[0]);need(isinstance(pair[1],str) and len(pair[1])<=100)
                    row=vault.c.execute('SELECT path,scope FROM occurrences WHERE batch=? AND id=?',(batch,pair[1])).fetchone()
                    need(row and row[1]==scope)
                    # Only the owner-qualified AppContainer path may parse complex inputs.
                    kind=Path(display_name(vault,batch,row[0])).suffix.lower()
                    need(kind in ('.txt','.md','.csv','.pdf','.docx','.xlsx'))
                    kinds.append(kind)
                if all(k=='.txt' for k in kinds):
                    from .file_stream import search
                    data=search(vault.root,scope,selected,args['query'])
                    if role=='test':data.pop('history_head',None)
                    return data
                complex_input=any(k in ('.pdf','.docx','.xlsx') for k in kinds)
                if complex_input:
                    from .windows_documents import configured, setting
                    need(setting(self.instance).exists(),'Qualified Windows document isolation required')
                with configured(self.instance) if complex_input else nullcontext() as extractor:
                    retrieval=FileRetrieval(vault.root,scope,selected,extractor=extractor)
                    try:
                        data=retrieval.search(args['query'])
                        if role=='test':data.pop('history_head',None)
                        return data
                    finally:retrieval.close()
            if action=='vaultUpload':
                fields(args,('name','data')); name=args['name']
                filename(name)
                data=base64.b64decode(args['data'],validate=True); need(0<len(data)<=FILE_LIMIT,'File limit')
                self.transfers.capacity(vault,role,len(data),reserve=False)
                batch=uuid4().hex
                with TemporaryDirectory(dir=self.path.parent,prefix='remote-upload-') as tmp:
                    p=Path(tmp)/name; p.write_bytes(data)
                    vault.ingest(batch,scope,Path(tmp)); receipt=vault.verify(batch)
                return dict(batch=batch,sha=sha256(data).hexdigest(),receipt=receipt)
            fields(args,('batch',),('name',) if action=='vaultDownload' else ())
            batch=key(args['batch']);visible(vault,scope,batch)
            if action=='vaultVerify': return dict(receipt=vault.verify(batch))
            manifest,_=vault.manifest(batch)
            entries=[e for e in manifest['entries'] if e['kind']=='file' and args.get('name') in (e['path'],display_name(vault,batch,e['path']))]
            need(len(entries)==1); e=entries[0]; need(0<e['size']<=FILE_LIMIT)
            p=plain(vault.root/'objects'/scope/e['sha']); need(p.stat().st_size==e['size'])
            data=p.read_bytes(); need(sha256(data).hexdigest()==e['sha'])
            return dict(name=display_name(vault,batch,e['path']),data=base64.b64encode(data).decode(),sha=e['sha'])


class BoundedServer(ThreadingHTTPServer):
    daemon_threads = False
    slots = BoundedSemaphore(16)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request); return
        try: super().process_request(request,address)
        except BaseException:
            self.slots.release(); raise

    def process_request_thread(self, request, address):
        try: super().process_request_thread(request,address)
        finally: self.slots.release()


def make_server(access, port):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup(); self.connection.settimeout(30)

        def log_message(self,*args): pass

        def reply(self,status,body=b'',mime='text/plain; charset=utf-8',headers=()):
            self.close_connection=True
            self.send_response(status)
            self.send_header('Content-Type',mime); self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','same-origin')
            self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src blob:; media-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            for k,v in headers: self.send_header(k,v)
            self.end_headers(); self.wfile.write(body)

        def host(self):
            hosts=self.headers.get_all('Host',[])
            if len(hosts)==1 and access.active(hosts[0]):
                return hosts[0]
            access.contact('host')

        def identity(self):
            tokens=self.headers.get_all('Cf-Access-Jwt-Assertion',[])
            if len(tokens)!=1:
                access.contact('missing')
                return None
            try:return access.verified_identity(tokens[0])
            except IdentityDenied as exc:access.contact(exc.stage)
            except Denied:access.contact('identity')

        def token(self):
            try:
                cookies=SimpleCookie(); raw=self.headers.get_all('Cookie',[])
                if len(raw)!=1:return ''
                cookies.load(raw[0]); return cookies[COOKIE].value if COOKIE in cookies else ''
            except Exception: return ''

        def json(self,status,data):
            self.reply(status,json.dumps(data,ensure_ascii=False).encode(),'application/json; charset=utf-8')

        def send_vault(self,session,identity,match):
            from .remote_vault import download, stamp
            token=self.token()
            batch,index=match.groups()
            alive=lambda: access.session(token,identity)==session
            with access.lock:
                if not alive():return self.reply(403)
                access.inflight[session[3]]+=1
            sent=False
            try:
                with download(access.instance,session[3],batch,batch+':'+index,alive) as info:
                    source,name,entry,before=info
                    size=entry['size'];first=0;end=size
                    ranges=self.headers.get_all('Range',[])
                    etag='"'+entry['sha']+'"'
                    if ranges and self.headers.get('If-Range',etag)==etag:
                        m=re.fullmatch(r'bytes=([0-9]{1,19})-([0-9]{0,19})',ranges[0])
                        if m and len(ranges)==1:
                            first=int(m[1])
                            if m[2]:end=min(size,int(m[2])+1)
                        if not m or len(ranges)!=1 or first>=end:
                            return self.reply(416,headers=(('Content-Range',f'bytes */{size}'),))
                        source.seek(first)
                    else:ranges=[]
                    self.close_connection=True
                    self.send_response(206 if ranges else 200)
                    if ranges:self.send_header('Content-Range',f'bytes {first}-{end-1}/{size}')
                    self.send_header('Accept-Ranges','bytes')
                    self.send_header('Content-Type','application/octet-stream')
                    self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(name,safe=''))
                    self.send_header('Content-Length',str(end-first))
                    self.send_header('ETag',etag)
                    self.send_header('Cache-Control','private, no-store, no-transform')
                    self.send_header('X-Content-Type-Options','nosniff')
                    self.send_header('Content-Security-Policy',"default-src 'none'; sandbox")
                    sent=True;self.end_headers()
                    left=end-first
                    while left:
                        data=source.read(min(1<<20,left))
                        need(data and stamp(os.fstat(source.fileno()))==before and alive())
                        if ranges and first==0 and end==size and size<=128 and session[3]=='test':
                            # Serialize completion of the tiny fixture with the following
                            # confirmation request. Do not hold the lock on bulk transfers.
                            with access.lock:
                                need(alive())
                                self.wfile.write(data)
                                if left==len(data):session[5].downloaded(batch)
                        else:
                            self.wfile.write(data)
                        left-=len(data)
                access.log(session[0],'vaultStream','ok')
            except (OSError,ValueError,RuntimeError,sqlite3.Error):
                access.log(session[0],'vaultStream','failed')
                if not sent:self.reply(403)
            finally:
                with access.lock:access.inflight[session[3]]-=1

        def do_GET(self):
            if not self.host(): return self.reply(403)
            identity=self.identity()
            if not identity:return self.reply(403)
            session=access.session(self.token(),identity)
            if self.path=='/handoff':
                access.contact('entry')
                if session:
                    if session[3]!='test':
                        return self.reply(403,'请在独立浏览器使用测试身份接手。'.encode())
                    return self.reply(303,headers=(('Location','/remote-control'),))
                return self.reply(200,HANDOFF_LOGIN.encode(),'text/html; charset=utf-8')
            if self.path=='/remote.css':return self.reply(200,Path(__file__).with_name('remote.css').read_bytes(),'text/css; charset=utf-8')
            if self.path=='/' and not session:
                return self.reply(200,LOGIN.encode(),'text/html; charset=utf-8')
            if not session:
                if self.path in ('/remote-control','/remote-chat','/remote-lab','/remote-vault','/performance'):
                    return self.reply(401,REAUTH.encode(),'text/html; charset=utf-8')
                return self.reply(401)
            content=re.fullmatch(r'/vault-content/([A-Za-z0-9_-]{1,80})/([0-9]{1,16})',self.path)
            if content:
                if self.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):return self.reply(403)
                return self.send_vault(session,identity,content)
            if self.path in ('/performance','/performance.js') and session[3]!='personal':
                return self.reply(403)
            assets={'/performance':('performance.html','text/html'),
                    '/performance.js':('performance.js','application/javascript'),
                    '/remote-recovery.js':('remote_recovery.js','application/javascript'),
                    '/':('studio.html','text/html'),'/studio.js':('studio.js','application/javascript'),
                    '/studio.css':('studio.css','text/css'),'/remote-vault':('remote_vault.html','text/html'),
                    '/remote-vault.js':('remote_vault.js','application/javascript'),
                    '/remote-chat':('remote_tools.html','text/html'),'/remote-lab':('remote_tools.html','text/html'),
                    '/remote-control':('remote_tools.html','text/html'),'/remote-tools.js':('remote_tools.js','application/javascript')}
            if self.path not in assets:return self.reply(404)
            file,mime=assets[self.path]; body=Path(__file__).with_name(file).read_bytes()
            if mime=='text/html':
                body=_page_html(file,body,session[1],session[3])
            self.reply(200,body,mime+'; charset=utf-8')

        def do_POST(self):
            host=self.host()
            if not host or self.headers.get_all('Origin',[])!=['https://'+host] or self.headers.get('Sec-Fetch-Site')=='cross-site':
                return self.reply(403)
            identity=self.identity()
            if not identity:return self.reply(403)
            try:
                need(not self.headers.get_all('Transfer-Encoding',[]))
                length,=self.headers.get_all('Content-Length',[])
                need(length.isdecimal() and 0<int(length)<=BODY_LIMIT)
                if self.path in ('/login','/handoff'):
                    need(int(length)<=4096 and self.headers.get_content_type()=='application/x-www-form-urlencoded')
                    form=parse_qs(self.rfile.read(int(length)).decode(),strict_parsing=True,max_num_fields=2)
                    need(set(form)=={'name','password'} and all(len(v)==1 for v in form.values()))
                    handoff=self.path=='/handoff'
                    try:
                        token=access.login(form['name'][0],form['password'][0],identity,test_only=handoff)
                    except Denied:
                        if handoff:access.contact('account')
                        raise
                    if handoff:access.contact('login')
                    return self.reply(303,headers=(('Location','/remote-control' if handoff else '/'),
                                   ('Set-Cookie',f'{COOKIE}={token}; Secure; HttpOnly; SameSite=Strict; Path=/')))
                chunk=re.fullmatch(r'/vault-chunk/([0-9a-f]{32})/([0-9]{1,12})',self.path)
                if not chunk and self.path!='/api':return self.reply(404)
                if chunk:
                    from .remote_vault import CHUNK
                    need(int(length)<=CHUNK)
                token=self.token(); session=access.session(token,identity)
                need(session and self.headers.get_all('X-Session',[])==[session[1]] and
                     self.headers.get_all('Content-Type',[])==['application/octet-stream' if chunk else 'application/json'])
                body=self.rfile.read(int(length)); need(len(body)==int(length))
                if chunk: action='vaultChunk'
                else:
                    req=json.loads(body); fields(req,('action','args')); action=req['action']
                if action=='remoteLogout':
                    fields(req['args']); access.logout(token); return self.json(200,{'logged_out':True})
                with access.lock:
                    need(access.session(token,identity)==session,'Session changed before dispatch')
                    access.inflight[session[3]]+=1
                try:
                    try:
                        if chunk:result=access.transfers.chunk(session[3],chunk[1],int(chunk[2]),body)
                        elif action in ('handoffStart','handoffConfirm','handoffStatus'):
                            with access.lock:
                                need(session[3]=='test' and access.session(token,identity)==session)
                                if action=='handoffConfirm':
                                    result=session[5].confirm(req['args'])
                                else:
                                    fields(req['args'])
                                    result=session[5].start() if action=='handoffStart' else dict(
                                        receipt=session[5].task[:8] if session[5].confirmed else '',
                                        checked_at=session[5].confirmed,expires=min(session[2],access.config()[1]))
                        elif action=='engineSetupStart':
                            fields(req['args']);need(session[3]=='personal')
                            def authorized():
                                need(access.session(token,identity)==session,'Setup authorization ended')
                            result=access.setup.start(authorized)
                        else:result=access.dispatch(session[3],action,req['args'],browser=True)
                        with access.lock:
                            need(access.session(token,identity)==session)
                            if session[3]=='test' and not chunk:
                                session[5].observe(action,req['args'],result)
                    except studio_tools.ModelNotRegistered:
                        access.log(session[0],'submit','failed')
                        with access.lock:
                            need(action=='submit' and req['args'].get('kind') in ('text','load','embedding','unload')
                                 and access.session(token,identity)==session)
                        return self.json(412,dict(reason='model_version_changed',registered=False,
                                                  request=req['args']['request'],project=req['args']['project']))
                    except (studio_tools.PendingLoad,studio_tools.PendingUnload) as pending:
                        access.log(session[0],'submit','failed')
                        operation='unload' if isinstance(pending,studio_tools.PendingUnload) else 'load'
                        with access.lock:
                            need(action=='submit' and req['args'].get('kind')==operation
                                 and access.session(token,identity)==session)
                        return self.json(412,dict(reason=operation+'_pending',registered=False,
                                                  request=req['args']['request'],project=req['args']['project']))
                    except studio_tools.ChatSourceWithdrawn:
                        access.log(session[0],'submit','failed')
                        with access.lock:
                            need(action=='submit' and req['args'].get('kind')=='text'
                                 and req['args'].get('chat_receipts') and access.session(token,identity)==session)
                        return self.json(412,dict(reason='chat_source_withdrawn',registered=False,
                                                  request=req['args']['request'],project=req['args']['project']))
                    except ApprovalRefused:
                        access.log(session[0],'submit','failed')
                        with access.lock:
                            need(action=='submit' and session[3]=='personal' and access.session(token,identity)==session)
                        return self.json(412,dict(reason='model_approval_changed',registered=False,
                                                  request=req['args']['request'],project=req['args']['project']))
                    except Exception:
                        access.log(session[0],action if isinstance(action,str) and re.fullmatch(r'[A-Za-z]{1,32}',action) else 'invalid','failed')
                        raise
                finally:
                    with access.lock:access.inflight[session[3]]-=1
                access.log(session[0], action, 'ok')
                self.json(200,result)
            except studio_tools.AssetUnavailable:
                self.json(409,{'error':'托管副本暂不可用。请先在模型管理中核对并重新校验。'})
            except studio_tools.ImportUnavailable:
                self.json(409,dict(error=studio_tools.ImportUnavailable.message,
                                   reason='import_target',ident=req['args']['ident']))
            except (LaneBusy, studio_tools.ResourceUnavailable):
                self.json(409,{'error':'模型资源暂不可用，请核对原任务状态、模型许可和显存。'})
            except Denied:
                self.json(403,{'error':'Remote request denied; check account, authorization and test scope.'})
            except (OSError,ValueError,RuntimeError,TypeError,KeyError,sqlite3.Error):
                self.json(400,{'error':'Operation not confirmed; check task or receipt before retrying.'})
            except Exception:
                self.json(500,{'error':'Operation not confirmed.'})
    return BoundedServer(('127.0.0.1',port),Handler)


REAUTH = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
          '<link rel="stylesheet" href="/remote.css"><body class="remote-login"><main><h1>需要重新登录</h1>'
          '<p>登录后请先核对原任务和回执，避免重复执行。</p><a href="/handoff">测试接手</a> · <a href="/">工作台登录</a></main></body></html>')

LOGIN_PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Cognitive OS · 远程登录</title><link rel="stylesheet" href="/remote.css"></head><body class="remote-login"><main><h1>Cognitive OS</h1><p>{note}</p><form action="{endpoint}" method="post"><label>账号 <input name="name" autocomplete="username" required maxlength="40"></label><p><label>密码 <input name="password" type="password" autocomplete="current-password" required maxlength="256"></label></p><button>登录</button></form></main></body></html>'''

LOGIN = LOGIN_PAGE.format(note='通过已授权身份进入自己的私人工作台或测试工作台。',endpoint='/login')
HANDOFF_LOGIN = LOGIN_PAGE.format(
    note='远程接手仅限测试账号。请本人在独立浏览器使用专用测试身份登录，再交还浏览器。不要保存密码或在此登录私人邮箱和私人工作台。',
    endpoint='/handoff')
