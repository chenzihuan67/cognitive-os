"""Resumable, bounded uploads into the existing content-addressed asset library.

Remote callers supply bytes and a publisher hash, never a server path. The
original asset intake's copy, digest, deduplication and validation are reused.
"""
import base64
import os
from pathlib import Path, PureWindowsPath
import re
import sqlite3
from uuid import uuid4

from .model_assets import stamp
from .vault_candidate import plain, hashfile
from .remote_access import fields, identifier, need

CHUNK=4<<20
QUOTA=64<<30


class RemoteAssets:
    def __init__(self,access):
        self.access=access; self.manager=access.app.assets
        self.root=access.path.parent/'remote-uploads'
        self.root.mkdir(exist_ok=True,mode=0o700);plain(self.root)
        with access.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,role TEXT NOT NULL,
                  name TEXT NOT NULL, sha TEXT NOT NULL, size INTEGER NOT NULL, source TEXT NOT NULL,
                  license TEXT NOT NULL, state TEXT NOT NULL, token TEXT, asset TEXT);
                CREATE TABLE IF NOT EXISTS asset_jobs(token TEXT PRIMARY KEY, role TEXT NOT NULL);''')

    def path(self,ident):return self.root/identifier(ident)

    def file_size(self,p):
        if not os.path.lexists(p):return 0
        st=plain(p).stat(); need(p.is_file() and st.st_nlink==1)
        return st.st_size

    def visible(self,role):
        if role=='personal':return None
        return self.access.scoped_ids('asset')|self.access.scoped_ids('admitted-asset')

    def entitled(self,role,ident,write=False):
        identifier(ident)
        if role=='test':
            allowed=self.access.scoped_ids('asset') if write else self.visible(role)
            need(ident in allowed,'Asset not in test scope')

    def remember_job(self,role,job):
        with self.access.db() as db:db.execute('INSERT INTO asset_jobs VALUES(?,?)',(job['token'],role))
        return job

    def prepare_intake(self,role,row,token):
        with self.access.db() as db:
            db.execute('INSERT INTO asset_jobs VALUES(?,?)',(token,role))
            changed=db.execute("""UPDATE uploads SET state='importing',token=?
                WHERE id=? AND role=? AND state=? AND token IS ?""",
                (token,row['id'],role,row['state'],row['token']))
            need(changed.rowcount==1,'Upload changed')

    def job(self,role):
        current=self.manager.status(); token=current.get('token')
        with self.access.db() as db:
            row=db.execute('SELECT role FROM asset_jobs WHERE token=?',(token,)).fetchone()
        return current if row==(role,) else {}

    def upload_row(self,role,ident):
        identifier(ident)
        with self.access.db() as db:
            db.row_factory=sqlite3.Row
            row=db.execute('SELECT * FROM uploads WHERE id=? AND role=?',(ident,role)).fetchone()
        need(row,'Upload unavailable');return dict(row)

    @staticmethod
    def provenance(row):
        prefix=f"remote-{row['role']}:{row['id']} · "
        if row['source'].startswith(prefix):
            source=row['source'][len(prefix):]
            if source.strip() and row['license'].strip():
                return dict(source=source,license=row['license'])
        return {}

    def registered_copy(self,row,job):
        # A missing or changed copy must not strand all other uploads, or
        # grant access solely because an earlier worker returned success.
        try:
            blob=plain(self.manager.blob(row['sha']))
            before=stamp(blob.stat())
            if self.file_size(blob)!=row['size']:
                return False
            just_checked=(job.get('token')==row['token'] and job.get('state')=='done'
                          and self.manager.verified.get(row['sha'])==before)
            return (just_checked or hashfile(blob)==row['sha']) and stamp(plain(blob).stat())==before
        except (OSError,ValueError):
            return False

    def sync(self,role,ident):
        row=self.upload_row(role,ident);p=self.path(ident)
        if row['state']=='importing':
            job=self.job(role)
            if job.get('token')!=row['token'] or job.get('state') not in ('busy','ready'):
                with self.manager.db() as db:
                    item=db.execute('SELECT id,size FROM assets WHERE name=? AND sha=? AND source=? AND license=? AND trash=0',
                        (row['name'],row['sha'],row['source'],row['license'])).fetchone()
                    operation=db.execute("""SELECT o.state,p.planned,p.uploaded_asset
                        FROM operations o LEFT JOIN intake_progress p ON p.token=o.token
                        WHERE o.token=? AND o.action='import'""",(row['token'],)).fetchone()
                # A crash after durable asset registration but before this
                # receipt must not cause a duplicate import or delete a copy
                # without evidence. Normal successful jobs already checked SHA.
                state='interrupted';asset=None
                # A new operation needs its own durable reference. For older
                # ledgers retain the exact-key + full hash recovery path.
                if item and item['size']==row['size'] and operation and self.provenance(row) and (
                        operation['uploaded_asset']==item['id'] or
                        operation['planned'] is None and operation['state'] in ('done','interrupted')):
                    if self.registered_copy(row,job):
                        asset=item['id'];state='done'
                elif job.get('token')==row['token'] and job.get('state') in ('failed','partial','cancelled'):
                    state='failed'
                with self.access.db() as db:
                    changed=db.execute("""UPDATE uploads SET state=?,asset=? WHERE id=? AND role=?
                        AND state='importing' AND token=?""",(state,asset,ident,role,row['token']))
                    need(changed.rowcount==1,'Upload changed')
                    if asset and role=='test':
                        db.execute("INSERT OR IGNORE INTO scope VALUES('asset',?)",(identifier(asset),))
                if state=='done' and p.exists():plain(p).unlink()
                row=self.upload_row(role,ident)
        received=row['size'] if row['state']=='done' else self.file_size(p)
        need(received<=row['size'],'Staged file exceeds declared size')
        result={k:row[k] for k in ('id','name','sha','size','state','asset')}|{'received':received}
        if row['state'] not in ('done','cancelled'):
            result.update(self.provenance(row))
        return result

    def upload(self,role,action,args):
        if action=='assetUploads':
            fields(args)
            with self.access.db() as db:ids=[r[0] for r in db.execute("""SELECT id FROM uploads WHERE role=?
                ORDER BY state IN ('done','cancelled'),rowid DESC LIMIT 100""",(role,))]
            return [self.sync(role,i) for i in ids]
        if action=='assetUploadStart':
            fields(args,('id','name','sha','size','source','license'))
            ident=identifier(args['id']);name=args['name'];size=args['size'];sha=args['sha']
            need(isinstance(name,str) and 0<len(name)<=160 and name not in ('.','..') and Path(name).name==name and
                 PureWindowsPath(name).name==name and not PureWindowsPath(name).is_reserved() and name.rstrip(' .')==name and
                 not any(ord(c)<32 or c in ':*?"<>|\\/' for c in name))
            need(type(size) is int and 0<size<=QUOTA and isinstance(sha,str) and re.fullmatch('[a-f0-9]{64}',sha))
            need(all(isinstance(args[k],str) and 0<len(args[k].strip())<=160 for k in ('source','license')))
            source=f'remote-{role}:{ident} · '+args['source'].strip();license=args['license'].strip()
            with self.access.db() as db:
                old=db.execute('SELECT role,name,sha,size,source,license FROM uploads WHERE id=?',(ident,)).fetchone()
                if old:need(old==(role,name,sha,size,source,license),'Upload identifier conflict')
                else:
                    if role=='test':need(len(self.visible(role))<396,'Test asset quota')
                    count,total=db.execute("SELECT count(*),coalesce(sum(size),0) FROM uploads WHERE role=? AND state NOT IN ('done','cancelled')",(role,)).fetchone()
                    need(count<4 and total+size<=QUOTA,'Upload quota')
                    self.manager.require_space(size)
                    with self.path(ident).open('xb'):pass
                    db.execute('INSERT INTO uploads VALUES(?,?,?,?,?,?,?,\'receiving\',NULL,NULL)',(ident,role,name,sha,size,source,license))
            return self.sync(role,ident)
        if action=='assetUploadChunk':
            fields(args,('id','offset','data'));ident=identifier(args['id']);row=self.upload_row(role,ident)
            need(self.provenance(row),'Upload provenance unavailable')
            need(row['state']=='receiving');p=plain(self.path(ident));offset=args['offset']
            data=base64.b64decode(args['data'],validate=True);need(type(offset) is int and 0<len(data)<=CHUNK)
            size=self.file_size(p);need(0<=offset<=size and offset+len(data)<=row['size'],'Invalid upload offset')
            if offset<size:
                need(offset+len(data)<=size,'Partial retry; query current offset')
                with p.open('rb') as stream:stream.seek(offset);need(stream.read(len(data))==data,'Chunk conflict')
            else:
                self.manager.require_space(len(data))
                with p.open('ab') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            return self.sync(role,ident)
        fields(args,('id',));ident=identifier(args['id']);current=self.sync(role,ident)
        if action=='assetUploadStatus':return current
        row=self.upload_row(role,ident)
        if action=='assetUploadCancel':
            need(row['state'] not in ('importing','done'))
            p=self.path(ident)
            if p.exists():plain(p).unlink()
            with self.access.db() as db:db.execute("UPDATE uploads SET state='cancelled' WHERE id=?",(ident,))
            return self.sync(role,ident)
        if action=='assetUploadFinish':
            if row['state'] in ('importing','done'):return current
            need(self.provenance(row),'Upload provenance unavailable')
            need(row['state'] in ('receiving','failed','interrupted') and current['received']==row['size'],'Upload incomplete')
            p=plain(self.path(ident));need(p.stat().st_nlink==1)
            self.manager.start_verified_upload(p,row['name'],stamp(p.stat()),row['source'],row['license'],row['sha'],
                prepare=lambda token:self.prepare_intake(role,row,token))
            return self.sync(role,ident)
        raise ValueError('Unknown upload action')

    def page(self,role,args):
        fields(args,(),('trash','offset','query'));trash=args.get('trash',False);offset=args.get('offset',0);query=args.get('query','')
        need(type(trash) is bool and type(offset) is int and offset>=0 and isinstance(query,str) and len(query)<=200)
        # Synchronize completed staged imports before displaying the index.
        with self.access.db() as db:ids=[r[0] for r in db.execute("SELECT id FROM uploads WHERE role=? AND state='importing'",(role,))]
        for i in ids:self.sync(role,i)
        if role=='personal':
            data=self.manager.page(trash,offset,query);data.update(job=self.job(role),history=[]);return data
        visible=sorted(self.visible(role));items=[];total=size=0
        if visible:
            need(len(visible)<=400,'Test asset admission limit')
            marks=','.join('?' for _ in visible)
            where=f' WHERE a.id IN ({marks}) AND a.trash=? AND instr(lower(a.name||a.format||a.sha),lower(?))>0'
            with self.manager.db() as db:
                total=db.execute('SELECT count(*) FROM assets a'+where,(*visible,trash,query)).fetchone()[0]
                size=db.execute(f'SELECT coalesce(sum(size),0) FROM (SELECT size FROM assets WHERE id IN ({marks}) GROUP BY sha)',visible).fetchone()[0]
                for row in db.execute('SELECT a.* FROM assets a'+where+' ORDER BY a.created DESC,a.id LIMIT 40 OFFSET ?',(*visible,trash,query,offset)):
                    r=dict(row);r['refs']=db.execute(f'SELECT count(*) FROM assets WHERE sha=? AND id IN ({marks})',(r['sha'],*visible)).fetchone()[0]
                    r['versions']=db.execute(f'SELECT count(DISTINCT sha) FROM assets WHERE name=? AND source=? AND id IN ({marks})',(r['name'],r['source'],*visible)).fetchone()[0]
                    bound=db.execute('SELECT ready FROM image_bindings WHERE id=?',(r['id'],)).fetchone()
                    r['binding']=bound[0] if bound else None
                    kind=db.execute('SELECT role FROM image_roles WHERE sha=?',(r['sha'],)).fetchone();r['role']=kind[0] if kind else None
                    check=db.execute('SELECT * FROM verification WHERE sha=?',(r['sha'],)).fetchone();r['verification']=dict(check) if check else None
                    if not trash and r['format']=='GGUF':
                        r['import_hold']=self.manager.gguf_hold(r,check)
                    r['missing']=db.execute(f'''SELECT count(*) FROM dependencies d WHERE d.parent=? AND NOT EXISTS
                        (SELECT 1 FROM assets WHERE name=d.required AND source=? AND trash=0 AND id IN ({marks}))''',(r['id'],r['source'],*visible)).fetchone()[0]
                    r['remote_writable']=r['id'] in self.access.scoped_ids('asset');items.append(r)
        return dict(items=items,total=total,size=size,cleanup=0,job=self.job(role),history=[])

    def dispatch(self,role,action,args):
        with self.access.lock:
            if action.startswith('assetUpload'):return self.upload(role,action,args)
            if action=='assetPage':return self.page(role,args)
            if action=='assetStatus':fields(args);return self.job(role)
            if action=='assetCancel':
                fields(args,('token',));identifier(args['token']);need(self.job(role).get('token')==args['token']);return self.manager.cancel(args['token'])
            fields(args,('action',),('ident','confirm'))
            op=args['action'];need(op in ('verify','detect','deploy','detach','trash','restore','purge','cleanup'))
            if op=='cleanup':need(role=='personal')
            else:
                raw=args.get('ident');ids=raw if isinstance(raw,list) else [raw]
                need(1<=len(ids)<=40)
                for i in ids:self.entitled(role,i,write=op!='verify')
            return self.remember_job(role,self.manager.start(**args))
