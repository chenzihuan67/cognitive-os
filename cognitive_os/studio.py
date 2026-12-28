"""Owner-only bounded project copies. No vault writes, automatic retries or learning."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import uuid

from . import studio_tools as tools, studio_import, studio_xl as xl
from .owner_control import read_policy
from .private_state import state_database
from .queue import now
from .studio_tools import digest, require
from .vault_candidate import plain

SCHEMA = """
CREATE TABLE projects(id TEXT PRIMARY KEY, title TEXT NOT NULL, closed INTEGER DEFAULT 0);
CREATE TABLE tasks(
 id TEXT PRIMARY KEY, project TEXT REFERENCES projects(id), fingerprint TEXT NOT NULL,
 spec TEXT NOT NULL, input BLOB, lane TEXT NOT NULL, state TEXT NOT NULL,
 revoked INTEGER DEFAULT 0, output BLOB, hash TEXT, created TEXT NOT NULL);
CREATE UNIQUE INDEX occupied ON tasks(lane) WHERE state IN ('running','unknown');
CREATE TABLE events(seq INTEGER PRIMARY KEY, task TEXT REFERENCES tasks(id),
 stamp TEXT NOT NULL, action TEXT NOT NULL, note TEXT);
CREATE INDEX task_history ON events(task,action);
PRAGMA user_version=1;
"""


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def record(db, task, action, note=None):
    db.execute("INSERT INTO events(task,stamp,action,note) VALUES(?,?,?,?)", (task,now(),action,note))


def fetch(db, ident):
    task = db.execute("SELECT * FROM tasks WHERE id=?", (ident,)).fetchone()
    require(task, "任务不存在")
    return task


def check(task):
    spec = json.loads(task["spec"])
    require(digest(task["spec"].encode()) == task["fingerprint"] and
            spec["project"] == task["project"] and spec["request"] == task["id"] and
            spec["lane"] == task["lane"], "任务登记受损")
    require(spec["adapter"] == 1 and spec["kind"] in tools.SUFFIX and
            task["state"] in ("queued","running","unknown","failed","review","cancelled","accepted","abandoned"),
            "任务状态或适配器版本不支持")
    if task["input"] is not None:
        require(digest(task["input"]) == spec["input_hash"], "输入摘要不符")
    if task["state"] in ("review","accepted"):
        require(task["output"] and digest(task["output"]) == task["hash"], "成果摘要不符")
    return spec


class Studio:
    def __init__(self, instance, *, owner_reviews=False):
        require(type(owner_reviews) is bool, "复核开关必须为布尔值")
        self._owner_desk = None
        if owner_reviews:
            # Only a trusted local host can opt in. No new RPC or persisted grants.
            from project_lab.owner_console import ProjectDesk
            self._owner_desk = ProjectDesk(self)
        self.root = plain(Path(instance).absolute()).parent
        self.path = state_database(instance, "studio.sqlite3")
        plain(self.path.parent)
        if self.path.exists():
            plain(self.path)
            require(self.path.stat().st_nlink == 1 and self.path.stat().st_size > 0, "拒绝空库或硬链接")
        with closing(sqlite3.connect(self.path)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not version:
                require(not db.execute("SELECT 1 FROM sqlite_master").fetchone(), "未知工作台格式")
                db.executescript("BEGIN IMMEDIATE;"+SCHEMA+"COMMIT;")
            require(version in (0,1), "不支持此工作台版本")
            require(db.execute("PRAGMA quick_check").fetchone() == ("ok",) and
                    not db.execute("PRAGMA foreign_key_check").fetchone(), "数据库损坏")
            db.row_factory = sqlite3.Row
            require(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='occupied'").fetchone(),
                    "缺少资源互斥索引")
            for task in db.execute("SELECT * FROM tasks"):
                check(task)
                require(db.execute("SELECT 1 FROM events WHERE task=? AND action='queued' AND note=?",
                                   (task["id"],task["fingerprint"])).fetchone(), "缺少授权回执")
                if task["state"] in ("review","accepted"):
                    require(db.execute("SELECT 1 FROM events WHERE task=? AND action=? AND note=?",
                              (task["id"],"accept" if task["state"]=="accepted" else "review",task["hash"])).fetchone(),
                            "成果回执不一致")

    @contextmanager
    def transaction(self, write=True):
        plain(self.path)
        require(self.path.stat().st_nlink == 1, "数据库存在硬链接")
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def policy(self, kind, name):
        policy = read_policy(self.root)
        if kind in ("text","load","embedding") and policy is not None:
            require(name in policy["executors"], "owner.toml 未授权该执行模型")
        return policy["revision"] if policy else None

    def select_owner_review(self, project, owner, grant):
        """Bind one local, single-use review to an open Studio project."""
        require(self._owner_desk is not None, "未启用本地所有者复核")
        return self._owner_desk.select(project, owner, grant)

    def cancel_owner_review(self):
        """Invalidate the selection without closing the project or its other tasks."""
        if self._owner_desk is not None:
            self._owner_desk.close()

    def project(self, title):
        require(0 < len(title.strip()) <= 80, "请输入项目名称")
        ident = uuid.uuid4().hex
        with self.transaction() as db:
            db.execute("INSERT INTO projects(id,title) VALUES(?,?)", (ident,title.strip()))
        return ident

    def submit(self, project, request, kind, raw, name="", minimum=0, source="", license_note="", pin="", asset="",
               lora="", lora_pin="", strength=1, negative=""):
        require(re.fullmatch("[0-9a-f]{32}",request) and kind in tools.SUFFIX, "任务参数错误")
        require(isinstance(raw, bytes) and len(raw) <= 8<<20, "输入上限 8 MiB")
        require(all(isinstance(v,str) and len(v)<=1024 for v in (name,source,license_note,pin)), "登记字段过长")
        if kind in ("text","image","comfy"):
            require(len(raw) <= 65536 and raw.decode().strip(), "请输入不超过 64 KiB 的文本")
        if kind in ("load","unload","import","embedding"):
            require(not raw, "驻留操作不接收内容")
        if kind == "import":
            require(source.strip() and license_note.strip() and re.fullmatch("[0-9a-f]{64}",pin),
                    "请输入已核对的来源、许可和 64 位小写 SHA-256")
            name = "studio-"+request+":latest"
        is_xl = kind=="comfy" and name!=tools.comfy.NAME
        if is_xl:
            require(isinstance(negative,str) and len(negative.encode())<=16384, "负面提示词过长")
            require(isinstance(lora,str) and isinstance(lora_pin,str) and
                    type(strength) in (int,float) and 0 < strength <= 2,"LoRA 参数异常")
            raw = canonical(dict(positive=raw.decode(),negative=negative)).encode()
        else:
            require(not lora and not lora_pin and not negative and strength==1,"此流程不支持 SDXL 参数")
        gpu = kind in tools.GPU
        spec = dict(project=project,request=request,kind=kind,input_hash=digest(raw),name=name,
                    owner=self.policy(kind,name), source=source,license_note=license_note,
                    minimum=minimum,lane="gpu" if gpu or kind=="import" else "cpu", adapter=1,pin=pin)
        if asset:
            require(kind=="import" and isinstance(asset,str) and re.fullmatch("[a-f0-9]{32}",asset),
                    "资产编号不正确")
            spec["asset"] = asset
        if gpu:
            require(type(minimum) is int and (minimum > 0 or kind == "unload"), "请设置最低空闲显存 MiB")
            require(kind == "unload" or (source.strip() and license_note.strip()), "请先核实来源和许可")
            if is_xl:
                spec["model"] = xl.profile(self.assets,name,lora)
                require((spec["model"]["lora"] or {}).get("digest","")==lora_pin,"LoRA 摘要变化")
                spec["strength"] = strength
            else:
                spec["model"] = tools.describe(kind,name)
            require(pin and spec["model"]["digest"] == pin, "模型摘要变化，请重新核实")
        if kind == "comfy":
            spec["seed"] = int(request[:13],16)
        if kind == "text":
            spec["max_tokens"] = 4096
            if name.split(":")[0] == "qwen3.5" or name=="cos-qwen3-4b-7485fe6f:latest":
                spec["think"] = False
        if kind == "video":
            spec["binary"] = digest(Path(tools.ffmpeg()).read_bytes())
        data = canonical(spec)
        fingerprint = digest(data.encode())
        with self.transaction() as db:
            if is_xl:
                with self.assets.db() as library:
                    xl.bound(library,spec["model"])
            if asset:
                self.assets.gguf(asset,pin)
            previous = db.execute("SELECT fingerprint FROM tasks WHERE id=?", (request,)).fetchone()
            if previous:
                require(previous[0] == fingerprint, "重复编号内容冲突")
                return request
            require(db.execute("SELECT 1 FROM projects WHERE id=? AND closed=0",(project,)).fetchone(),
                    "项目不存在或已关闭")
            db.execute("""INSERT INTO tasks(id,project,fingerprint,spec,input,lane,state,created)
                       VALUES(?,?,?,?,?,?,'queued',?)""", (request,project,fingerprint,data,raw,spec["lane"],now()))
            record(db,request,"queued",fingerprint)
        return request

    def run(self, ident):
        with self.transaction(False) as db:
            task = fetch(db,ident)
            require(task["state"] == "queued", "只能执行待运行任务")
            spec = check(task)
        is_xl = spec.get("model",{}).get("workflow")==xl.WORKFLOW
        if is_xl:
            def current_xl():
                return xl.profile(self.assets,spec["name"],(spec["model"]["lora"] or {}).get("name",""))
            tools.preflight(spec,current_xl())
        else:
            tools.preflight(spec)
        with self.transaction() as db:
            current = fetch(db,ident)
            require(current["state"] == "queued" and check(current) == spec and
                    current["input"] is not None and not current["revoked"], "授权或输入变化")
            require(self.policy(spec["kind"],spec["name"]) == spec["owner"], "所有者策略变化")
            require(not db.execute("SELECT 1 FROM tasks WHERE lane=? AND state IN ('running','unknown')",
                                   (spec["lane"],)).fetchone(), "通道正在执行或等待停机核实")
            db.execute("UPDATE tasks SET state='running' WHERE id=?",(ident,))
            record(db,ident,"running")
        sent = False
        try:
            def authorized():
                nonlocal sent
                with self.transaction(False) as db:
                    row = fetch(db,ident)
                    require(row["state"] == "running" and not row["revoked"] and
                            self.policy(spec["kind"],spec["name"]) == spec["owner"], "授权已变化")
                sent = True
            if spec["kind"] == "comfy":
                def track(uid,graph_sha256):
                    with self.transaction() as db:
                        record(db,ident,"comfy_prompt",uid)
                        record(db,ident,"comfy_workflow_sha256",graph_sha256)
                authorized()
                output=tools.comfy.generate(spec,task["input"],track)
                require(tools.png_size(output)==(1024,1024),"图片尺寸不符")
                require((current_xl() if is_xl else tools.comfy.profile())==spec["model"],"执行后模型或引擎变化")
            elif spec["kind"] == "import":
                if spec.get("asset"):
                    path = self.assets.gguf(spec["asset"],spec["pin"])
                    output = studio_import.install(spec,authorized,path)
                else:
                    output = studio_import.install(spec,authorized)
            else:
                authorized()
                output = tools.execute(spec,task["input"])
            require(isinstance(output,bytes) and 0 < len(output) <= tools.LIMIT, "成果为空或超限")
            checksum = digest(output)
            with self.transaction() as db:
                current = fetch(db,ident)
                require(current["state"] == "running" and check(current) == spec, "任务状态变化")
                if current["revoked"] or self.policy(spec["kind"],spec["name"]) != spec["owner"]:
                    db.execute("UPDATE tasks SET state='cancelled',revoked=1 WHERE id=?",(ident,))
                    record(db,ident,"discarded")
                else:
                    db.execute("UPDATE tasks SET state='review',output=?,hash=? WHERE id=?",
                               (output,checksum,ident))
                    record(db,ident,"review",checksum)
        except Exception as exc:
            ended = spec["kind"] == "text" and isinstance(exc,tools.FinishedTextError)
            ended = ended or (spec["kind"]=="comfy" and isinstance(exc,tools.comfy.EngineFailed))
            state = "unknown" if sent and spec["lane"] == "gpu" and not ended else "failed"
            with self.transaction() as db:
                db.execute("UPDATE tasks SET state=? WHERE id=? AND state='running'",(state,ident))
                record(db,ident,state,str(exc) if ended else type(exc).__name__)
            raise

    def recover(self):
        # Called only after acquiring the exclusive server lock.
        with self.transaction() as db:
            for row in db.execute("SELECT id FROM tasks WHERE state='running'").fetchall():
                db.execute("UPDATE tasks SET state='unknown' WHERE id=?",tuple(row))
                record(db,row[0],"unknown","interrupted")

    def decide(self, ident, action, note="", *, guard=None):
        require(guard is None or action == "accept", "guard is acceptance-only")
        with self.transaction() as db:
            task = fetch(db,ident)
            state = task["state"]
            if action == "accept":
                require(state == "review" and not task["revoked"] and note == task["hash"],"请核对成果摘要")
                check(task)
                # Optional trusted owner verifier shares the acceptance transaction.
                if guard is not None:
                    guard(db)
                db.execute("UPDATE tasks SET state='accepted' WHERE id=?",(ident,))
            elif action == "revoke":
                require(state in ("queued","running","unknown","review"),"不可撤销此任务")
                db.execute("""UPDATE tasks SET revoked=1,output=NULL,
                    state=CASE WHEN state IN ('running','unknown') THEN state ELSE 'cancelled' END
                    WHERE id=?""",(ident,))
            elif action == "stopped":
                require(state == "unknown" and 8 <= len(note.strip()) <= 500, "请记录已独立确认停止的依据")
                db.execute("UPDATE tasks SET state='abandoned',revoked=1 WHERE id=?",(ident,))
            else:
                raise ValueError("无效操作")
            record(db,ident,action,note)

    def close_project(self, project, *, guard=None):
        with self.transaction() as db:
            if guard is not None: guard(db)
            require(not db.execute("""SELECT 1 FROM tasks WHERE project=? AND
                  state IN ('running','unknown','queued','review')""",(project,)).fetchone(),"请先处理在途和待验任务")
            require(db.execute("UPDATE projects SET closed=1 WHERE id=? AND closed=0",(project,)).rowcount,"项目已关闭")
            db.execute("UPDATE tasks SET input=NULL WHERE project=?",(project,))
            for row in db.execute("SELECT id FROM tasks WHERE project=?",(project,)):
                record(db,row[0],"closed")

    def draft(self, ident, project):
        """Owner reads an existing input. This never grants execution or replays a job."""
        with self.transaction(False) as db:
            task = fetch(db,ident)
            require(task["project"] == project and task["state"] in ("failed","abandoned")
                    and task["input"] is not None, "任务不可恢复为草稿")
            spec = check(task)
            require(spec["kind"] == "text" and self.policy("text",spec["name"]) == spec["owner"],
                    "授权已变更或非文本任务")
            return task["input"].decode()

    def result(self, ident, preview=False):
        with self.transaction(False) as db:
            task = fetch(db,ident)
            require(task["state"] == "accepted" or (preview and task["state"] == "review"),"成果未放行")
            require(db.execute("SELECT 1 FROM events WHERE task=? AND action=? AND note=?",
                               (ident,"accept" if task["state"]=="accepted" else "review",task["hash"])).fetchone(),
                    "成果回执不一致")
            return tools.SUFFIX[check(task)["kind"]],task["output"]

    def snapshot(self):
        with self.transaction(False) as db:
            return {key:[dict(r) for r in db.execute(sql)] for key,sql in (
                ("projects","SELECT * FROM projects ORDER BY rowid DESC"),
                ("tasks","""SELECT id,project,state,created,revoked,hash,spec,
                    (SELECT note FROM events WHERE task=tasks.id AND action=\'comfy_prompt\' ORDER BY seq DESC LIMIT 1) AS comfy_prompt_id,
                    (SELECT note FROM events WHERE task=tasks.id AND action=\'comfy_workflow_sha256\' ORDER BY seq DESC LIMIT 1) AS comfy_workflow_sha256
                    FROM tasks ORDER BY rowid DESC"""),
                ("events","SELECT * FROM events ORDER BY seq DESC LIMIT 100"))}
