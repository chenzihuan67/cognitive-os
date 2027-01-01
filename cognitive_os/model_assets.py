"""Owner-only local model copies. No imports of model code or deserialization."""
from contextlib import closing, contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from .studio_comfy import FILES
from . import studio_xl as xl
from .studio_tools import AssetUnavailable, require
from .vault_candidate import plain, syncdir

EXT = {'.safetensors', '.gguf', '.onnx', '.bin', '.ckpt', '.pt', '.pth', '.ggml',
       '.tflite', '.engine', '.pkl', '.h5', '.model', '.pb', '.mlmodel', '.sft',
       '.xml', '.json', '.txt', '.vocab', '.data', '.onnx_data', '.msgpack', '.npz'}
CHUNK = 4 << 20
ZERO_BLOCK = bytes(CHUNK)
LIMIT = 10000
CHECK_SPACE_EVERY = 64 << 20
METADATA_RESERVE = 16 << 20


def pick(folder):
    script = """import json,tkinter as tk,sys
from tkinter import filedialog
root=tk.Tk()
root.withdraw()
root.attributes('-topmost',True)
if sys.argv[1]=='folder':
    p=filedialog.askdirectory(parent=root,mustexist=True,title='选择模型目录')
    result=[p] if p else []
else:
    result=filedialog.askopenfilenames(parent=root,title='选择一个或多个模型文件')
print(json.dumps(result))
"""
    proc = subprocess.run([sys.executable, '-I', '-c', script, 'folder' if folder else 'files'],
                          timeout=300, check=True, capture_output=True)
    return [Path(p) for p in json.loads(proc.stdout)]


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), '重复字段')
    return result


def inspect_model(path, name, sha, roles=None):
    """Bounded static hints, never a runtime or publisher attestation."""
    ext = Path(name).suffix.lower()
    size = path.stat().st_size
    with path.open('rb') as f:
        prefix = f.read(24)
        if prefix.startswith(b'GGUF'):
            version = int.from_bytes(prefix[4:8], 'little')
            valid = len(prefix) == 24 and version in (2, 3) and size > 24
            return 'GGUF', f'v{version} · 可尝试 Ollama 单独导入，架构未验证' if valid else '头部异常或版本未知'
        if ext == '.gguf':
            return 'GGUF?', '签名不符，禁止加载'
        if prefix[8:9] == b'{' or ext in ('.sft', '.safetensors'):
            try:
                n = int.from_bytes(prefix[:8], 'little')
                require(2 <= n <= min(8 << 20, size-8), '头部异常或超过限制')
                f.seek(8)
                data = json.loads(f.read(n).decode(), object_pairs_hook=unique)
                meta = data.pop('__metadata__', {})
                require(data and isinstance(meta, dict) and
                        all(isinstance(v,str) for v in meta.values()), '缺少张量或元数据异常')
                end = 0
                for t in sorted(data.values(), key=lambda v: v['data_offsets']):
                    a,b = t['data_offsets']
                    require(type(a) is type(b) is int and a == end <= b, '偏移异常')
                    shape = t['shape']
                    require(isinstance(shape,list) and len(shape) <= 64 and
                            all(type(x) is int and 0 <= x <= size for x in shape), '维度异常')
                    dtype = t['dtype']
                    width = {'BOOL':1,'BF16':2,'F8_E4M3':1,'F8_E5M2':1}.get(dtype)
                    if re.fullmatch('[FIU](8|16|32|64)',dtype):
                        width = int(dtype[1:])//8
                    require(width and math.prod(shape)*width == b-a, '类型未知或长度异常')
                    end = b
                require(end+n+8 == size, '内容不完整')
                if sha in FILES.values():
                    return 'SafeTensors', '匹配 Z-Image 固定组件，需另核对引擎安装'
                detected = xl.classify(data,meta)
                if detected:
                    if roles is not None:
                        roles.append(detected)
                    return 'SafeTensors', ('SDXL 完整检查点候选' if detected=='xl' else 'SDXL LoRA 候选')+' · 待实际推理验证'
                role = '权重'
                if any('lora_' in k.lower() or '.lora.' in k.lower() for k in data):
                    role = 'LoRA · 需匹配底模'
                elif any('conditioner.embedders.1.' in k for k in data):
                    role = '疑似 SDXL 检查点'
                elif any('model.diffusion_model.' in k for k in data):
                    role = '扩散模型'
                return 'SafeTensors', role+' · 当前固定工作流不支持直接加载'
            except (ValueError, TypeError, AttributeError, KeyError, RecursionError, IndexError):
                if ext in ('.sft','.safetensors'):
                    return 'SafeTensors?', '结构异常或超出解析范围，仅保存'
    if prefix.startswith((b'PK\x03\x04', b'\x80')) or ext in ('.pt','.pth','.bin','.ckpt','.pkl'):
        return '归档或二进制', '可能含可执行序列化内容，仅保存'
    if prefix[4:8] == b'TFL3':
        return 'TFLite', '签名匹配，无适配器'
    return (ext[1:].upper() or '未知')+'?', '仅按文件名登记，未验证兼容性'


def reserve_bytes(total):
    return min(8 << 30, max(64 << 20, total // 100))


def stamp(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


class Assets:
    def __init__(self, state, studio=None):
        self.studio = studio
        self.root = plain(state)/'model-assets'
        self.root.mkdir(exist_ok=True, mode=0o700)
        self.path = plain(self.root)/'index.sqlite3'
        self.lock = Lock()
        self.stop = Event()
        self.job = {}
        self.verified = {}
        self.retry_batch = None
        self.phase_start = self.last_chunk = 0.0
        self.pending = []
        with self.db() as db:
            require(db.execute("PRAGMA user_version").fetchone()[0] in (0,1), '不支持此资产库版本')
            db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS assets(
                id TEXT PRIMARY KEY, name TEXT, sha TEXT, size INTEGER, format TEXT,
                note TEXT, source TEXT, license TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP,
                trash INTEGER DEFAULT 0, UNIQUE(name,sha,source,license));
            CREATE INDEX IF NOT EXISTS by_hash ON assets(sha);
            CREATE INDEX IF NOT EXISTS by_size ON assets(size);
            CREATE INDEX IF NOT EXISTS by_state ON assets(trash,created);
            CREATE TABLE IF NOT EXISTS operations(
                token TEXT PRIMARY KEY, action TEXT, state TEXT, started TEXT DEFAULT CURRENT_TIMESTAMP,
                done INTEGER DEFAULT 0, failed INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS intake_progress(
                token TEXT PRIMARY KEY, planned INTEGER NOT NULL, added INTEGER NOT NULL DEFAULT 0,
                duplicates INTEGER NOT NULL DEFAULT 0, reused_bytes INTEGER NOT NULL DEFAULT 0,
                uploaded_asset TEXT);
            CREATE TABLE IF NOT EXISTS cleanup(sha TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS tombstones(
                id TEXT PRIMARY KEY, operation TEXT, removed TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS verification(
                sha TEXT PRIMARY KEY, valid INTEGER, checked TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS dependencies(
                parent TEXT, required TEXT, PRIMARY KEY(parent,required));
            CREATE INDEX IF NOT EXISTS required_name ON dependencies(required);
            CREATE INDEX IF NOT EXISTS logical_name ON assets(name,source);
            PRAGMA user_version=1;
            COMMIT;
            """)
            xl.setup(db)
            db.execute("CREATE TABLE IF NOT EXISTS image_roles(sha TEXT PRIMARY KEY, role TEXT NOT NULL)")
            if db.execute("UPDATE operations SET state='interrupted' WHERE state='busy'").rowcount:
                self.job = dict(state='interrupted')
            try:
                self.sweep(db)
            except OSError:
                self.job = dict(state='failed', errors=['清理未完成，请解除文件占用再重试'])

    @contextmanager
    def db(self):
        plain(self.root)
        if os.path.lexists(self.path):
            require(plain(self.path).stat().st_nlink == 1, '索引链接异常')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA secure_delete=ON')
            yield db

    def blob(self, sha):
        require(re.fullmatch('[a-f0-9]{64}',sha), '摘要异常')
        return plain(self.root)/sha

    def sweep(self, db):
        (self.root/'copy.part').unlink(missing_ok=True)
        for sha, in db.execute('SELECT sha FROM cleanup').fetchall():
            if not db.execute('SELECT 1 FROM assets WHERE sha=?',(sha,)).fetchone():
                path = self.blob(sha)
                path.unlink(missing_ok=True)
                require(not os.path.lexists(path), '清理未完成')
                db.execute('DELETE FROM verification WHERE sha=?',(sha,))
                db.execute('DELETE FROM image_roles WHERE sha=?',(sha,))
                self.verified.pop(sha,None)
                syncdir(self.root)
            db.execute('DELETE FROM cleanup WHERE sha=?',(sha,))

    def gguf_hold(self, row, checked):
        """Metadata only. No weight reads, catalog probes or path disclosure.

        A failed digest belongs to the shared bytes, not to one reference.
        Older libraries may have no explicit verification record. Keep the
        full content check in studio_import.install before every upload.
        """
        if checked is not None and checked["valid"] != 1:
            return "failed"
        try:
            current = plain(self.blob(row["sha"])).stat()
        except (OSError, ValueError, TypeError, RuntimeError):
            return "unavailable"
        if not stat.S_ISREG(current.st_mode) or current.st_nlink != 1 or current.st_size != row["size"]:
            return "unavailable"
        previous = self.verified.get(row["sha"])
        if previous is not None and stamp(current) != previous:
            return "changed"
        return None

    def gguf(self, ident, pin):
        with self.db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT note,sha,size FROM assets WHERE id=? AND sha=? AND format='GGUF' AND trash=0",
                             (ident,pin)).fetchone()
            require(row and 'Ollama' in row['note'], 'GGUF 不可用或发布方摘要不匹配')
            checked = db.execute("SELECT valid FROM verification WHERE sha=?", (pin,)).fetchone()
            if self.gguf_hold(row, checked):
                raise AssetUnavailable()
            return plain(self.blob(pin))

    def page(self, trash=False, offset=0, query=''):
        require(type(trash) is bool and type(offset) is int and offset>=0 and
                isinstance(query,str) and len(query)<=200, '筛选参数错误')
        # Take the job snapshot first. If registration completes while reading
        # the page, the client must still poll once to get the newly added rows.
        job = self.status()
        with self.db() as db:
            where = ' FROM assets a WHERE trash=?'
            args = (trash,)
            if query:
                # A match must stay within the filename, format or canonical hex digest.
                where += (' AND (instr(lower(name),lower(?2)) OR instr(lower(format),lower(?2))'
                          ' OR instr(sha,lower(?2)))')
                args += (query,)
            db.execute('BEGIN')
            total = db.execute('SELECT count(*)'+where,args).fetchone()[0]
            rows = db.execute('SELECT a.*, (SELECT count(*) FROM assets b WHERE b.sha=a.sha) refs'
                              +where+' ORDER BY created DESC,rowid DESC LIMIT 40 OFFSET ?', (*args,offset)) if offset < total else ()
            items = [dict(r) for r in rows]
            for r in items:
                r['versions'] = db.execute('SELECT count(DISTINCT sha) FROM assets WHERE name=? AND source=?',
                                           (r['name'],r['source'])).fetchone()[0]
                binding = db.execute('SELECT ready FROM image_bindings WHERE id=?',(r['id'],)).fetchone()
                role = db.execute('SELECT role FROM image_roles WHERE sha=?',(r['sha'],)).fetchone()
                r['binding'] = binding[0] if binding else None
                r['role'] = role[0] if role else None
                checked = db.execute('SELECT * FROM verification WHERE sha=?',(r['sha'],)).fetchone()
                r['verification'] = dict(checked) if checked else None
                if not trash and r['format']=='GGUF':
                    r['import_hold'] = self.gguf_hold(r, checked)
                r['missing'] = db.execute("""SELECT count(*) FROM dependencies d WHERE parent=? AND NOT EXISTS
                    (SELECT 1 FROM assets WHERE name=d.required AND source=? AND trash=0)""",
                    (r['id'],r['source'])).fetchone()[0]
            cleanup = db.execute('SELECT count(*) FROM cleanup').fetchone()[0]
            history = [dict(r) for r in db.execute("""
                SELECT action,state,started,done,failed,planned,added,duplicates,reused_bytes
                FROM operations o LEFT JOIN intake_progress p ON p.token=o.token
                ORDER BY o.rowid DESC LIMIT 10""")]
            size = db.execute('SELECT coalesce(sum(size),0) FROM (SELECT size FROM assets GROUP BY sha)').fetchone()[0]
        return dict(items=items,total=total,size=size,cleanup=cleanup,job=job,history=history)

    def preview(self,token,offset=0):
        with self.lock:
            require(self.job.get('state')=='ready' and token==self.job['token'], '选择已变化')
            require(type(offset) is int and 0<=offset<len(self.pending), '页码错误')
            return dict(count=len(self.pending), files=[
                dict(name=name,size=identity[2]) for _,name,identity in self.pending[offset:offset+40]])

    def _snapshot_locked(self):
        job = dict(self.job)
        if job.get('state') == 'busy' and self.stop.is_set():
            job['cancelling'] = True
        if job.get('state') == 'busy' and job.get('phase') in ('hash','copy','reuse','sync','register'):
            now = monotonic()
            elapsed = now - self.phase_start
            received = job['phase_bytes']
            remaining = job['phase_total'] - received
            # Report only this pass. Deduplication can require another complete read.
            if now - self.last_chunk >= 5:
                job['wait_seconds'] = int(now - self.last_chunk)
            elif elapsed >= 1 and 0 < received and remaining > 0:
                job['bytes_per_second'] = max(1, int(received / elapsed))
                job['eta_seconds'] = math.ceil(remaining * elapsed / received)
        return job

    def status(self):
        with self.lock:
            return self._snapshot_locked()

    def _phase(self, phase, size=0):
        with self.lock:
            self.phase_start = self.last_chunk = monotonic()
            self.job.update(phase=phase, phase_bytes=0, phase_total=size)

    def cancel(self, token):
        with self.lock:
            require(self.job.get('token') == token, '任务已改变')
            if self.job.pop('retry_count',None):
                self.retry_batch = None
                return
            self.stop.set()
            if self.job['state']=='ready':
                self.pending = []
                self.job = dict(state='cancelled')

    def start(self, action, token='', source='', license='', ident='', confirm=''):
        with self.lock:
            return self._start_locked(action,token,source,license,ident,confirm)

    def _start_locked(self, action, token='', source='', license='', ident='', confirm='', *, operation=None):
        require(action in ('files','folder','retry','import','trash','restore','purge','verify','cleanup','detect','deploy','detach'), '操作错误')
        require(self.job.get('state')!='busy', '已有资产任务')
        if action=='retry':
            require(self.retry_batch and token == self.job['token'], '重试清单已变化，请重新选择')
            pending, original_source, original_license = self.retry_batch
            # Keep picker paths and original identity stamps in memory only. A new
            # review token, then an explicit import, are required before any read.
            self.job = dict(state='ready', action='retry', token=uuid4().hex,
                            source=original_source, license=original_license, **self._summary(pending))
            self.pending = pending
            self.retry_batch = None
            return dict(self.job)
        if action=='import':
            require(self.job.get('state')=='ready' and token==self.job['token'], '请重新选择')
            require(all(isinstance(x,str) and len(x)<=256 for x in (source,license)), '登记信息过长')
        else:
            require(not self.pending, '请先导入或取消所选文件')
        if action=='purge':
            require(ident and confirm==ident, '需要确认永久删除')
        if action in ('trash','restore','verify','purge','detect','deploy','detach'):
            ids = ident if isinstance(ident,list) else [ident]
            require(1<=len(ids)<=40 and all(isinstance(i,str) and re.fullmatch('[0-9a-f]{32}',i)
                    for i in ids) and len(set(ids))==len(ids),'选择无效')
            ident = ids
        selection = action == 'import' and self.job.get('action') in ('files','folder','retry')
        self.retry_batch = None
        self.stop.clear()
        self.job = dict(state='busy',token=operation or uuid4().hex,action=action,done=0,errors=[],failed=0,
                        skipped=0,bytes=0,total=0,added=0,duplicates=0,
                        staged_bytes=0,reused_bytes=0,phase='')
        if action=='import':
            self.job.update(count=len(self.pending), total=sum(item[2][2] for item in self.pending))
        Thread(target=self.run,args=(action,source,license,ident,selection),daemon=True).start()
        return dict(self.job)

    def start_verified_upload(self,path,name,identity,source,license,expected_sha,*,prepare=None):
        """Trusted in-process intake adapter (not a browser-callable path API).

        Caller must have already checked a generated staged file and the
        publisher digest. Uses the same original copy/dedup/parser/ledger.
        """
        with self.lock:
            require(not self.pending and self.job.get('state')!='busy','已有本机资产操作')
            require(plain(path).is_file() and stamp(path.stat())==identity,'上传文件已变更')
            require(all(isinstance(x,str) and 0<len(x)<=256 for x in (name,source,license)), '登记信息无效')
            token=uuid4().hex
            require(isinstance(expected_sha,str) and re.fullmatch('[a-f0-9]{64}',expected_sha),'上传摘要无效')
            # Persist the role and operation together before the worker can
            # register anything. Never expose this hook to a picker request.
            operation=uuid4().hex
            if prepare is not None:
                prepare(operation)
            self.pending=[(path,name,identity,expected_sha)]
            self.job=dict(state='ready',token=token)
            try:return self._start_locked('import',token,source,license,operation=operation)
            except Exception:
                self.pending=[];self.job=dict(state='failed');raise

    def check(self):
        if self.stop.is_set():
            raise InterruptedError

    def run(self, action, source, license, ident, selection=False):
        job = self.job
        failed_items = []
        state = 'done'
        recorded = False
        try:
            with self.db() as db:
                self.sweep(db)
                db.execute("INSERT INTO operations(token,action,state) VALUES(?,?,'busy')",(job['token'],action))
                if action=='import':
                    db.execute("INSERT INTO intake_progress(token,planned) VALUES(?,?)",(job['token'],job['count']))
            recorded = True
            if action in ('files','folder'):
                self.scan(action=='folder')
                state = 'ready' if self.pending else 'empty'
            elif action=='import':
                for item in self.pending:
                    path,name,identity,*pins=item
                    self.check()
                    job.update(current=name, phase='')
                    registered = job['added'] + job['duplicates']
                    try:
                        self.ingest(path,name,identity,source.strip(),license.strip(),*pins)
                    except InterruptedError:
                        raise
                    except (OSError,ValueError,sqlite3.Error) as exc:
                        self.error(name,exc)
                        if registered == job['added'] + job['duplicates']:
                            failed_items.append(item)
                    job['done'] += 1
                if job['failed']:
                    state = 'partial' if job['added'] or job['duplicates'] else 'failed'
            elif action!='cleanup':
                for item in ident:
                    self.check()
                    try:
                        self.change(action,item)
                        job['done'] += 1
                    except InterruptedError:
                        raise
                    except (OSError,ValueError,sqlite3.Error) as exc:
                        self.error(item[:8],exc)
                if job['failed']:
                    state = 'partial' if job['done'] else 'failed'
        except InterruptedError:
            state = 'cancelled'
        except Exception as exc:
            self.error('操作',exc)
            state = 'failed'
        finally:
            with self.lock:
                # Remote pinned uploads have their own recovery receipts. Never
                # turn them into a desktop-picker selection or discard their pin.
                if selection and state in ('failed','partial','cancelled'):
                    remaining = failed_items + self.pending[job['done']:]
                    if remaining:
                        self.retry_batch = (remaining, source, license)
                        job['retry_count'] = len(remaining)
                if state!='ready' or self.stop.is_set():
                    self.pending = []
                    if state=='ready':
                        state = 'cancelled'
                if recorded:
                    try:
                        with self.db() as db:
                            db.execute("UPDATE operations SET state=?,done=?,failed=? WHERE token=?",
                                       (state,job['done'],job['failed'],job['token']))
                    except (OSError,ValueError,sqlite3.Error) as exc:
                        self.error('写入日志失败',exc)
                        state = 'failed'
                job['state'] = state

    def error(self, name, exc):
        self.job['failed'] += 1
        if len(self.job['errors'])<20:
            message = str(exc) if type(exc) is ValueError else type(exc).__name__
            self.job['errors'] = self.job['errors']+[name+' · '+message]

    def scan(self, folder):
        paths = pick(folder)
        job = self.job
        def visit(p, base):
            self.check()
            require(p.is_absolute() and not str(p).startswith(('//',chr(92)*2)), '仅支持本地路径')
            try:
                plain(p)
                if p==self.root.parent or self.root.parent in p.parents:
                    raise ValueError('不接受内部目录')
                if folder and p.is_dir():
                    for child in p.iterdir():
                        visit(child,base)
                    return
                if not p.is_file() or (folder and p.suffix.lower() not in EXT):
                    job['skipped'] += 1
                    return
                identity = stamp(p.stat())
                name = p.relative_to(base).as_posix()
                name.encode()
            except InterruptedError:
                raise
            except (OSError,ValueError) as exc:
                self.error(p.name.encode(errors='replace').decode(),exc)
                return
            require(len(self.pending)<LIMIT, '单批上限 10000，请缩小目录')
            self.pending.append((p,name,identity))
            job['total'] += identity[2]
            job['count'] = len(self.pending)
        for p in paths:
            visit(p,p.parent)
        job.update(self._summary(self.pending))

    def _summary(self, pending):
        usage = shutil.disk_usage(self.root)
        return dict(count=len(pending), total=sum(item[2][2] for item in pending),
                    space=usage.free, new_copy_budget=max(0, usage.free - reserve_bytes(usage.total)),
                    preview=[name for _,name,_ in pending[:10]])

    def require_space(self, remaining, *, metadata_only=False):
        usage = shutil.disk_usage(self.root)
        reserve = METADATA_RESERVE if metadata_only else reserve_bytes(usage.total)
        require(usage.free >= remaining + reserve, '资产库空间不足（保留安全余量，不自动删除）')

    def transfer(self, path, identity, target=None, count=True):
        h = hashlib.sha256()
        transferred = 0
        # Windows may report distinct change times via the path and the handle.
        require(stamp(plain(path).stat())==identity, '文件已改变')
        with path.open('rb') as f:
            opened = os.fstat(f.fileno())
            require(os.path.samestat(opened,plain(path).stat()) and opened.st_size==identity[2],
                    '文件标识已改变')
            while data := f.read(CHUNK):
                self.check()
                h.update(data)
                if target:
                    if transferred % CHECK_SPACE_EVERY == 0:
                        self.require_space(identity[2] - transferred)
                    if os.name == 'posix' and len(data) == CHUNK and data == ZERO_BLOCK:
                        target.seek(len(data), os.SEEK_CUR)
                    else:
                        target.write(data)
                    self.job["staged_bytes"] += len(data)
                transferred += len(data)
                if self.job.get('phase') in ('hash','copy','reuse'):
                    with self.lock:
                        self.job['phase_bytes'] = transferred
                        self.last_chunk = monotonic()
                if count:
                    self.job["bytes"] += len(data)
            require(transferred == identity[2], '文件长度已改变')
            if target:
                target.truncate()
            require(stamp(os.fstat(f.fileno()))==stamp(opened) and identity==stamp(plain(path).stat()), '读取期间文件变化')
        return h.hexdigest()

    def ingest(self,path,name,identity,source,license,expected_sha=None):
        committed = False
        temp = self.root/'copy.part'
        reuse = None
        prehash = None
        try:
            # Only spend the extra read when an existing size is a dedup candidate.
            with self.db() as db:
                candidate = db.execute('SELECT 1 FROM assets WHERE size=? LIMIT 1', (identity[2],)).fetchone()
            if candidate:
                self._phase('hash', identity[2])
                prehash = self.transfer(path,identity,None,False)
                dest = self.blob(prehash)
                if os.path.lexists(dest):
                    require(plain(dest).is_file() and dest.stat().st_nlink==1, '对象类型异常')
                    reuse = stamp(dest.stat())
                    require(reuse[2]==identity[2], '已有副本损坏')
                    self._phase('reuse', reuse[2])
                    require(self.transfer(dest,reuse,None,False)==prehash, '已有副本损坏')
                    self.require_space(0, metadata_only=True)
            if reuse is not None:
                sha, inspected = prehash, dest
                self.job['bytes'] += identity[2]
            else:
                self._phase('copy', identity[2])
                self.require_space(identity[2])
                with temp.open('xb') as out:
                    sha = self.transfer(path,identity,out)
                    require(prehash is None or prehash==sha, '文件内容已改变')
                    self._phase('sync')
                    out.flush()
                    os.fsync(out.fileno())
                self.require_space(0)
                inspected = temp
            require(expected_sha is None or sha==expected_sha,'上传内容与发布方摘要不一致')
            self._phase('register')
            roles = []
            fmt,note = inspect_model(inspected,name,sha,roles)
            shards = []
            if name.lower().endswith('.index.json') and identity[2] <= 4 << 20:
                try:
                    weights = json.loads(inspected.read_bytes(),object_pairs_hook=unique)['weight_map']
                    require(isinstance(weights,dict) and weights, '索引异常')
                    for child in set(weights.values()):
                        require(isinstance(child,str) and child not in ('','.','..') and
                                not any(c in child for c in ('/',chr(92),':',chr(0))) and
                                len(child.encode())<=512, '不支持子路径')
                        shards.append((Path(name).parent/child).as_posix())
                    fmt,note = 'HF Index', f'分片索引 · {len(shards)} 个依赖，仅核对同来源文件名'
                except (ValueError,TypeError,KeyError,RecursionError):
                    shards = []
                    note = '未识别分片清单，仅登记'
            dest = self.blob(sha)
            self.check()
            with self.db() as db:
                existing = db.execute('SELECT id,trash FROM assets WHERE name=? AND sha=? AND source=? AND license=?',
                                      (name,sha,source,license)).fetchone()
                require(not existing or not existing['trash'], '同一资产在回收站，请先恢复')
                self.check()
                if reuse is not None:
                    require(plain(dest).is_file() and dest.stat().st_nlink==1 and
                            stamp(dest.stat())==reuse and stamp(plain(path).stat())==identity,
                            '复用期间文件已改变')
                elif os.path.lexists(dest):
                    require(plain(dest).is_file() and dest.stat().st_nlink==1, '对象类型异常')
                    current = stamp(dest.stat())
                    require(current[2]==identity[2], '已有副本损坏')
                    self._phase('reuse', current[2])
                    require(self.transfer(dest,current,None,False)==sha, '已有副本损坏')
                    self._phase('register')
                else:
                    db.execute('INSERT INTO cleanup VALUES(?)',(sha,))
                    db.commit()
                    temp.replace(dest)
                    syncdir(self.root)
                self.verified[sha] = stamp(dest.stat())
                ident = uuid4().hex
                row = db.execute('INSERT OR IGNORE INTO assets(id,name,sha,size,format,note,source,license) '
                                 'VALUES(?,?,?,?,?,?,?,?)',
                                 (ident,name,sha,identity[2],fmt,note,source,license))
                if fmt=='SafeTensors':
                    db.execute("INSERT OR REPLACE INTO image_roles VALUES(?,?)",(sha,roles[0] if roles else 'other'))
                if row.rowcount:
                    db.executemany('INSERT INTO dependencies VALUES(?,?)',[(ident,x) for x in shards])
                # Record only committed registrations, even on an abrupt exit
                # before the in-memory counters and operation summary advance.
                require(row.rowcount or existing, '登记编号冲突')
                asset_id = ident if row.rowcount else existing['id']
                saved = db.execute("""UPDATE intake_progress SET added=added+?,
                    duplicates=duplicates+?,reused_bytes=reused_bytes+?,uploaded_asset=?
                    WHERE token=? AND added+duplicates<planned""",
                    (row.rowcount,1-row.rowcount,identity[2] if reuse is not None else 0,
                     asset_id if expected_sha is not None else None,self.job['token']))
                require(saved.rowcount==1, '登记进度未保存')
                db.execute('DELETE FROM cleanup WHERE sha=?',(sha,))
            committed = True
            if reuse is not None:
                self.job['reused_bytes'] += identity[2]
            self.job['added' if row.rowcount else 'duplicates'] += 1
        finally:
            temp.unlink(missing_ok=True)
            if not committed:
                with self.db() as db:
                    self.sweep(db)

    def change(self,action,ident):
        with self.db() as db:
            row = db.execute('SELECT * FROM assets WHERE id=?',(ident,)).fetchone()
            require(row is not None, '记录不存在')
            self.check()
            if action=='detach':
                return xl.detach(self,db,row)
            if action in ('detect','deploy'):
                require(row['format']=='SafeTensors' and not row['trash'],'请选择在库 SafeTensors')
                roles = []
                fmt,note = inspect_model(plain(self.blob(row['sha'])),row['name'],row['sha'],roles)
                require(fmt=='SafeTensors','无法确认权重结构')
                role = roles[0] if roles else 'other'
                db.execute('INSERT OR REPLACE INTO image_roles VALUES(?,?)',(row['sha'],role))
                db.execute('UPDATE assets SET note=? WHERE id=?',(note,ident))
                if action=='deploy':
                    return xl.deploy(self,db,row,role)
                return
            if action in ('purge','trash'):
                require(not db.execute('SELECT 1 FROM image_bindings WHERE id=?',(ident,)).fetchone(),
                        '请先移除 ComfyUI 部署，再删除资产')
            if action in ('purge','trash') and self.studio:
                with self.studio.transaction() as studio:
                    self.update_reference(db,action,ident,row,studio)
                return
            self.update_reference(db,action,ident,row,None)

    def update_reference(self, db, action, ident, row, studio):
        path = self.blob(row['sha'])
        if studio:
            for task in studio.execute("SELECT spec FROM tasks WHERE state IN ('queued','running','unknown')"):
                spec = json.loads(task['spec'])
                require(spec.get('pin')!=row['sha'] and
                        not (spec.get('kind')=='comfy' and (row['sha'] in FILES.values() or
                             (spec.get('model',{}).get('lora') or {}).get('digest')==row['sha'])),
                        '存在排队、运行或待核实的相关任务')
        if action in ('purge','trash'):
            require(not db.execute("""SELECT 1 FROM dependencies d JOIN assets p ON d.parent=p.id
                WHERE d.required=? AND p.source=? AND p.trash=0 AND p.id<>? LIMIT 1""",
                (row['name'],row['source'],ident)).fetchone(), '在库分片索引仍引用此文件，请先移除索引')
        if action=='purge':
            require(row['trash'], '请先移入回收站')
            db.execute('INSERT INTO tombstones(id,operation) VALUES(?,?)',(ident,self.job['token']))
            db.execute('DELETE FROM dependencies WHERE parent=?',(ident,))
            db.execute('DELETE FROM assets WHERE id=?',(ident,))
            db.execute('INSERT INTO cleanup VALUES(?)',(row['sha'],))
            db.commit()
            self.sweep(db)
        elif action=='trash':
            db.execute('UPDATE assets SET trash=1 WHERE id=?',(ident,))
            db.commit()
        else:
            info = plain(path).stat()
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, '副本缺失或存在异常链接')
            self.job.update(total=row['size'],bytes=0,current=row['name'])
            identity = stamp(info)
            valid = self.transfer(path,identity)==row['sha'] and info.st_size == row['size']
            db.execute('INSERT OR REPLACE INTO verification(sha,valid) VALUES(?,?)',(row['sha'],valid))
            db.commit()
            require(valid, '副本损坏，未恢复')
            self.verified[row['sha']] = identity
            if action=='restore':
                db.execute('UPDATE assets SET trash=0 WHERE id=?',(ident,))
