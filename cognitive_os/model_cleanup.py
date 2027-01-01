"""Explicit local-owner deletion of a previously closed, exact named Ollama model.

Use the original engine's named-delete API, never unlink shared blobs here.
A durable request marker keeps old and new update supervisors from switching
while the effect is uncertain. Recovery observes only; no automatic resend.
"""
from contextlib import closing
from http.client import HTTPConnection
import json
import os
import re
import stat
import time
from uuid import uuid4

from . import ollama_adapter, studio_install
from .studio_profiles import LOCAL_TEXT, candidate_tag
from .vault_candidate import plain

TABLE = 'personal_model_named_cleanup'


def _table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS personal_model_named_cleanup(
        id TEXT PRIMARY KEY, queue_id TEXT NOT NULL, name TEXT NOT NULL, pin TEXT NOT NULL,
        raw BLOB NOT NULL, phase TEXT NOT NULL, stamp REAL NOT NULL, kind TEXT NOT NULL DEFAULT 'named')""")
    if 'kind' not in {r[1] for r in db.execute("PRAGMA table_info(personal_model_named_cleanup)")}:
        db.execute("ALTER TABLE personal_model_named_cleanup ADD COLUMN kind TEXT NOT NULL DEFAULT 'named'")


def owner_cleanup_rows(access):
    """Scoped owner-only outcomes; never expose paths, raw manifests or arbitrary tags."""
    with access.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(TABLE,)).fetchone():return {}
        kind="c.kind" if 'kind' in {r[1] for r in db.execute("PRAGMA table_info(personal_model_named_cleanup)")} else "'named'"
        rows=db.execute(f"""SELECT c.id,c.queue_id,c.name,c.pin,c.phase,{kind} FROM personal_model_named_cleanup c
            JOIN personal_model_queue q ON q.id=c.queue_id
            WHERE q.phase!='clean_retry_replaced' ORDER BY c.rowid DESC LIMIT 100""")
        result={}
        for ident,queue_id,name,pin,phase,kind in rows:
            if name in LOCAL_TEXT and pin==LOCAL_TEXT[name].digest and name not in result:
                result[name]=dict(id=ident,queue_id=queue_id,pin=pin,phase=phase,kind=kind)
        return result


def _no_grant(db,name,pin):
    from .remote_access import need, installation_records, model_pins
    saved=json.loads(db.execute("SELECT models FROM settings WHERE id=1").fetchone()[0])
    roles=[model_pins(saved[r]) for r in ('personal','test')]
    need(all(name not in role and all(v.removeprefix('sha256:')!=pin for v in role.values()) for role in roles), '原型号或同摘要仍有许可，不删除。')
    need(name not in installation_records(db))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_model_receipts'").fetchone():
        need(not db.execute('SELECT 1 FROM personal_model_receipts WHERE name=?',(name,)).fetchone())


def _closed_attempt(access,db,queue_id,name,pin):
    from .remote_access import need, installation_records, installation_states
    history=installation_states(db,installation_records(db))
    need(history.get(name)=='closed_unapproved' and not any(v in ('unconfirmed','incomplete_pending','incomplete') for v in history.values()))
    _no_grant(db,name,pin)
    row=db.execute('SELECT name,pin,state,phase,recovery FROM personal_model_queue WHERE id=?',(queue_id,)).fetchone()
    need(row is not None and row[:2]==(name,pin) and (row[2]=='needs_review' or row[2:4]==('failed','closed_unapproved') or
         (row[2]=='queued' and row[4]==1 and access.model_install_queue.paused)), '旧尝试已变化。')
    need(not db.execute("SELECT 1 FROM personal_model_queue WHERE state='running' OR (id<>? AND state IN ('needs_review','queued') AND recovery=1)",(queue_id,)).fetchone())
    return row


def _catalog(name,pin,*,before=False):
    """Exact target, no duplicate or alias; unrelated names remain untouched."""
    from .remote_access import need
    data=ollama_adapter.request_json('/api/tags')
    rows=data.get('models')
    need(not data.get('error') and isinstance(rows,list),'目录状态未核实。')
    target=[];aliases=[];seen=set()
    for r in rows:
        need(isinstance(r,dict) and isinstance(r.get('name'),str))
        canonical=ollama_adapter.catalog_key(r['name'])
        need(canonical and canonical not in seen and canonical==ollama_adapter.catalog_key(r.get('model',r['name'])))
        seen.add(canonical)
        digest=ollama_adapter.catalog_digest(r.get('digest'))
        need(digest,'目录摘要不完整。')
        if canonical==ollama_adapter.catalog_key(name) or candidate_tag(r['name'])==name:
            target.append((r['name'],digest))
        elif digest==pin:aliases.append(r['name'])
    if before:
        need(target==[(name,pin)] and not aliases,'原型号或摘要已变化，或存在同摘要别名；不删除。')
    else:
        need(not target,'原型号仍存在，清理结果待核对。')
    return not aliases


def _delete(name):
    """Fixed upstream endpoint. A lost acknowledgement is not permission to resend."""
    from .remote_access import need
    need(name in LOCAL_TEXT)
    with closing(HTTPConnection(ollama_adapter.HOST,ollama_adapter.PORT,timeout=120)) as conn:
        conn.request('DELETE','/api/delete',json.dumps({'model':name}),{'Content-Type':'application/json'})
        response=conn.getresponse()
        need(response.status==200,'删除回执未确认。')
        raw = response.read(65537)
        need(len(raw) <= 65536, '删除回执异常。')
        ollama_adapter.require_complete(response)
        ollama_adapter.delete_receipt(raw)


def _absence(root,name,pin,raw,*,allow_named=False):
    items=studio_install.descriptors(raw,LOCAL_TEXT[name])
    path=studio_install.manifest_path(root,name)
    if path is not None:
        studio_install.require(allow_named and path.read_bytes()==raw,'原命名清单状态未核实。')
        return 'named_still_present'
    try:
        studio_install._require_empty_target(root,name,items)
        try:(root/'blobs'/('sha256-'+pin)).lstat()
        except FileNotFoundError:return 'cleaned'
        return 'named_removed_residue'
    except (OSError,ValueError):
        # Exact named object is absent but a residual or path uncertainty
        # prevents a clean retry. Never manually delete mixed/shared weights.
        return 'named_removed_residue'


def _settle(access,ident,name,pin,outcome):
    from .remote_access import need
    with access.lock,access.db() as db:
        db.execute('BEGIN IMMEDIATE')
        _no_grant(db,name,pin)
        need(db.execute("UPDATE personal_model_named_cleanup SET phase=?,stamp=? WHERE id=? AND name=? AND pin=? AND phase='requesting'",
                        (outcome,time.time(),ident,name,pin)).rowcount==1)
        need(db.execute("UPDATE personal_model_install SET state='closed_unapproved' WHERE name=? AND state='cleanup_pending'",(name,)).rowcount==1)
        db.execute('INSERT INTO audit(stamp,actor,action,status) VALUES(?,?,?,?)',(int(time.time()),'owner','personalModel:'+name,outcome))


def discard_named(access,id,name,pin,confirmed):
    from .remote_access import need
    need(confirmed is True and isinstance(name,str) and name in LOCAL_TEXT and pin==LOCAL_TEXT[name].digest)
    need(access.control is not None and studio_install.supported(access.control.services.root))
    if not access.management.acquire(blocking=False):raise ValueError('有本机管理操作正在进行，本次未删除。')
    attempted=False
    try:
        with access.gpu_guard():
            need(not access.app.gpu_busy() and access.control.runtime.shared_hold() is None)
            with access.model_install_queue.guard,access.db() as db:
                db.execute('BEGIN');original=_closed_attempt(access,db,id,name,pin)
            # The failed named manifest must already be the exact trusted one.
            root=plain(access.control.services.root/'Resources'/'Models'/'Ollama')
            raw,_=studio_install._local_manifest(root,name)
            attempted=True
            access.prepare_managed_engine(None,stopping=lambda:access.model_install_queue.stopping)
            managed_root,check,_=studio_install._managed_engine(access,name)
            need(managed_root==root);check(recheck_owner=True);_catalog(name,pin,before=True)
            need(studio_install._local_manifest(root,name)[0]==raw)
            ident=uuid4().hex
            with access.model_install_queue.guard,access.lock,access.db() as db:
                db.execute('BEGIN IMMEDIATE')
                need(_closed_attempt(access,db,id,name,pin)==original,'原尝试已变化。')
                _table(db)
                need(not db.execute("SELECT 1 FROM personal_model_named_cleanup WHERE phase='requesting'").fetchone())
                db.execute("INSERT INTO personal_model_named_cleanup(id,queue_id,name,pin,raw,phase,stamp,kind) VALUES(?,?,?,?,?,'requesting',?,'named')",(ident,id,name,pin,raw,time.time()))
                need(db.execute("UPDATE personal_model_install SET state='cleanup_pending' WHERE name=? AND state='closed_unapproved'",(name,)).rowcount==1)
                db.execute('INSERT INTO audit(stamp,actor,action,status) VALUES(?,?,?,?)',(int(time.time()),'owner','personalModel:'+name,'cleanup_request'))
                access.model_install_queue.paused=True
            # From here a lost response is an uncertain effect. No blind retry.
            try:
                check(recheck_owner=True);_catalog(name,pin,before=True)
                need(studio_install._local_manifest(root,name)[0]==raw)
                _delete(name)
                check(recheck_owner=True)
                no_alias=_catalog(name,pin)
                outcome=_absence(root,name,pin,raw)
                if not no_alias:outcome='named_removed_residue'
            except Exception:
                raise ValueError('删除结果未核实，原记录和更新保护保留。停止原受管引擎后核对，不会再次删除。') from None
            _settle(access,ident,name,pin,outcome)
        return access.personal_models()
    finally:
        access.management.release()
        if attempted:access.control.runtime.completed()


def _empty_named_roots(root):
    """Strict empty-store proof, not a new reference graph implementation.

    Both 0.40 manifest roots are checked; any named file, redirect, unknown
    layout, or excessive traversal vetoes offline full-blob removal.
    """
    for folder in (root/'manifests',root/'manifests-v2'):
        try:plain(folder)
        except FileNotFoundError:continue
        if not folder.is_dir():return False
        stack=[(folder,0)];count=0
        while stack:
            directory,depth=stack.pop()
            if depth>4:return False
            with os.scandir(plain(directory)) as entries:
                for entry in entries:
                    count+=1
                    if count>4096 or not entry.is_dir(follow_symlinks=False) or entry.is_symlink():return False
                    stack.append((plain(directory/entry.name),depth+1))
    return True


def _identity(path):
    from .remote_access import need
    st=plain(path).stat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,'残留路径不是独立普通文件，不删除。')
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def _orphan_paths(root,name,pin,raw):
    from .remote_access import need
    need(_empty_named_roots(root),'模型库并非空库，不能离线删除完整权重。')
    items=studio_install.descriptors(raw,LOCAL_TEXT[name]);digests={'sha256-'+pin}|{i['digest'].replace(':','-') for i in items}
    blobs=plain(root/'blobs');need(blobs.is_dir());paths={}
    with os.scandir(blobs) as entries:
        for item in entries:
            entry=item.name
            matched=entry in digests or any(entry==d+'-partial' or entry.startswith(d+'-partial-') for d in digests)
            if not matched:continue
            need(entry in digests or any(re.fullmatch(re.escape(d)+r'-partial(?:-\d+)?',entry) for d in digests),
                 '残留名称不是该版本的已知分片，不删除。')
            need(len(paths)<4096,'残留数量超出核对范围。')
            path=blobs/entry;paths[path]=_identity(path)
    return paths


def discard_empty_orphans(access,id,name,pin,confirmed):
    """Explicit empty-store fallback. Never prune another model or arbitrary path."""
    from .remote_access import need, installation_records, installation_states
    need(confirmed is True and isinstance(name,str) and name in LOCAL_TEXT and pin==LOCAL_TEXT[name].digest)
    need(access.control is not None and studio_install.supported(access.control.services.root))
    if not access.management.acquire(blocking=False):raise ValueError('有本机管理操作正在进行，本次未删除。')
    try:
        with access.gpu_guard():
            need(access._install_engine_state()=='stopped' and access.control.runtime.shared_hold() is None and not access.app.gpu_busy(),
                 '仅原受管引擎停止、无在途任务时核对空库残留。')
            root=plain(access.control.services.root/'Resources'/'Models'/'Ollama')
            def empty_ledger(db):
                original=_closed_attempt(access,db,id,name,pin)
                history=installation_states(db,installation_records(db))
                saved=json.loads(db.execute('SELECT models FROM settings WHERE id=1').fetchone()[0])
                need(history=={name:'closed_unapproved'} and not saved['personal'] and not saved['test'],
                     '仍有其他模型记录或许可，不能按空库处理。')
                return original
            with access.model_install_queue.guard,access.db() as db:
                db.execute('BEGIN');original=empty_ledger(db)
            # The official catalog is accessed only for the previously approved
            # fixed pin. No file deletion when the old pin cannot be reverified.
            raw=studio_install.registry(name);paths=_orphan_paths(root,name,pin,raw)
            need(paths,'目标已经没有已知残留，请直接核对后重新排队。')
            need(access._install_engine_state()=='stopped','原引擎状态已变化。')
            ident=uuid4().hex
            with access.model_install_queue.guard,access.lock,access.db() as db:
                db.execute('BEGIN IMMEDIATE')
                need(empty_ledger(db)==original and _orphan_paths(root,name,pin,raw)==paths,'原安装目录已变化。')
                _table(db)
                need(not db.execute("SELECT 1 FROM personal_model_named_cleanup WHERE phase='requesting'").fetchone())
                db.execute("INSERT INTO personal_model_named_cleanup(id,queue_id,name,pin,raw,phase,stamp,kind) VALUES(?,?,?,?,?,'requesting',?,'empty_orphans')",(ident,id,name,pin,raw,time.time()))
                need(db.execute("UPDATE personal_model_install SET state='cleanup_pending' WHERE name=? AND state='closed_unapproved'",(name,)).rowcount==1)
                db.execute('INSERT INTO audit(stamp,actor,action,status) VALUES(?,?,?,?)',(int(time.time()),'owner','personalModel:'+name,'empty_orphans_request'))
                access.model_install_queue.paused=True
            try:
                for path,identity in paths.items():
                    need(access._install_engine_state()=='stopped' and _empty_named_roots(root) and _identity(path)==identity,
                         '目录、引擎或文件身份已变化。')
                    path.unlink()
                need(access._install_engine_state()=='stopped' and _empty_named_roots(root),'原引擎或模型库状态已变化。')
                outcome='cleaned' if not _orphan_paths(root,name,pin,raw) else 'named_removed_residue'
            except Exception:
                raise ValueError('空库残留清理结果未核实，保留原记录与更新保护；停止引擎后只读核对，不自动继续删除。') from None
            _settle(access,ident,name,pin,outcome)
        return access.personal_models()
    finally:access.management.release()


def check_discard(access,id,name,pin,confirmed):
    """Only observe the exact pending deletion after the owner stopped the engine."""
    from .remote_access import need
    need(confirmed is True and isinstance(name,str) and name in LOCAL_TEXT and pin==LOCAL_TEXT[name].digest)
    need(access.control is not None and studio_install.supported(access.control.services.root))
    if not access.management.acquire(blocking=False):raise ValueError('管理操作进行中，请稍后核对。')
    try:
        with access.gpu_guard(reconcile=True):
            need(access.control.runtime.shared_hold()=='model_install_pending' and not access.app.gpu_busy())
            need(access._install_engine_state()=='stopped','原引擎尚未停止，仅核对后再结束清理。')
            with access.db() as db:
                db.execute('BEGIN');_no_grant(db,name,pin)
                need(db.execute("SELECT state FROM personal_model_install WHERE name=?",(name,)).fetchone()==('cleanup_pending',))
                kind="kind" if 'kind' in {r[1] for r in db.execute("PRAGMA table_info(personal_model_named_cleanup)")} else "'named'"
                row=db.execute(f"SELECT raw,{kind} FROM personal_model_named_cleanup WHERE id=? AND name=? AND pin=? AND phase='requesting'",(id,name,pin)).fetchone()
                need(row is not None)
            root=plain(access.control.services.root/'Resources'/'Models'/'Ollama')
            # A valid pinned journal plus a confirmed stopped engine proves
            # the effect cannot still be running. Unreadable residuals remain
            # unverified; close the hold but never claim that they are clean.
            studio_install.descriptors(row[0],LOCAL_TEXT[name])
            try:
                if row[1]=='empty_orphans':
                    outcome='cleaned' if _empty_named_roots(root) and not _orphan_paths(root,name,pin,row[0]) else 'named_removed_residue'
                else:outcome=_absence(root,name,pin,row[0],allow_named=True)
            except (OSError,ValueError):outcome='cleanup_unverified'
            need(access._install_engine_state()=='stopped','引擎已变化，保留原清理记录。')
            _settle(access,id,name,pin,outcome)
        return access.personal_models()
    finally:access.management.release()
