"""Opt-in, owner-permitted cross-database effect lab with signed reconciliation.

Only a synthetic report receiver over the existing IPv4 loopback broker.
Trusted owner process supplies its secret; model broker has no grant signing,
approval, dispatch, arbitrary URL, shell or external service capability.
"""
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import time

from . import file_cli, file_workflow as wf, task_agent as task, owner_control
from .butler import contract, transport
from .file_retrieval import require
from .vault_candidate import plain, put, raw, syncdir

VERSION = "synthetic-effect:1"
PUBLISH = "synthetic_report_publish"
REVOKE = "synthetic_report_revoke"
MAX_REQUESTS = 32
MAX_DB = 1 << 20
MAX_TTL = 300
MAX_ATTEMPTS = 2
JOURNAL = "remote-effects.sqlite3"
LEASE = "remote-effects-lease.sqlite3"
H = {"type": "string", "pattern": "^[0-9a-f]{64}$", "maxLength": 64}
BODY = contract.obj(service=contract.ID, report=H, manifest=H, task=contract.ID,
                    anchor=H, lab=H, policy=H, operation=contract.choice(PUBLISH, REVOKE))
GRANT = contract.obj(body=BODY, key=H, expires={"type": "integer", "minimum": 1, "maximum": 4102444800},
                     signature=H)
REMOTE_SCHEMAS = {"effect_apply": GRANT, "effect_lookup": contract.obj(body=BODY, key=H)}
MODEL_SCHEMAS = {"report_propose": contract.obj(handle={"type":"integer","minimum":1,"maximum":16}),
                 "report_effect_status": contract.obj(key=H)}


def secret_valid(secret):
    require(type(secret) is bytes and len(secret) == 32, "fresh 256-bit lab owner secret required")


def sign(secret, domain, value):
    secret_valid(secret)
    return hmac.new(secret, raw([VERSION, domain, value]), hashlib.sha256).hexdigest()


def effect_key(body):
    require(contract.valid(BODY, body), "invalid effect body")
    # One stable key per approved operation, not per transmission attempt.
    return wf.digest([VERSION, body])


def receipt(secret, body, outcome):
    base = {"service":body["service"], "key":effect_key(body), "body_sha":wf.digest(body), "outcome":outcome}
    return base | {"signature":sign(secret, "receipt", base)}


def verify_receipt(secret, body, answer):
    require(type(answer) is dict and set(answer)=={"service","key","body_sha","outcome","signature"}
            and answer["outcome"] in ("applied","revoked","absent","conflict","not_permitted"),
            "missing authoritative receipt")
    expected = receipt(secret, body, answer["outcome"])
    require(type(answer["signature"]) is str and hmac.compare_digest(answer["signature"],expected["signature"])
            and all(answer[k]==expected[k] for k in expected if k!="signature"), "remote receipt mismatch")
    return answer["outcome"]


def connect(path, *, cap=MAX_DB):
    # Same trusted-lab path and redirected-sidecar checks as task agent.
    path=task.checked_db(path,cap)
    db=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=0)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute(f"PRAGMA max_page_count={cap//db.execute('PRAGMA page_size').fetchone()[0]}")
    return db


class Receiver:
    """Separate persistent service; grants verified independently of broker token.

    Only explicit synthetic report hashes are accepted. No arbitrary adapter,
    user data or remote endpoint. Transport auth and owner grant are distinct.
    """
    DB="receiver.sqlite3"
    MARKER="synthetic-effect-receiver.json"

    @staticmethod
    def create(root, secret):
        secret_valid(secret)
        root=Path(root).absolute()
        require(root.name.startswith("butler-remote-lab-") and not any(
            (p/"instance.toml").exists() or (p/file_cli.MARKER).exists() for p in root.parents),
            "new separate synthetic receiver required")
        plain(root.parent)
        root.mkdir(mode=0o700)
        identity=secrets.token_hex(16)
        put(root/Receiver.MARKER,raw({"service":identity,"path":str(root.resolve()),"key_fingerprint":hashlib.sha256(secret).hexdigest()}))
        put(root/Receiver.DB,b"")
        with closing(connect(root/Receiver.DB)) as db, db:
            db.executescript("""
            CREATE TABLE reports(id TEXT PRIMARY KEY, manifest TEXT NOT NULL, state TEXT NOT NULL);
            CREATE TABLE receipts(key TEXT PRIMARY KEY, body_sha TEXT NOT NULL, outcome TEXT NOT NULL);
            """)
        syncdir(root)
        return Receiver(root,secret)

    def __init__(self, root, secret):
        secret_valid(secret)
        self.root=plain(Path(root).absolute())
        require(self.root.name.startswith("butler-remote-lab-"),"receiver lab only")
        marker=wf.local_file(self.root/self.MARKER,limit=4096)
        data=json.loads(marker.read_bytes())
        require(set(data)=={"service","path","key_fingerprint"} and data["path"]==str(self.root.resolve())
                and wf.IDENT.fullmatch(data["service"]) and data["key_fingerprint"]==hashlib.sha256(secret).hexdigest(),
                "wrong receiver identity")
        self.service=data["service"]
        self.secret=secret

    def call(self, tool, args):
        # existing Butler transport invokes this typed interface.
        if type(tool) is not str or tool not in REMOTE_SCHEMAS or not contract.valid(REMOTE_SCHEMAS[tool],args):
            return {"outcome":"denied"}
        body=args["body"]
        if body["service"]!=self.service or args["key"]!=effect_key(body):
            return {"outcome":"denied"}
        if tool=="effect_apply":
            unsigned={k:v for k,v in args.items() if k!="signature"}
            if not hmac.compare_digest(args["signature"],sign(self.secret,"grant",unsigned)):
                return {"outcome":"denied"}
        with closing(connect(self.root/self.DB)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            old=db.execute("SELECT body_sha,outcome FROM receipts WHERE key=?",(args["key"],)).fetchone()
            if old:
                return receipt(self.secret,body,old["outcome"] if old["body_sha"]==wf.digest(body) else "conflict")
            if tool=="effect_lookup":
                return receipt(self.secret,body,"absent")
            # Expiry enforced at service transaction; already stored receipts remain queryable.
            now=int(time.time())
            if not now < args["expires"] <= now+MAX_TTL:
                return receipt(self.secret,body,"not_permitted")
            require(db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]<MAX_REQUESTS,
                    "receiver capacity")
            report=db.execute("SELECT manifest,state FROM reports WHERE id=?",(body["report"],)).fetchone()
            if body["operation"]==PUBLISH:
                if report:
                    # A different key must never recreate a previously published/revoked report.
                    outcome="conflict"
                else:
                    db.execute("INSERT INTO reports VALUES(?,?,'published')",(body["report"],body["manifest"]))
                    outcome="applied"
            else:
                if not report or report["manifest"]!=body["manifest"] or report["state"]!="published":
                    outcome="conflict"
                else:
                    db.execute("UPDATE reports SET state='revoked' WHERE id=? AND state='published'",(body["report"],))
                    outcome="revoked"
            # The receiver transaction atomically persists the side effect and its result.
            db.execute("INSERT INTO receipts VALUES(?,?,?)",(args["key"],wf.digest(body),outcome))
            return receipt(self.secret,body,outcome)

    def audit(self):
        with closing(connect(self.root/self.DB)) as db:
            return {"reports":db.execute("SELECT COUNT(*) FROM reports").fetchone()[0],
                    "published":db.execute("SELECT COUNT(*) FROM reports WHERE state='published'").fetchone()[0],
                    "revoked":db.execute("SELECT COUNT(*) FROM reports WHERE state='revoked'").fetchone()[0],
                    "receipts":db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]}


def initialize(root, secret, service):
    secret_valid(secret)
    require(type(service) is str and wf.IDENT.fullmatch(service), "receiver identity required")
    root=file_cli.checked(root)
    require(shutil.disk_usage(root).free>=128<<20,"effect disk reserve")
    put(root/LEASE,b"")
    put(root/JOURNAL,b"")
    with closing(connect(root/JOURNAL)) as db,db:
        db.executescript("""
        CREATE TABLE identity(lab TEXT PRIMARY KEY, service TEXT NOT NULL, fingerprint TEXT NOT NULL);
        CREATE TABLE requests(key TEXT PRIMARY KEY, report TEXT NOT NULL, operation TEXT NOT NULL,
            body TEXT NOT NULL, phase TEXT NOT NULL, binding TEXT NOT NULL,
            expires INTEGER, attempts INTEGER DEFAULT 0, receipt TEXT,
            UNIQUE(report,operation));
        """)
        db.execute("INSERT INTO identity VALUES(?,?,?)",(wf.lab_binding(root),service,hashlib.sha256(secret).hexdigest()))
    syncdir(root)


@contextmanager
def leased(root):
    root=file_cli.checked(root)
    with closing(connect(root/LEASE)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        yield root


@contextmanager
def journal(root, *, secret=None, service=None):
    require(shutil.disk_usage(root).free>=128<<20,"effect disk reserve")
    with closing(connect(root/JOURNAL)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        identities=db.execute("SELECT * FROM identity").fetchall()
        require(len(identities)==1 and identities[0]["lab"]==wf.lab_binding(root),"foreign effect store")
        if secret is not None:
            secret_valid(secret)
            require(hmac.compare_digest(identities[0]["fingerprint"],hashlib.sha256(secret).hexdigest()),"invalid owner key")
        if service is not None:
            require(identities[0]["service"]==service,"foreign receiver")
        yield db


def current_policy(root, operation, revision=None):
    # Reuse existing owner_control parser and revision; never self-create or edit owner policy.
    wf.local_file(root/"owner.toml",limit=4096)
    policy=owner_control.read_policy(root)
    require(policy and operation in policy["executors"] and
            (revision is None or revision==policy["revision"]),"owner policy disallows effect or changed")
    return policy["revision"]


def row_for(db, key):
    require(type(key) is str and wf.HEX.fullmatch(key),"invalid effect key")
    row=db.execute("SELECT * FROM requests WHERE key=?",(key,)).fetchone()
    require(row is not None,"unknown effect key")
    body=json.loads(row["body"])
    identity=db.execute("SELECT lab,service FROM identity").fetchone()
    require(effect_key(body)==key and body["lab"]==identity["lab"] and body["service"]==identity["service"] and row["body"]==raw(body).decode() and row["report"]==body["report"]
            and row["operation"]==body["operation"] and row["binding"]==wf.digest([VERSION,"owner-review",body])
            and row["phase"] in ("pending","approved","inflight","unknown","absent","applied","revoked","conflict","cancelled")
            and type(row["attempts"]) is int and 0<=row["attempts"]<=MAX_ATTEMPTS, "effect row mismatch")
    return row,body


def present(row):
    return {"key":row["key"],"phase":row["phase"],"operation":row["operation"],"attempts":row["attempts"],
            "owner_confirmation_required":row["phase"] in ("pending","absent"),"external_execution":"synthetic_only","receipt_is_historical":True}


def store_request(db,body):
    key=effect_key(body)
    old=db.execute("SELECT key FROM requests WHERE report=? AND operation=?",(body["report"],body["operation"])).fetchone()
    if old:
        require(old["key"]==key,"existing effect bound to different owner policy; no duplicate proposal")
    else:
        require(db.execute("SELECT COUNT(*) FROM requests").fetchone()[0]<MAX_REQUESTS,"effect request capacity")
        db.execute("INSERT INTO requests(key,report,operation,body,phase,binding) VALUES(?,?,?,?,'pending',?)",
                   (key,body["report"],body["operation"],raw(body).decode(),wf.digest([VERSION,"owner-review",body])))
    row,_=row_for(db,key)
    return present(row)|{"binding":row["binding"],"body":body}


def prepare(root, ident, anchor, service):
    require(type(service) is str and wf.IDENT.fullmatch(service),"trusted synthetic receiver identity required")
    with leased(root) as root:
        revision=current_policy(root,PUBLISH)
        r=task.preview(root,ident,anchor)
        require(r["manifest"]["publishable"],"unresolved source evidence")
        body={"service":service,"report":wf.digest([wf.lab_binding(root),ident,anchor,r["manifest_sha256"]]),
              "manifest":r["manifest_sha256"],"task":ident,"anchor":anchor,"lab":wf.lab_binding(root),
              "policy":revision,"operation":PUBLISH}
        with journal(root,service=service) as db:
            return store_request(db,body)


def prepare_revoke(root, key, secret):
    secret_valid(secret)
    with leased(root) as root,journal(root,secret=secret) as db:
        row,body=row_for(db,key)
        require(row["phase"]=="applied" and body["operation"]==PUBLISH,"no reconciled publication")
        require(verify_receipt(secret,body,json.loads(row["receipt"]))=="applied","invalid original receipt")
        changed=body|{"policy":current_policy(root,REVOKE),"operation":REVOKE}
        return store_request(db,changed)


def fresh(root,body):
    current_policy(root,body["operation"],body["policy"])
    if body["operation"]==PUBLISH:
        r=task.preview(root,body["task"],body["anchor"])
        require(r["manifest"]["publishable"] and r["manifest_sha256"]==body["manifest"],"source or report changed")
    # Compensation does not read withdrawn sources. It addresses original report hash only.


def approve(root,key,binding,secret,*,ttl=120):
    secret_valid(secret)
    require(type(ttl) is int and 1<=ttl<=MAX_TTL,"approval TTL")
    with leased(root) as root,journal(root,secret=secret) as db:
        row,body=row_for(db,key)
        expired_approval=(row["phase"]=="approved" and type(row["expires"]) is int and int(time.time())>=row["expires"])
        require((row["phase"] in ("pending","absent") or expired_approval) and row["binding"]==binding
                and row["attempts"]<MAX_ATTEMPTS,"effect approval invalid")
        fresh(root,body)
        db.execute("UPDATE requests SET phase='approved',expires=? WHERE key=?",(int(time.time())+ttl,key))
        return present(row_for(db,key)[0])


def observe(root,key):
    with leased(root) as root,journal(root) as db:
        return present(row_for(db,key)[0])


def finished(db,key,body,answer,secret):
    outcome=verify_receipt(secret,body,answer)
    phase={"applied":"applied","revoked":"revoked","absent":"absent","conflict":"conflict",
           "not_permitted":"absent"}[outcome]
    if phase in ("applied","revoked"):
        require((phase=="applied")== (body["operation"]==PUBLISH),"wrong effect outcome")
    # An authenticated not_permitted response from this serial receiver means
    # no effect was committed; explicit reapproval required before same-key retry.
    db.execute("UPDATE requests SET phase=?,receipt=? WHERE key=?",(phase,raw(answer).decode(),key))
    return present(row_for(db,key)[0])


def dispatch(root,key,secret,port,token):
    """Explicit trusted runner. Persist intent before remote call, never blind retry."""
    secret_valid(secret)
    with leased(root) as root:
        with journal(root,secret=secret) as db:
            row,body=row_for(db,key)
            if row["phase"] in ("applied","revoked"):
                require(verify_receipt(secret,body,json.loads(row["receipt"]))==row["phase"],"stored receipt phase mismatch")
                return present(row)
            require(row["phase"]=="approved" and row["attempts"]<MAX_ATTEMPTS
                    and type(row["expires"]) is int and int(time.time())<row["expires"],"reconcile/reapprove before dispatch")
            fresh(root,body)
            grant={"body":body,"key":key,"expires":row["expires"]}
            grant["signature"]=sign(secret,"grant",grant)
            db.execute("UPDATE requests SET phase='inflight',attempts=attempts+1 WHERE key=?",(key,))
        try:
            answer=transport.exchange(port,token,"effect_apply",grant)
            with journal(root) as db:
                return finished(db,key,body,answer,secret)
        except (OSError, ValueError, TypeError, sqlite3.Error, KeyError):
            with journal(root) as db:
                db.execute("UPDATE requests SET phase='unknown' WHERE key=? AND phase='inflight'",(key,))
                return present(row_for(db,key)[0])


def reconcile(root,key,secret,port,token):
    """Read-only remote lookup. No fresh authority or resend, even if policy changed."""
    secret_valid(secret)
    with leased(root) as root:
        with journal(root,secret=secret) as db:
            row,body=row_for(db,key)
            require(row["phase"] in ("inflight","unknown"),"no uncertain effect")
        try:
            answer=transport.exchange(port,token,"effect_lookup",{"body":body,"key":key})
            with journal(root) as db:
                return finished(db,key,body,answer,secret)
        except (OSError, ValueError, TypeError, sqlite3.Error, KeyError):
            with journal(root) as db:
                db.execute("UPDATE requests SET phase='unknown' WHERE key=?",(key,))
                return present(row_for(db,key)[0])


class ModelBroker:
    """Typed proposal/read facade. Only owner-selected handles, no grant or dispatch."""
    def __init__(self,root,handles,service):
        self.root=file_cli.checked(root)
        require(type(handles) is list and 1<=len(handles)<=16 and all(
            type(h) in (tuple,list) and len(h)==2 and type(h[0]) is str and wf.IDENT.fullmatch(h[0])
            and type(h[1]) is str and wf.HEX.fullmatch(h[1]) for h in handles),"owner selected handles")
        self.handles=tuple(tuple(h) for h in handles)
        require(type(service) is str and wf.IDENT.fullmatch(service),"receiver identity required")
        self.service=service
        self.keys=set()

    def call(self,tool,args):
        if type(tool) is not str or tool not in MODEL_SCHEMAS or not contract.valid(MODEL_SCHEMAS[tool],args):
            return {"outcome":"denied","authority":"none"}
        try:
            if tool=="report_propose":
                require(args["handle"]<=len(self.handles),"unknown handle")
                p=prepare(self.root,*self.handles[args["handle"]-1],self.service)
                self.keys.add(p["key"])
                # Do not expose owner approval binding, raw receipt, or grant.
                return {"outcome":"proposal_status","key":p["key"],"phase":p["phase"],"authority":"none"}
            require(args["key"] in self.keys,"outside selected model session")
            return observe(self.root,args["key"])|{"authority":"none"}
        except (ValueError,OSError,RuntimeError,sqlite3.Error):
            return {"outcome":"denied","authority":"none"}
