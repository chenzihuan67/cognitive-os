"""Version owner-edited text separately from the original accepted dialogue receipt."""
import json
import sqlite3

from . import check_hash, dialogue, digest, event
from .control import _fields, _task_id
from .document_domain import _write
from .inspection import PageStamp, readonly, require_prior_acceptance, selecting

SAVE = "writing_saved"
WITHDRAW = "writing_withdrawn"


def _object(path, ref):
    check_hash(ref)
    return dialogue._obj_path(path, "writing", ref)


def _base(versions, task, ref):
    if ref is not None:
        check_hash(ref)
        version = versions.get(ref)
        if not version or version["task"] != task or version["withdrawn"]:
            raise PermissionError("writing base unavailable")
    return ref


def _encode(turn, previous, number, text, based_on=None):
    if type(text) is not str or not text.strip() or len(text.encode()) > 32768 or "\x00" in text:
        raise ValueError("expected 1–32768 bytes of text")
    source = {k: turn[k] for k in ("task", "artifact_digest", "model_receipt", "model")}
    data = dict(schema="dialogue-writing:1", source=source, number=number, previous=previous,
                text=text, edited=text != turn["reply"])
    if based_on is not None:
        data["based_on"] = based_on
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode()


def history(db, path, task=None, *, needle=None):
    query = "SELECT task,kind,receipt_ref,attempt,seq FROM events WHERE kind IN (?,?)"
    params = (SAVE, WITHDRAW)
    if task is not None:
        query += " AND task=?"
        params += (task,)
    heads, versions, sources = {}, {}, {}
    for key, kind, ref, attempt, seq in db.execute(query+" ORDER BY seq", params):
        if attempt is not None:
            raise ValueError("invalid writing attempt")
        if kind == WITHDRAW:
            old = versions.get(ref)
            if not old or old["task"] != key or old["withdrawn"]:
                raise ValueError("invalid writing withdrawal")
            old["withdrawn"] = True
            continue
        if key not in sources:
            require_prior_acceptance(db, key, seq)
            sources[key] = dialogue.read_turn(db, path, key)
        turn = sources[key]
        if turn["state"] != "accepted" or ref in versions:
            raise ValueError("invalid writing origin")
        raw = dialogue._read(_object(path, ref), ref)
        body = json.loads(raw)
        previous = heads.get(key)
        number = versions[previous]["number"]+1 if previous else 1
        # A later withdrawal does not invalidate a previously committed derivative.
        base = _base(versions, key, body.get("based_on"))
        if raw != _encode(turn, previous, number, body["text"], base):
            raise ValueError("writing chain mismatch")
        heads[key] = ref
        versions[ref] = dict(task=key, id=ref, number=number, edited=body["edited"], withdrawn=False)
        if needle:
            # Reuse these verified bytes. A later withdrawal still excludes
            # the version when projecting the page after the full scan.
            versions[ref]["matched"] = needle in body["text"].casefold()
        if base:
            versions[ref]["based_on_number"] = versions[base]["number"]
    return versions, heads


def find_versions(path, args):
    """Owner-only local text search. Return references, never prompt or body excerpts."""
    from . import integer
    _fields(args, "query", optional=("page", "snapshot"))
    query = args["query"]
    if type(query) is not str or len(query) > 200:
        raise ValueError("short literal query required")
    needle = query.strip().casefold()
    page = args.get("page", 1)
    integer(page)
    with readonly(path) as db:
        versions, heads = history(db, path, needle=needle)
        found = []
        total = 0
        binding = PageStamp(query)
        for key, item in reversed(versions.items()):
            if item["withdrawn"] or (needle and not item["matched"]):
                continue
            row = dict(task=item["task"], id=key, number=item["number"], latest=heads[item["task"]] == key)
            binding.add(row)
            if total // 20 == page-1:
                found.append(row)
            total += 1
    stamp = binding.finish()
    if (page != 1 or "snapshot" in args) and args.get("snapshot") != stamp:
        raise PermissionError("writing results changed")
    pages = max(1, (total+19)//20)
    if page > pages:
        raise ValueError("invalid writing page")
    return dict(items=found, total=total, pages=pages, snapshot=stamp)


def compare_turns(path, args):
    """Two explicit writing references. Recheck both original contexts in one snapshot."""
    _fields(args, "refs")
    refs = args["refs"]
    if type(refs) is not list or len(refs) != 2:
        raise ValueError("two versions required")
    packets, contexts = [], []
    with readonly(path) as db:
        for ref in refs:
            if type(ref) is not dict or set(ref) != {"task", "artifact_digest", "id"}:
                raise ValueError("exact writing reference required")
            key, task = ref["id"], ref["task"]
            check_hash(key)
            turn, _, _ = dialogue._accepted_context(db, path, dict(task=task, artifact_digest=ref["artifact_digest"]))
            versions, _ = history(db, path, task)
            if key not in versions or versions[key]["withdrawn"]:
                raise PermissionError("writing unavailable")
            contexts.append(turn["context_digest"])
            packets.append(dict(payload=dialogue._read(_object(path, key), key).decode(), digest=key))
    if refs[0]["task"] == refs[1]["task"]:
        raise ValueError("distinct turns required")
    return dict(versions=packets, same_input=contexts[0] == contexts[1])


def _with_sources(path, ref, excerpts):
    from . import cognition
    body = json.loads(dialogue._read(_object(path, ref), ref))
    records = json.loads(excerpts["payload"])["records"]
    lines = [f"文字成果 · 第 {body['number']} 版", f"版本 SHA-256 {ref}", "",
             body["text"], "", f"本人选附的参考资料 · {len(records)} 条",
             "所附记录仅供对照，不证明正文正确，也不表示生成时使用过这些资料。",
             "摘录副本 SHA-256 " + excerpts["digest"]]
    kinds = {"fact": "事实记录", "interpretation": "解释", "opinion": "意见"}
    for index, record in enumerate(records, 1):
        note = cognition.read_entry(path, record["ref"]["id"])
        if note["status"] != "active" or note["entry_digest"] != record["ref"]["expected"]:
            raise PermissionError("note changed during export")
        source = record["source"]
        location = json.dumps(source["location"], ensure_ascii=False, sort_keys=True)
        quote = "原文片段"
        if source["location"].get("kind") == "ocr_candidate":
            quote = "OCR 候选文字，请对照原图"
            if "ocr_raw" in source:
                quote = "原始识别行  " + json.dumps(source["ocr_raw"], ensure_ascii=False) + "\n核对空格后的 OCR 候选文字，请对照原图"
        lines.extend(["", f"[{index}] {source['source_label']} · {source['version']} · {location}",
                      "本人" + kinds[record["kind"]] + "  " + json.dumps(record["content"], ensure_ascii=False),
                      quote + "  " + json.dumps(source["original"], ensure_ascii=False),
                      "记录版本 SHA-256 " + note["entry_digest"],
                      "原件 SHA-256 " + source["content_digest"]])
    payload = "\n".join(lines) + "\n"
    return dict(payload=payload, digest=digest(payload.encode()), version=ref, count=len(records))


def command(core, args):
    op, path = args["operation"], core.path
    write = op in ("writing_save", "writing_withdraw")
    extra = {"writing_export": ("id", "refs", "confirmed"),
             "writing_compare": ("left", "right"),
             "writing_list": (), "writing_read": ("id",), "writing_save": ("previous", "previous_withdrawn", "text", "confirmed"),
             "writing_withdraw": ("id", "confirmed")}
    _fields(args, "task", "artifact_digest", *extra[op], optional=("based_on",) if op == "writing_save" else ())
    if (write or op == "writing_export") and args["confirmed"] is not True:
        raise PermissionError("explicit owner decision required")
    task = args["task"]
    if op == "writing_export":
        from . import cognition
        check_hash(args["id"])
        # Resolve citations before taking the selection lock, then recheck all
        # note versions under the same lock as the writing withdrawal check.
        excerpts = cognition.command(path, dict(operation="note_bundle", refs=args["refs"], confirmed=True))
    with selecting(path), (core._transaction() if write else readonly(path)) as db:
        db.row_factory = sqlite3.Row
        turn = dialogue.read_turn(db, path, task)
        if turn["state"] != "accepted" or turn["artifact_digest"] != args["artifact_digest"]:
            raise PermissionError("accepted reply required")
        versions, heads = history(db, path, task)
        head = heads.get(task)
        if op == "writing_list":
            return dict(head=head, versions=list(versions.values()))
        if op == "writing_compare":
            pair = (args["left"], args["right"])
            for ref in pair:
                check_hash(ref)
                if ref not in versions or versions[ref]["withdrawn"]:
                    raise PermissionError("writing unavailable")
            if pair[0] == pair[1]:
                raise ValueError("two different versions required")
            return dict(versions=[dict(payload=dialogue._read(_object(path, ref), ref).decode(), digest=ref)
                                  for ref in pair])
        if op == "writing_save":
            if args["previous"] != head or args["previous_withdrawn"] is not bool(head and versions[head]["withdrawn"]):
                raise PermissionError("stale writing head")
            if head and not versions[head]["withdrawn"]:
                current = json.loads(dialogue._read(_object(path, head), head))
                if args["text"] == current["text"]:
                    raise ValueError("unchanged text")
            number = len(versions)+1
            base = _base(versions, task, args.get("based_on"))
            data = _encode(turn, head, number, args["text"], base)
            ref = digest(data)
            _write(_object(path, ref), data)
            event(db, task, SAVE, receipt=ref)
            return dict(id=ref, number=number)
        ref = args["id"]
        if ref not in versions or versions[ref]["withdrawn"]:
            raise PermissionError("writing unavailable")
        if op == "writing_export":
            return _with_sources(path, ref, excerpts)
        if op == "writing_withdraw":
            event(db, task, WITHDRAW, receipt=ref)
            return dict(withdrawn=ref)
        return dict(payload=dialogue._read(_object(path, ref), ref).decode(), digest=ref)


class SessionEdit:
    """One volatile owner edit per loopback server. Never an accepted writing version."""
    def __init__(self):
        from threading import Lock
        from uuid import uuid4
        self._lock = Lock()
        self._revision = uuid4().hex
        self._edit = None

    def command(self, path, args):
        from uuid import uuid4
        if type(args) is not dict or not dialogue.enabled(path):
            raise PermissionError("local dialogue required")
        op = args.get("operation")
        with self._lock:
            if op == "status":
                _fields(args)
            elif op in ("save", "restore", "clear"):
                _fields(args, "revision", "task", "artifact_digest", "confirmed",
                        *(("based_on", "text") if op == "save" else ()))
                if args["confirmed"] is not True or args["revision"] != self._revision:
                    raise PermissionError("recheck session edit")
                task, receipt = _task_id(args["task"]), args["artifact_digest"]
                check_hash(receipt)
                if self._edit is not None and self._edit[:2] != (task, receipt):
                    raise PermissionError("different reply")
                if op == "clear":
                    if self._edit is None:
                        raise PermissionError("nothing to clear")
                    self._edit = None
                else:
                    if (op == "save") != (self._edit is None):
                        raise PermissionError("unexpected edit state")
                    with selecting(path), readonly(path) as db:
                        turn = dialogue.read_turn(db, path, task)
                        if turn["state"] != "accepted" or turn["artifact_digest"] != receipt:
                            raise PermissionError("accepted reply required")
                        versions, _ = history(db, path, task)
                        if op == "restore":
                            _, _, base, text = self._edit
                            _base(versions, task, base)
                            return dict(based_on=base, text=text)
                        base = _base(versions, task, args["based_on"])
                        text = args["text"]
                        if (type(text) is not str or not text.strip() or len(text.encode()) > 32768
                                or "\x00" in text or "\r" in text):
                            raise ValueError("expected bounded LF text")
                        self._edit = (task, receipt, base, text)
                self._revision = uuid4().hex
            else:
                raise ValueError("invalid edit operation")
            return dict(revision=self._revision, task=self._edit[0] if self._edit else None)
