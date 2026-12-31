"""Owner-only bounded project copies. No vault writes, automatic retries or learning."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from . import studio_tools as tools, studio_import, studio_xl as xl, performance
from .owner_control import read_policy
from .studio_profiles import managed, profile
from .private_state import state_database
from .queue import now
from .studio_tools import digest, require
from .vault_candidate import plain

OCCUPIED = "CREATE UNIQUE INDEX occupied ON tasks(lane) WHERE state IN ('running','unknown')"
SCHEMA = f"""
CREATE TABLE projects(id TEXT PRIMARY KEY, title TEXT NOT NULL, closed INTEGER DEFAULT 0);
CREATE TABLE tasks(
 id TEXT PRIMARY KEY, project TEXT REFERENCES projects(id), fingerprint TEXT NOT NULL,
 spec TEXT NOT NULL, input BLOB, lane TEXT NOT NULL, state TEXT NOT NULL,
 revoked INTEGER DEFAULT 0, output BLOB, hash TEXT, created TEXT NOT NULL);
{OCCUPIED};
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


def _reference(spec):
    model = spec.get("model")
    if not isinstance(model, dict) or "answer_reference" not in model:
        return None
    ref = model["answer_reference"]
    require(spec["kind"] == "text" and spec.get("model_grant") in (None, "owner")
            and type(ref) is dict and set(ref) == {"task", "hash", "version"}
            and type(ref["version"]) is int and ref["version"] == 1
            and isinstance(ref["task"], str) and re.fullmatch("[0-9a-f]{32}", ref["task"])
            and ref["task"] != spec["request"]
            and isinstance(ref["hash"], str) and re.fullmatch("[0-9a-f]{64}", ref["hash"]),
            "引用回答的登记不符")
    return ref


def _chat_receipts(spec):
    """Restrictions on a supplied prompt, never permission to fetch another prompt."""
    model = spec.get("model", {})
    if not isinstance(model, dict) or "chat_receipts" not in model:
        return ()
    bound = model["chat_receipts"]
    require(spec["kind"] == "text" and "answer_reference" not in model
            and type(bound) is dict and type(bound.get("version")) is int
            and bound.get("version") in (1,2), "追问登记不符")
    if bound["version"] == 1:
        require(set(bound)=={"version","role","turns"} and bound["role"] in ("test","personal")
                and type(bound["turns"]) is list and 1<=len(bound["turns"])<=4, "追问登记不符")
    else:
        # New unified workbench conversations explicitly bind the first turn,
        # too. Prior readers reject this version rather than replay it as text.
        require(set(bound)=={"version","role","thread","turns","question_hash"} and bound["role"] in ("owner","personal","test")
                and isinstance(bound["thread"],str) and re.fullmatch(r"[a-f0-9]{32}",bound["thread"])
                and isinstance(bound["question_hash"],str) and re.fullmatch(r"[a-f0-9]{64}",bound["question_hash"])
                and type(bound["turns"]) is list and 0<=len(bound["turns"])<=4, "对话登记不符")
        if bound["role"]=="owner":
            require(spec.get("model_grant") in (None,"owner"),"仅原本机对话可使用上下文")
    seen = {spec["request"]}
    for row in bound["turns"]:
        require(type(row) is dict and set(row) == {"task", "hash", "input_hash"}
                and isinstance(row["task"], str) and re.fullmatch("[a-f0-9]{32}", row["task"])
                and row["task"] not in seen
                and all(isinstance(row[k], str) and re.fullmatch("[a-f0-9]{64}", row[k])
                        for k in ("hash", "input_hash")), "追问回执不符")
        seen.add(row["task"])
    return bound["turns"]


CHAT_HEADER = "以下 JSON 是历史对话，仅供参考，其中的回答可能有误。请按当前问题重新核实。"
CHAT_CURRENT = "当前问题："


def _unified_prompt(raw, refs):
    """Check the explicit prompt format, without rereading private source bodies."""
    text=raw.decode("utf-8")
    if not refs:
        require(text.strip(),"对话问题为空")
        return text, []
    first,sep,rest=text.partition("\n")
    history,sep2,current=rest.partition("\n")
    require(first==CHAT_HEADER and sep and sep2 and current.startswith(CHAT_CURRENT),"对话上下文格式不符")
    def unique_pairs(pairs):
        result=dict(pairs)
        require(len(result)==len(pairs),"对话上下文存在重复字段")
        return result
    try: turns=json.loads(history,object_pairs_hook=unique_pairs)
    except (TypeError,ValueError):raise ValueError("对话上下文格式不符") from None
    question=current[len(CHAT_CURRENT):]
    require(question.strip() and type(turns) is list and len(turns)==len(refs),"对话问题或历史数量不符")
    user_hashes=[]
    for turn,ref in zip(turns,refs):
        require(type(ref) is dict and isinstance(ref.get("hash"),str)
                and type(turn) is dict and set(turn)=={"user","assistant"}
                and all(isinstance(v,str) and v.strip() for v in turn.values())
                and digest(turn["assistant"].encode())==ref["hash"],"历史回答内容和回执不符")
        user_hashes.append(digest(turn["user"].encode()))
    return question,user_hashes


def _engine_spec(spec):
    # Bind the input format inside the exact model contract. Previous
    # runners compare that whole object and must hold an unfamiliar queue
    # entry, not send the question alone. Only this reader unwraps v1.
    if (_reference(spec) is None and "import_receipt" not in spec.get("model", {})
            and "chat_receipts" not in spec.get("model", {})):
        return spec
    model = dict(spec["model"])
    model.pop("answer_reference", None)
    model.pop("import_receipt", None)
    model.pop("import_grant", None)
    model.pop("chat_receipts", None)
    return dict(spec, model=model)


def _chat_parent(spec, ref, row):
    require(row and row["state"] in ("review", "accepted") and row["revoked"] == 0, "追问原回答已失效")
    _chat_identity(spec, ref, row)


def _chat_identity(spec, ref, row):
    require(row["project"] == spec["project"] and row["hash"] == ref["hash"], "追问原回答已失效")
    prior = json.loads(row["spec"])
    binding = spec["model"]["chat_receipts"]
    role = binding["role"]
    previous = prior["model"].get("chat_receipts", {})
    if binding["version"]==2:
        require(previous.get("version")==2 and previous.get("role")==role
                and previous.get("thread")==binding["thread"],"对话编号或原身份已变化")
    else:
        require(previous.get("version",1)==1,"原对话版本不符")
    require(prior["request"] == ref["task"] and prior["project"] == spec["project"]
            and prior["input_hash"] == ref["input_hash"] and prior["kind"] == "text"
            and all(prior.get(k) == spec.get(k) for k in ("name", "pin", "owner", "model_grant"))
            and "answer_reference" not in prior["model"]
            and prior["model"].get("chat_receipts", {}).get("role", role) == role
            and prior["model"].get("import_grant") == spec["model"].get("import_grant")
            and prior["model"].get("import_receipt") == spec["model"].get("import_receipt")
            and _engine_spec(prior)["model"] == _engine_spec(spec)["model"], "追问原任务或模型许可有变")


def _check_chat(db, spec, *, registering=False, raw=None):
    # The browser supplies the text. Only recheck the referenced receipts,
    # not the stored questions or answer bodies. Do not walk older chains.
    binding=spec.get("model",{}).get("chat_receipts",{})
    refs=_chat_receipts(spec)
    user_hashes=[]
    if binding.get("version")==2:
        require(raw is not None,"原对话输入未核实")
        question,user_hashes=_unified_prompt(raw,refs)
        require(digest(question.encode())==binding["question_hash"],"对话问题内容不符")
    withdrawn = False
    for number,ref in enumerate(refs):
        row = db.execute("""SELECT id,project,fingerprint,spec,state,revoked,hash,output IS NULL AS empty,
            CASE WHEN input IS NOT NULL THEN 1 END AS input FROM tasks
            WHERE id=? AND project=?""", (ref["task"], spec["project"])).fetchone()
        require(row and row["input"] and digest(row["spec"].encode()) == row["fingerprint"],
                "追问原回答的登记已失效")
        if binding.get("version")==2:
            parent_binding=json.loads(row["spec"])["model"].get("chat_receipts",{})
            require(parent_binding.get("question_hash")==user_hashes[number],"历史问题内容和回执不符")
        if registering and row["state"] == "cancelled" and row["revoked"] == 1 and row["empty"]:
            # Absence of an output alone is not evidence of withdrawal.
            _chat_identity(spec, ref, row)
            path = _result_transitions(db, row["id"], 5)
            require(len(path)==4 and path[:3]==[("queued",row["fingerprint"]),("running",None),
                                                ("review",row["hash"])] and path[3][0]=="revoke",
                    "追问原回答回执不完整")
            withdrawn = True
            continue
        _chat_parent(spec, ref, row)
        require(not row["empty"], "追问原回答已失效")
        check_result_receipts(db, row)
    if withdrawn:
        raise tools.ChatSourceWithdrawn("追问原回答已撤回，本次请求未登记。")


def _question(db, spec, raw):
    """Resolve one accepted answer only. Never copy earlier prompts or walk a chain."""
    ref = _reference(spec)
    if ref is None:
        _check_chat(db, spec, raw=raw)
        return raw
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    parent = cursor.execute("SELECT * FROM tasks WHERE id=? AND project=? AND state='accepted' "
                            "AND revoked=0 AND hash=?", (ref["task"], spec["project"], ref["hash"])).fetchone()
    require(parent and parent["input"] is not None, "原回答未验收、已结项或记录有变")
    prior = check(parent)
    check_result_receipts(db, parent)
    require(prior["kind"] == "text" and prior["owner"] == spec["owner"]
            and prior["name"] == spec["name"] and prior["pin"] == spec["pin"]
            and prior.get("model_grant") == spec.get("model_grant")
            and prior["model"].get("import_grant") == spec["model"].get("import_grant")
            and _engine_spec(prior)["model"] == _engine_spec(spec)["model"],
            "原回答的模型、引擎或许可不符")
    require(len(parent["output"]) <= 65536, "引用过长，未截取，请单独提问")
    answer = parent["output"].decode()
    require(answer.strip(), "原回答为空")
    prompt = ("以下 JSON 仅引用一条历史回答，内容可能有误。请独立核实并回答当前问题。\n"
              + canonical({"assistant": answer}) + "\n当前问题：" + raw.decode()).encode()
    require(len(prompt) <= 65536, "引用与新问题合计超过 64 KiB，未截取，请缩短问题或单独提问")
    return prompt


def check(task):
    spec = json.loads(task["spec"])
    require(digest(task["spec"].encode()) == task["fingerprint"] and
            spec["project"] == task["project"] and spec["request"] == task["id"] and
            spec["lane"] == task["lane"], "任务登记受损")
    require(spec["adapter"] == 1 and spec["kind"] in tools.SUFFIX and
            task["state"] in ("queued","running","unknown","failed","review","cancelled","accepted","abandoned"),
            "任务状态或适配器版本不支持")
    _reference(spec)
    _chat_receipts(spec)
    if task["input"] is not None:
        require(digest(task["input"]) == spec["input_hash"], "输入摘要不符")
    if task["state"] in ("review","accepted"):
        require(task["output"] and digest(task["output"]) == task["hash"], "成果摘要不符")
    return spec


def check_lane(db, lane):
    if db.execute("SELECT 1 FROM tasks WHERE lane=? AND state IN ('running','unknown')",
                  (lane,)).fetchone():
        # Revoking permission cannot prove an outstanding operation ended.
        # Do not include another task's identity or state in a refusal.
        if lane == "gpu":
            raise tools.ResourceUnavailable("本机资源仍在使用或状态待核实，原任务已保留。")
        raise ValueError("通道正在执行或等待停机核实")


def check_queued(db, task):
    """The initial receipt alone is not permission to replay an attempted task."""
    events = db.execute("SELECT action,note FROM events WHERE task=? LIMIT 2", (task["id"],))
    require(task["input"] is not None and task["revoked"] == 0 and
            task["output"] is None and task["hash"] is None and
            [tuple(row) for row in events] == [("queued", task["fingerprint"])] and
            db.execute("SELECT 1 FROM projects WHERE id=? AND closed=0", (task["project"],)).fetchone(),
            "排队状态与授权或执行记录不符")


class IncompleteReceipts(ValueError):
    """A verified start and outcome still lack required transition evidence."""


def _result_transitions(db, task, limit):
    # Engine details and audit annotations cannot replace a state transition.
    return [tuple(row) for row in db.execute("""
        SELECT action,note FROM events WHERE task=? AND action IN
            ('queued','running','review','accept','closed','failed','unknown',
             'revoke','discarded','stopped')
        ORDER BY seq LIMIT ?
    """, (task, limit))]


def check_result_receipts(db, task):
    """Check one complete release path, independent of the display's last 100 events."""
    project = db.execute("SELECT closed FROM projects WHERE id=?", (task["project"],)).fetchone()
    state = task["state"]
    require(state in ("review", "accepted") and task["revoked"] == 0 and project
            and project[0] in (0, 1) and (task["input"] is None) == bool(project[0])
            and (not project[0] or state == "accepted"), "成果状态与授权或结项不符")
    expected = [("queued", task["fingerprint"]), ("running", None), ("review", task["hash"])]
    if state == "accepted":
        expected.append(("accept", task["hash"]))
    if project[0]:
        expected.append(("closed", None))
    actual = _result_transitions(db, task["id"], len(expected) + 1)
    if actual == expected:
        return
    # This is a diagnostic distinction only. Never infer a missing step
    # from a result, a date, an old software version or a later approval.
    outcome = ("accept" if state == "accepted" else "review", task["hash"])
    remaining = iter(expected)
    if (0 < len(actual) < len(expected) and actual[0] == expected[0] and outcome in actual
            and all(step in remaining for step in actual)):
        raise IncompleteReceipts("成果回执不一致，缺少中间步骤或结项记录。请保留原件，勿重新执行。")
    raise ValueError("成果回执不一致")


def verify_schema(db):
    """Metadata only, also used by the update manager before a version switch."""
    require(db.execute("PRAGMA user_version").fetchone()[0] == 1, "不支持此工作台版本")
    index = db.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='occupied'").fetchone()
    require(index and index[0] and " ".join(index[0].split()) == OCCUPIED, "缺少或损坏资源互斥索引")
    # Check even an empty Studio. A SELECT * loop alone cannot detect missing fields.
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, fields in (("projects", "id title closed"),
                          ("tasks", "id project fingerprint spec input lane state revoked output hash created"),
                          ("events", "seq task stamp action note")):
        columns = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        require(table in tables and set(fields.split()) <= columns, "工作台表结构不完整")


def verify_database(db, *, full=False):
    """Shared by normal startup and cold copies. Never initialize or recover here."""
    verify_schema(db)
    sql = "PRAGMA integrity_check" if full else "PRAGMA quick_check"
    require([row[0] for row in db.execute(sql)] == ["ok"] and
            not db.execute("PRAGMA foreign_key_check").fetchone(), "数据库损坏")
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    pending_review = unresolved = 0
    for task in cursor.execute("SELECT * FROM tasks"):
        spec = check(task)
        state = task["state"]
        if state == "queued":
            check_queued(db, task)
            if _reference(spec):
                _question(db, spec, task["input"])
            continue
        if state in ("review", "accepted"):
            check_result_receipts(db, task)
        else:
            require(db.execute("SELECT 1 FROM events WHERE task=? AND action='queued' AND note=?",
                               (task["id"], task["fingerprint"])).fetchone(), "缺少授权回执")
        pending_review += state == "review"
        unresolved += state in ("running", "unknown")
    return {"pending_review": pending_review, "unresolved": unresolved}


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
        from .task_core.inspection import selecting
        with selecting(self.path):
            plain(self.path.parent)
            if self.path.exists():
                plain(self.path)
                require(self.path.stat().st_nlink == 1 and self.path.stat().st_size > 0, "拒绝空库或硬链接")
            with closing(sqlite3.connect(self.path)) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if not version:
                    require(not db.execute("SELECT 1 FROM sqlite_master").fetchone(), "未知工作台格式")
                    db.executescript("BEGIN IMMEDIATE;"+SCHEMA+"COMMIT;")
                verify_database(db)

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

    def gpu_busy(self):
        """Same-instance control plane only. Read no project data or prompts."""
        with self.transaction(False) as db:
            return db.execute("SELECT 1 FROM tasks WHERE lane='gpu' "
                              "AND state IN ('running','unknown') LIMIT 1").fetchone() is not None

    def model_origin(self, name, pin):
        access = getattr(self, "remote_access", None)
        if access is None:
            return "unverified"
        return access.model_origin(name, pin)

    def check_model_origin(self, kind, name, pin):
        if kind not in ("text","load","embedding"):
            return
        if managed(name, pin):
            require(self.model_origin(name, pin) in ("existing","verified"),
                    "仅发现模型文件，未核实工作台安装或原许可。未调用模型。")
        return self.import_receipt(name, pin)

    def import_receipt(self, name, pin):
        ident = studio_import.task_id(name)
        if not ident:
            return None
        try:
            with self.transaction(False) as db:
                row = db.execute("SELECT * FROM tasks WHERE id=? AND json_extract(spec,'$.kind')='import'",
                                 (ident,)).fetchone()
                require(row, "缺少原导入记录。")
                spec = check(row)
                require(spec["name"] == name, "导入名称不符。")
                check_result_receipts(db, row)
                receipt = json.loads(row["output"])
            if studio_import.check_current(getattr(self, "remote_access", None), receipt, spec, pin):
                return row["hash"]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, sqlite3.Error):
            raise ValueError("原导入记录、文件或受管引擎未核实，请核对原任务，勿重复导入。") from None

    def review_imports(self, models, pins=None):
        def review(item):
            name, pin = item["name"], item.get("digest")
            if pins is None or (name in pins and pins[name] == pin):
                try:
                    if self.import_receipt(name, pin):
                        return dict(item, import_checked=True)
                except ValueError:
                    return dict(item, studio_origin="unverified", file_hold=True, import_hold=True)
            return item
        return [review(item) for item in models] if models else models

    def _check_import_receipt(self, spec):
        if spec["kind"] in ("text","load","embedding"):
            require(self.import_receipt(spec["name"], spec["pin"]) == spec["model"].get("import_receipt"),
                    "原导入回执有变，请核对原任务。")

    def _model_revision(self, spec):
        if spec["kind"] in ("text","load","unload","embedding") and managed(spec.get("name"),spec.get("pin")):
            access = getattr(self, "remote_access", None)
            if access is not None:
                return access.grant_revision(spec["name"], check_files=spec["kind"]!="unload")
        return None

    def _check_model_grant(self, spec):
        # A new grant authorizes new requests. It must never resurrect old
        # private queue entries, even if the owner opens the queue locally.
        if "import_receipt" in spec.get("model", {}):
            access = getattr(self, "remote_access", None)
            require(access is not None, "无法确认原导入任务许可。")
            access.check_import_grant(spec)
        stamp = spec.get("model_grant")
        current = self._model_revision(spec)
        if (current is None and spec["kind"] in ("text","load","embedding","unload")
                and managed(spec.get("name"), spec.get("pin"))):
            if stamp is None and spec["kind"] == "unload":
                return
            access = getattr(self, "remote_access", None)
            require(access is not None, "无法核对原许可。")
            access.check_existing_grant(spec)
            return
        if stamp in ("owner", "test"):
            require(current, "无法核实原安装记录。")
            if stamp == "test":
                self.remote_access.approved("test",spec["name"],spec["pin"])
            return
        require(current == stamp, "模型许可已变化，原排队任务不能继续。")
        if stamp is not None:
            self.remote_access.approved("personal",spec["name"],spec["pin"])

    def _grant_at_return(self, spec):
        # Check the separate model registry before opening a Studio write
        # transaction. Do not acquire its lock while holding the task DB.
        if spec["kind"] == "text" or (spec["kind"] in ("load","embedding") and studio_import.task_id(spec["name"])):
            try:
                self._check_import_receipt(spec)
                self._check_model_grant(spec)
            except (OSError, ValueError, sqlite3.Error, RecursionError):
                return False
        return True

    def _policy_at_return(self, spec):
        try:
            return self.policy(spec["kind"], spec["name"]) == spec["owner"]
        except (OSError, ValueError, RecursionError):
            if spec["kind"] != "text":
                raise
            # The synchronous reply and model identity already passed their
            # checks. Loss of authority rules out keeping the text, but does
            # not turn a completed call into an uncertain GPU operation.
            return False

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
               lora="", lora_pin="", strength=1, negative="", *, request_role=None, answer_reference=None,
               chat_receipts=None, chat_thread=None):
        require(re.fullmatch("[0-9a-f]{32}",request) and kind in tools.SUFFIX, "任务参数错误")
        require(isinstance(raw, bytes) and len(raw) <= 8<<20, "输入上限 8 MiB")
        if answer_reference is not None:
            require(request_role is None and kind == "text" and type(answer_reference) is dict
                    and set(answer_reference) == {"task", "hash"}, "仅本机文字任务可引用已验收回答")
        if chat_thread is not None:
            require(kind=="text" and request_role in (None,"personal","test")
                    and isinstance(chat_thread,str) and re.fullmatch(r"[a-f0-9]{32}",chat_thread)
                    and type(chat_receipts) is list and len(chat_receipts)<=4
                    and answer_reference is None,"对话编号或回执无效")
        elif chat_receipts is not None:
            require(request_role in ("personal", "test") and kind == "text", "只接受原对话的追问回执")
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
            receipt = self.check_model_origin(kind, name, pin)
            stamp = self._model_revision(spec)
            if stamp:
                require(request_role in (None, "test", "personal"), "提交来源未知")
                spec["model_grant"] = stamp if request_role == "personal" else request_role or "owner"
            elif (kind in ("text","load","embedding","unload") and managed(name,pin)
                  and (kind != "unload" or request_role is not None)):
                # Keep the submitting role in the task fingerprint even for
                # exact approvals that predate installation records.
                require(request_role in (None, "test", "personal"), "提交来源未知")
                if request_role is None:
                    # Previous readers require an unstamped owner grant on
                    # both sides of a follow-up. Keep that contract on rollback.
                    spec["local_model_owner"] = True
                else:
                    spec["model_grant"] = "existing:" + request_role
                self._check_model_grant(spec)
            require(type(minimum) is int and (minimum > 0 or kind == "unload"), "请设置最低空闲显存 MiB")
            require(kind == "unload" or (source.strip() and license_note.strip()), "请先核实来源和许可")
            if is_xl:
                spec["model"] = xl.profile(self.assets,name,lora)
                require((spec["model"]["lora"] or {}).get("digest","")==lora_pin,"LoRA 摘要变化")
                spec["strength"] = strength
            elif kind in ("text","load","embedding","unload"):
                try:
                    spec["model"] = tools.describe(kind, name, expected_pin=pin)
                except tools.ModelDirectoryChanged:
                    # Never certify a retry, a closed project or a failed
                    # ledger read as evidence of a new, unused request.
                    with self.transaction(False) as db:
                        unused = db.execute("SELECT 1 FROM projects WHERE id=? AND closed=0 "
                                            "AND NOT EXISTS (SELECT 1 FROM tasks WHERE id=?)",
                                            (project,request)).fetchone()
                    require(unused, "模型目录有变，请核对原任务。")
                    raise tools.ModelNotRegistered("模型目录有变，本次请求未登记、未执行。请刷新设备后重新选择。") from None
            else:
                spec["model"] = tools.describe(kind,name)
            require(pin and spec["model"]["digest"] == pin, "模型摘要变化，请重新核实")
            require(not {"import_receipt","import_grant"}.intersection(spec["model"]), "模型目录含保留字段")
            if receipt is not None:
                # Older runners compare the entire descriptor. A rollback
                # must hold new imports if it cannot check the original files.
                grant = self.remote_access.import_grant(spec, request_role)
                spec["model"] = dict(spec["model"], import_receipt=receipt, import_grant=grant)
        if kind == "comfy":
            spec["seed"] = int(request[:13],16)
        if kind == "text":
            require(not {"answer_reference","chat_receipts"}.intersection(spec["model"]), "模型目录含保留字段")
            if chat_receipts is not None:
                binding=dict(version=1,role=request_role,turns=chat_receipts) if chat_thread is None else dict(
                    version=2,role=request_role or "owner",thread=chat_thread,turns=chat_receipts,
                    question_hash=digest(_unified_prompt(raw,chat_receipts)[0].encode()))
                spec["model"] = dict(spec["model"], chat_receipts=binding)
                _chat_receipts(spec)
            if answer_reference is not None:
                spec["model"] = dict(spec["model"], answer_reference=dict(answer_reference, version=1))
                _reference(spec)
            spec["max_tokens"] = 4096
            preset = profile(name, pin)
            if preset:
                # Freeze the settings on this new task. Replaying an older
                # queued task must retain its original generation contract.
                spec.update(think=preset.think, release_after_text=True)
            if name.split(":")[0] == "qwen3.5" or name=="cos-qwen3-4b-7485fe6f:latest":
                spec["think"] = False
        if kind == "video":
            spec["binary"] = digest(Path(tools.ffmpeg()).read_bytes())
        data = canonical(spec)
        fingerprint = digest(data.encode())
        # Never use the existence of an owner's task as a test-role hint.
        # Read the role map outside the Studio transaction, like other grants.
        visible = (self.remote_access.scoped_ids("task")
                   if kind in ("load","unload") and request_role == "test" else None)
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
            if kind in ("load","unload"):
                # Keep the idempotent same-ID path above. Match all other
                # fields, including model, owner, permission and resource
                # limit. Never return another ID as a successful submission.
                pending = db.execute("""SELECT id,fingerprint,state FROM tasks WHERE project=?
                    AND lane='gpu' AND revoked=0 AND state IN ('queued','running','unknown','review')""",(project,))
                for other, previous_hash, state in pending:
                    if visible is not None and other not in visible:
                        continue
                    # A checked unload receipt is historical. The model
                    # may have been loaded again since that operation.
                    if kind == "unload" and state == "review":
                        continue
                    if digest(canonical(dict(spec,request=other)).encode()) == previous_hash:
                        if kind == "unload":
                            raise tools.PendingUnload("同一卸载任务已登记，请核对原任务。")
                        raise tools.PendingLoad("同一预热任务已登记，请核对原任务。")
            if chat_receipts is not None:
                # Same write transaction as the unused-ID and open-project
                # checks above. No post-insert path can return this refusal.
                _check_chat(db, spec, registering=True, raw=raw)
            elif answer_reference is not None:
                _question(db, spec, raw)
            db.execute("""INSERT INTO tasks(id,project,fingerprint,spec,input,lane,state,created)
                       VALUES(?,?,?,?,?,?,'queued',?)""", (request,project,fingerprint,data,raw,spec["lane"],now()))
            record(db,request,"queued",fingerprint)
        return request

    def run(self, ident):
        with self.transaction(False) as db:
            task = fetch(db,ident)
            require(task["state"] == "queued", "只能执行待运行任务")
            check_queued(db, task)
            spec = check(task)
            _check_chat(db, spec, raw=task["input"])
            # Avoid preflighting a second job against a busy engine. This
            # read is advisory. Claim still checks in the write transaction.
            check_lane(db, spec["lane"])
        receipt = self.check_model_origin(spec["kind"], spec.get("name",""), spec.get("pin",""))
        require(receipt == spec.get("model",{}).get("import_receipt"), "原导入回执有变，未执行任务。")
        self._check_model_grant(spec)
        if spec["kind"] == "import" and spec.get("asset"):
            # Keep an already queued request recoverable until its exact
            # reference passes again. Recheck at use as well.
            self.assets.gguf(spec["asset"], spec["pin"])
        is_xl = spec.get("model",{}).get("workflow")==xl.WORKFLOW
        if is_xl:
            def current_xl():
                return xl.profile(self.assets,spec["name"],(spec["model"]["lora"] or {}).get("name",""))
            tools.preflight(spec,current_xl())
        else:
            tools.preflight(_engine_spec(spec))
        with self.transaction() as db:
            current = fetch(db,ident)
            require(current["state"] == "queued" and check(current) == spec, "授权或输入变化")
            check_queued(db, current)
            raw = _question(db, spec, current["input"])
            require(self.policy(spec["kind"],spec["name"]) == spec["owner"], "所有者策略变化")
            check_lane(db, spec["lane"])
            db.execute("UPDATE tasks SET state='running' WHERE id=?",(ident,))
            record(db,ident,"running")
        sent = False
        # Optional observer, separate from task and asset authority. Start only
        # after the real task was claimed; never alter execution on a metrics error.
        meter = getattr(self, "performance", None)
        started, tick = time.time(), time.monotonic()
        measurements, outcome = {}, "unknown"
        try:
            def authorized():
                nonlocal sent
                # Ollama accepts a tag, not a digest. The runner can change
                # while the queued task waits for its lane. Read the catalog
                # and residency again with the lane reserved, outside the DB
                # transaction. A refusal here is still a known unsent request.
                if spec["kind"] in ("text","embedding","load","unload"):
                    if spec["kind"] in ("text","embedding"):
                        self._check_model_grant(spec)
                    try:
                        tools.preflight(_engine_spec(spec))
                    except tools.ResourceUnavailable:
                        # The task already left the queue. Do not return a
                        # pre-claim conflict receipt inviting another run.
                        raise ValueError("驻留或可用资源已变化，未发送模型请求。") from None
                self._check_import_receipt(spec)
                self._check_model_grant(spec)
                with self.transaction(False) as db:
                    row = fetch(db,ident)
                    require(row["state"] == "running" and not row["revoked"] and
                            row["input"] is not None and check(row) == spec and
                            self.policy(spec["kind"],spec["name"]) == spec["owner"], "授权已变化")
                    if spec["kind"] == "text" and (_reference(spec) is not None or _chat_receipts(spec)):
                        # A slow device check must not send a now-invalid quote.
                        require(_question(db, spec, row["input"]) == raw, "原回答已变化")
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
                path = self.assets.gguf(spec["asset"],spec["pin"]) if spec.get("asset") else None
                output = studio_import.install_task(getattr(self,"remote_access",None),spec,authorized,path)
            elif spec["kind"] == "embedding":
                # Status and capability reads can outlast a grant. Mark the
                # request sent only at the boundary of the actual embed call.
                with performance.capture(measurements):
                    output = tools.execute(_engine_spec(spec), raw, before_embed=authorized)
            else:
                authorized()
                with performance.capture(measurements):
                    output = tools.execute(_engine_spec(spec),raw)
            require(isinstance(output,bytes) and 0 < len(output) <= tools.LIMIT, "成果为空或超限")
            checksum = digest(output)
            grant_ok = self._grant_at_return(spec)
            with self.transaction() as db:
                current = fetch(db,ident)
                require(current["state"] == "running" and check(current) == spec, "任务状态变化")
                try:
                    _check_chat(db, spec, raw=current["input"])
                except (ValueError, KeyError, TypeError, AttributeError):
                    grant_ok = False
                if current["revoked"] or not grant_ok or not self._policy_at_return(spec):
                    db.execute("UPDATE tasks SET state='cancelled',revoked=1 WHERE id=?",(ident,))
                    record(db,ident,"discarded")
                    end_state = "cancelled"
                else:
                    db.execute("UPDATE tasks SET state='review',output=?,hash=? WHERE id=?",
                               (output,checksum,ident))
                    record(db,ident,"review",checksum)
                    end_state = "review"
            outcome = end_state
        except Exception as exc:
            ended = spec["kind"] == "text" and isinstance(exc,tools.FinishedTextError)
            ended = ended or (spec["kind"]=="comfy" and isinstance(exc,tools.comfy.EngineFailed))
            state = "unknown" if sent and spec["lane"] == "gpu" and not ended else "failed"
            with self.transaction() as db:
                db.execute("UPDATE tasks SET state=? WHERE id=? AND state='running'",(state,ident))
                note = str(exc) if ended else type(exc).__name__
                if spec["kind"] == "text" and not sent:
                    note = "发送前复核未通过，未发送问题。请核对模型版本、资源与许可。"
                record(db,ident,state,note)
            outcome = state
            raise
        finally:
            if meter is not None:
                # Even an unavailable observer cannot make a completed task
                # appear to fail, cause a retry or move its original ledger.
                try:
                    meter.record_task(task=ident,spec=spec,started=started,ended=time.time(),
                                      elapsed=time.monotonic()-tick,outcome=outcome,
                                      measurements=measurements)
                except Exception:
                    pass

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
                check_result_receipts(db, task)
                # Optional trusted owner verifier shares the acceptance transaction.
                if guard is not None:
                    guard(db)
                    require(dict(fetch(db, ident)) == dict(task), "待验成果已变化")
                    check_result_receipts(db, task)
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
            # Do not clear the only input copy when a release cannot be verified.
            for task in db.execute("SELECT * FROM tasks WHERE project=? AND state='accepted'", (project,)):
                check(task)
                check_result_receipts(db, task)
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
            binding=spec.get("model",{}).get("chat_receipts",{})
            if binding.get("version")==2:
                question,_=_unified_prompt(task["input"],_chat_receipts(spec))
                require(digest(question.encode())==binding["question_hash"],"原问题摘要不符")
                # Restore only the question, never the copied historical turns.
                # A revoked source is not needed to retrieve this new question.
                return question
            if _reference(spec) or _chat_receipts(spec):
                _question(db, spec, task["input"])
            return task["input"].decode()

    def conversation_read(self, project, anchor, *, request_role=None, allowed_ids=None):
        """One explicitly selected, same-role, active conversation anchor.

        Recover the latest bounded turns from verified receipts, not other
        projects or arbitrary history; this is read-only and never submits.
        """
        require(request_role in (None,"personal","test") and
                all(isinstance(v,str) and re.fullmatch(r"[a-f0-9]{32}",v)
                    for v in (project,anchor)),"对话入口不符")
        role=request_role or "owner"
        with self.transaction(False) as db:
            require(db.execute("SELECT 1 FROM projects WHERE id=? AND closed=0",(project,)).fetchone(),"原项目已结束")
            task=fetch(db,anchor);spec=check(task);binding=spec.get("model",{}).get("chat_receipts",{})
            require(task["project"]==project and binding.get("version")==2 and binding.get("role")==role
                    and task["state"] in ("review","accepted") and task["revoked"]==0,"原对话或身份已变化")
            if allowed_ids is not None:
                require(anchor in allowed_ids,"原对话不在当前范围")
            check_result_receipts(db,task)
            _check_chat(db,spec,raw=task["input"])
            refs=_chat_receipts(spec)[-3:]
            for ref in refs:
                if allowed_ids is not None:require(ref["task"] in allowed_ids,"原对话不在当前范围")
            rows=[fetch(db,ref["task"]) for ref in refs]+[task]
            turns=[]
            for row in rows:
                prior=check(row);check_result_receipts(db,row)
                b=prior["model"].get("chat_receipts",{})
                require(b.get("version")==2 and b.get("thread")==binding["thread"] and b.get("role")==role
                        and row["project"]==project,"原对话已变化")
                question,_=_unified_prompt(row["input"],_chat_receipts(prior))
                require(digest(question.encode())==b["question_hash"],"原问题摘要不符")
                answer=row["output"].decode("utf-8")
                turns.append(dict(task=row["id"],hash=row["hash"],input_hash=prior["input_hash"],user=question,assistant=answer))
            wire=canonical(turns)
            require(len(wire)<=16000 and len(wire.encode())<=65536,"原对话过长，请查看原任务或开始新对话")
            return dict(project=project,anchor=anchor,thread=binding["thread"],role=role,name=spec["name"],pin=spec["pin"],turns=turns)

    def result(self, ident, preview=False):
        with self.transaction(False) as db:
            task = fetch(db,ident)
            require(task["state"] == "accepted" or (preview and task["state"] == "review"),"成果未放行")
            check_result_receipts(db, task)
            return tools.SUFFIX[check(task)["kind"]],task["output"]

    def snapshot(self):
        with self.transaction(False) as db:
            data = {key:[dict(r) for r in db.execute(sql)] for key,sql in (
                ("projects","SELECT * FROM projects ORDER BY rowid DESC"),
                ("tasks","""SELECT id,project,state,created,revoked,hash,spec,
                    (SELECT note FROM events WHERE task=tasks.id AND action=\'comfy_prompt\' ORDER BY seq DESC LIMIT 1) AS comfy_prompt_id,
                    (SELECT note FROM events WHERE task=tasks.id AND action=\'comfy_workflow_sha256\' ORDER BY seq DESC LIMIT 1) AS comfy_workflow_sha256
                    FROM tasks ORDER BY rowid DESC"""),
                ("events","SELECT * FROM events ORDER BY seq DESC LIMIT 100"))}
            rows = {row["id"]:row for row in data["tasks"]}
            for row in rows.values():
                if (row["state"] != "queued" or row["revoked"] or not isinstance(row["spec"], str)
                        or '"chat_receipts"' not in row["spec"]):
                    continue
                try:
                    spec = json.loads(row["spec"])
                    for ref in _chat_receipts(spec):
                        _chat_parent(spec, ref, rows.get(ref["task"]))
                except (ValueError, KeyError, TypeError, AttributeError):
                    row["run_hold"] = "context_changed"
            return data
