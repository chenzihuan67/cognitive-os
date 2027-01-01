"""Unified AI Dialogue over task_core.Core (B3).

Enforces:
- Manual or rule-based auto model selection strictly from verified, owner-permitted models.
- Every turn is a durable task in tasks.sqlite3 (gpu.text.v1) with explicit authorization,
  parent-turn chaining for continuous threads, independent review, and cancellation.
- Pluggable runner (real OllamaBridge on E3 hardware, or deterministic test runner in E1/E2);
  never fabricates real LLM inference or bypasses model permission boundaries.
"""
import json
import os
import re
import tempfile
import time
from threading import Lock
from uuid import uuid4

from . import Core, Request, digest, fetch, identifier, installation, integer
from .inspection import existing, readonly, selecting, workflow_enabled
from ..vault_candidate import plain, syncdir

OWNER = "owner"
FLOW = "isolated_dialogue_v1"
PROJECT = "dialogue_lab"
GOAL = "local_dialogue"
CAPABILITY = "gpu.text.v1"
NODE = "local-dialogue-driver"
MAX_PROMPT_BYTES = 16384
MAX_CONTEXT_BYTES = 65536


def enabled(path):
    return workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL)


class SessionDraft:
    """One explicit, text-only slot scoped to a single local HTTP server."""
    def __init__(self):
        self._lock = Lock()
        self._text = None
        self._revision = uuid4().hex

    def command(self, path, args):
        from .control import _fields
        if type(args) is not dict or not enabled(path):
            raise PermissionError("dialogue workspace required")
        op = args.get("operation")
        with self._lock:
            if op == "status":
                _fields(args)
            elif op in ("save", "restore", "clear"):
                _fields(args, "revision", *(("text",) if op == "save" else ()))
                if args["revision"] != self._revision:
                    raise PermissionError("draft changed")
                if op == "save":
                    text = args["text"]
                    if (self._text is not None or type(text) is not str or not text.strip()
                            or len(text.encode()) > MAX_PROMPT_BYTES or "\r" in text):
                        raise ValueError("empty slot and bounded LF text required")
                    self._text = text
                elif self._text is None:
                    raise PermissionError("no draft")
                elif op == "restore":
                    return {"text": self._text}
                else:
                    self._text = None
                self._revision = uuid4().hex
            else:
                raise ValueError("invalid draft operation")
            return {"revision": self._revision, "saved": self._text is not None}


def _owner_core(path):
    if not enabled(path):
        raise PermissionError("isolated dialogue workflow not enabled")
    with readonly(path) as db:
        slots = db.execute("SELECT slots FROM authority").fetchone()[0]
    config = path.parent.parent / "instance.toml"
    if existing(config) != path:
        raise ValueError("authority mismatch")
    return Core(config, OWNER, slots)


def _obj_path(path, kind, ref):
    if not isinstance(ref, str) or not re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9]{64})", ref):
        raise ValueError("invalid dialogue object ref")
    return path.parent / "dialogue-v1" / kind / ref


def _store(path, target, data):
    with selecting(path):
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        plain(target.parent)
        if target.exists() or target.is_symlink():
            if plain(target).read_bytes() != data:
                raise ValueError("dialogue object conflict")
            return
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, target)
        syncdir(target.parent)


def _read(target, expected):
    checked = plain(target)
    info = checked.stat()
    if not checked.is_file() or info.st_nlink != 1:
        raise ValueError("invalid dialogue object")
    data = checked.read_bytes()
    if digest(data) != expected:
        raise ValueError("dialogue object changed")
    return data


def permitted_models(path, *, engine=None):
    from .pull_permission import live
    from .ollama_bridge import OllamaBridge
    allowed = live(path, engine)
    if type(engine) is OllamaBridge and engine.inventory_only_chat:
        return allowed
    if installation.enabled(path):
        allowed.update({model: rec for model, rec in installation.permissions(path).items()
                        if rec.get("allowed") is True and rec.get("generation")})
    return allowed


def select_model(path, *, mode, model=None, engine=None):
    allowed = permitted_models(path, engine=engine)
    if not allowed:
        raise PermissionError("no permitted local model available")
    if mode == "manual":
        if not isinstance(model, str) or model not in allowed:
            raise PermissionError("requested model is not permitted")
        chosen = model
    elif mode == "auto":
        automatic = sorted(name for name in allowed if ":" not in name)
        if not automatic:
            raise PermissionError("exact pull requires manual selection")
        chosen = automatic[0]
    else:
        raise ValueError("selection mode must be manual or auto")
    return chosen, allowed[chosen]


def require_permission(path, info, *, engine=None):
    record = permitted_models(path, engine=engine).get(info["model"])
    if (not record or not info["generation"] or record.get("generation") != info["generation"]
            or record["receipt_digest"] != info["model_receipt"]):
        raise PermissionError("model permission changed")
    return record


def turn_pin(model, receipt_digest):
    return digest(f"dialogue-turn-v1:{model}:{receipt_digest}".encode("utf-8"))


def submit_turn(core, *, request_id, thread_id, prompt, mode, model=None, parent_task=None, deadline=None,
                engine=None, selection=None):
    if not isinstance(core, Core) or core.owner != OWNER or not enabled(core.path):
        raise PermissionError("isolated dialogue workflow not enabled")
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("invalid request_id")
    identifier(thread_id)
    if not isinstance(prompt, str) or not 1 <= len(prompt.encode("utf-8")) <= MAX_PROMPT_BYTES or not prompt.strip():
        raise ValueError("invalid prompt")
    deadline = int(time.time()) + 1800 if deadline is None else deadline
    integer(deadline)
    if not time.time() < deadline <= time.time() + 86400:
        raise ValueError("deadline must be within one day")
    chosen_model, permission = select_model(core.path, mode=mode, model=model, engine=engine)
    # Earlier synthetic callers had no selection receipt. Exact tags always require one.
    if selection is not None or ":" in chosen_model:
        if selection != {"model": chosen_model, "generation": permission["generation"]}:
            raise PermissionError("displayed model or permission changed")
    # Preserve B3 dependencies without a selection receipt. Workbench references
    # must be previewable before any prompt object or task is persisted.
    legacy_dependency = False
    if parent_task is not None and (not isinstance(parent_task, str) or not re.fullmatch(r"[a-f0-9]{32}", parent_task)):
        raise ValueError("invalid parent task")
    if parent_task is not None and selection is None:
        parent_info = inspect_turn(core.path, parent_task)
        if parent_info["state"] != "accepted" or parent_info["thread_id"] != thread_id:
            raise PermissionError("parent turn must be accepted in the same thread")
        legacy_dependency = parent_info["model"] != chosen_model
    if parent_task is not None and not legacy_dependency:
        candidate = dict(task=None, thread_id=thread_id, prompt=prompt, model=chosen_model,
                         model_receipt=permission["receipt_digest"], generation=permission["generation"],
                         parent_task=parent_task)
        with readonly(core.path) as db:
            context_messages(core.path, candidate, db=db)
    turn_spec = json.dumps({
        "thread_id": thread_id,
        "prompt": prompt,
        "selection_mode": mode,
        "model": chosen_model,
        "model_receipt": permission["receipt_digest"],
        "generation": permission.get("generation"),
        "parent_task": parent_task,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ref = digest(turn_spec)
    _store(core.path, _obj_path(core.path, "prompts", ref), turn_spec)
    deps = (parent_task,) if parent_task else ()
    with selecting(core.path):
        require_permission(core.path, {"model": chosen_model, "generation": permission["generation"],
                                       "model_receipt": permission["receipt_digest"]}, engine=engine)
        task = core.submit(OWNER, "dlg_" + request_id, Request(
            FLOW, CAPABILITY, ref, ref, deadline, dependencies=deps, parent=parent_task,
        ))
    return inspect_turn(core.path, task)


def inspect_turn(path, task):
    if not enabled(path):
        raise PermissionError("isolated dialogue workflow not enabled")
    if not isinstance(task, str) or not re.fullmatch(r"[a-f0-9]{32}", task):
        raise ValueError("invalid task")
    with readonly(path) as db:
        return read_turn(db, path, task)


def _review_evidence(task, attempt, artifact_digest, accept):
    return digest(json.dumps({
        "task": task, "attempt": attempt, "artifact_digest": artifact_digest, "accept": accept,
    }, sort_keys=True).encode())


def _check_decision(db, row):
    attempt = row["current_attempt"]
    if not attempt or row["state"] not in ("accepted", "failed", "cancelled"):
        return
    decision = db.execute("""SELECT r.*,a.digest AS output,a.task AS target FROM reviews r
                              LEFT JOIN artifacts a ON a.attempt=r.attempt WHERE r.attempt=?""",
                          (attempt,)).fetchone()
    accepted = row["state"] == "accepted"
    if not decision and not accepted:
        if row["state"] == "failed" and db.execute(
                "SELECT 1 FROM artifacts WHERE attempt=?", (attempt,)).fetchone():
            raise ValueError("missing dialogue refusal")
        return  # Cancellation before review and stops without a reply have no decision.
    if (not decision or decision["criteria_ref"] != "dialogue_turn_v1" or decision["reviewer"] != OWNER
            or decision["target"] != row["id"] or decision["output"] != decision["digest"]
            or decision["verdict"] != ("accepted" if accepted else "failed")
            or decision["evidence_hash"] != _review_evidence(row["id"], attempt, decision["digest"], accepted)):
        raise ValueError("unbound dialogue decision")


def read_turn(db, path, task):
    """Read one authenticated receipt using the caller's live or cold snapshot."""
    row, spec = fetch(db, task)
    if row["workflow"] != FLOW or spec["capability"] != CAPABILITY:
        raise PermissionError("outside dialogue workflow")
    _check_decision(db, row)
    body = json.loads(_read(_obj_path(path, "prompts", spec["input_ref"]), spec["input_hash"]))
    if (spec["workflow"] != FLOW or spec["input_ref"] != spec["input_hash"]
            or body["parent_task"] != spec["parent"]
            or spec["dependencies"] != ([spec["parent"]] if spec["parent"] else [])
            or body["selection_mode"] not in ("manual", "auto")):
        raise ValueError("unbound turn specification")
    identifier(body["thread_id"])
    if type(body["model"]) is str and ":" in body["model"]:
        from .pull_permission import exact_tag
        exact_tag(body["model"])
        if body["selection_mode"] != "manual":
            raise ValueError("manual selection required")
    else:
        identifier(body["model"])
    info = {
        "task": task,
        "state": row["state"],
        "attempt": row["current_attempt"],
        "revision": row["revision"],
        "fingerprint": row["fingerprint"],
        "deadline": spec["deadline"],
        "thread_id": body["thread_id"],
        "prompt": body["prompt"],
        "model": body["model"],
        "selection_mode": body["selection_mode"],
        "model_receipt": body["model_receipt"],
        "generation": body.get("generation"),
        "parent_task": body["parent_task"],
        "pin": turn_pin(body["model"], body["model_receipt"]),
    }
    if row["revision"]:
        grant = db.execute("SELECT valid_until FROM grants WHERE task=? AND revision=?",
                           (task, row["revision"])).fetchone()
        info["until"] = grant[0]
    if row["state"] in ("review", "accepted"):
        art = Core._artifact(db, task, row)
        out_bytes = _read(_obj_path(path, "replies", art["artifact_ref"]), art["digest"])
        out_obj = json.loads(out_bytes)
        if (art["artifact_ref"] != info["attempt"] or any(
                out_obj[k] != info[k] for k in ("thread_id", "model", "model_receipt"))):
            raise ValueError("unbound dialogue reply")
        if "engine_fields" in out_obj:
            from .. import performance
            fields = out_obj["engine_fields"]
            if (type(fields) is not dict or not fields or not fields.keys() <= performance.REQUEST_METRICS.keys()
                    or any(type(v) is not int or not 0 <= v < 2**53 for v in fields.values())):
                raise ValueError("invalid engine measurements")
            measured = {}
            with performance.capture(measured):
                performance.engine_response(fields)
            info["engine_metrics"] = measured
        info.update(reply=out_obj["reply"], artifact_digest=art["digest"],
                    context_digest=out_obj.get("context_digest"))
    return info


def authorize_turn(core, task, *, fingerprint, pin, until, confirmed, engine=None):
    info = inspect_turn(core.path, task)
    if confirmed is not True or fingerprint != info["fingerprint"] or pin != info["pin"]:
        raise PermissionError("approval mismatch")
    # Re-check model permission before authorizing.
    with selecting(core.path):
        require_permission(core.path, info, engine=engine)
        core.authorize(OWNER, task, NODE, info["pin"], until, initial_fingerprint=info["fingerprint"])
    return inspect_turn(core.path, task)


def execute_turn(core, task, *, runner, messages=None, expected_revision=None, engine=None):
    """Execute an authorized dialogue turn under gpu.text.v1 leases using an explicit runner."""
    if not callable(runner):
        raise ValueError("runner callable required")
    info = inspect_turn(core.path, task)
    if info["revision"] < 1 or info["state"] not in ("queued", "waiting_resource"):
        raise PermissionError("turn execution refused")
    # Re-verify model permission right before claiming GPU.
    require_permission(core.path, info, engine=engine)
    with readonly(core.path) as db:
        _, spec = fetch(db, task)
    prompt_bytes = _read(_obj_path(core.path, "prompts", spec["input_ref"]), spec["input_hash"])
    session = uuid4().hex
    with selecting(core.path):
        # Permission updates take the same host lock. Do not cancel another
        # worker's attempt if this check fails before we claim anything.
        require_permission(core.path, info, engine=engine)
        revision = info["revision"] if expected_revision is None else expected_revision
        ticket = core.claim_dispatch(task, NODE, info["pin"], data=prompt_bytes, session=session,
                                     capability=CAPABILITY, expected_revision=revision)
        if ticket is None:
            return None
    try:
        from .. import performance
        measured = {}
        with performance.capture(measured):
            reply_text = runner(info)
        # Preserve only the original integer counters in the reply receipt.
        # Derive throughput on read, never infer elapsed time or monetary cost.
        fields = {key: measured[name] for key, name in performance.REQUEST_METRICS.items()
                  if type(measured.get(name)) is int and 0 <= measured[name] < 2**53}
        if not isinstance(reply_text, str) or not reply_text.strip():
            raise ValueError("runner returned empty reply")
        require_permission(core.path, info, engine=engine)
        output = json.dumps({
            "thread_id": info["thread_id"],
            "model": info["model"],
            "model_receipt": info["model_receipt"],
            "reply": reply_text,
            **({"engine_fields": fields} if fields else {}),
            "context_digest": digest(json.dumps(messages, sort_keys=True).encode()) if messages else None,
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        _store(core.path, _obj_path(core.path, "replies", ticket.attempt), output)
        with selecting(core.path):
            require_permission(core.path, info, engine=engine)
            core.completed(ticket, NODE, info["pin"], session, ticket.attempt, output)
        return inspect_turn(core.path, task)
    except Exception:
        core.lost(ticket)
        raise


def review_turn(core, task, *, attempt, artifact_digest, accept, confirmed, engine=None):
    info = inspect_turn(core.path, task)
    if (info["state"] != "review" or confirmed is not True or type(accept) is not bool
            or attempt != info["attempt"] or artifact_digest != info["artifact_digest"]):
        raise PermissionError("review mismatch")
    out_bytes = _read(_obj_path(core.path, "replies", attempt), artifact_digest)
    evidence = _review_evidence(task, attempt, artifact_digest, accept)
    with selecting(core.path):
        if accept:
            require_permission(core.path, info, engine=engine)
        core.review(OWNER, task, attempt, out_bytes,
                    criteria_ref="dialogue_turn_v1", evidence_hash=evidence, accept=accept)
    return inspect_turn(core.path, task)


def history(path, thread_id=None, *, locate=None):
    if path is None:
        raise PermissionError("isolated dialogue workflow not enabled")
    if locate is not None and (type(locate) is not str or not re.fullmatch(r"[a-f0-9]{32}", locate)):
        raise ValueError("invalid registration reference")
    if thread_id is not None:
        identifier(thread_id)
    with readonly(path) as db:
        if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
            raise PermissionError("isolated dialogue workflow not enabled")
        ids = [r[0] for r in db.execute(
            "SELECT id FROM tasks WHERE workflow=? ORDER BY rowid", (FLOW,),
        ).fetchall()]
        if any(not isinstance(tid, str) or not re.fullmatch(r"[a-f0-9]{32}", tid) for tid in ids):
            raise ValueError("invalid task")
        turns = [read_turn(db, path, tid) for tid in ids]
        if locate is not None:
            match = db.execute("SELECT id FROM tasks WHERE workflow=? AND request=?", (FLOW, "dlg_" + locate)).fetchone()
            for turn in turns:
                if match and turn["task"] == match[0]:
                    turn["matched_request"] = True
    if thread_id is not None:
        turns = [t for t in turns if t["thread_id"] == thread_id]
    return turns


def context_messages(path, info, *, db=None, summary=None):
    """Only accepted ancestors in the same thread, with a bounded byte budget."""
    messages = [{"role": "user", "content": info["prompt"]}]
    remaining = MAX_CONTEXT_BYTES - len(info["prompt"].encode())
    parent = info["parent_task"]
    seen = {info["task"]}
    ancestors = []
    for _ in range(8):
        if parent is None:
            break
        prior = read_turn(db, path, parent) if db is not None else inspect_turn(path, parent)
        if (parent in seen or prior["thread_id"] != info["thread_id"] or prior["state"] != "accepted"
                or prior["model"] != info["model"] or prior["generation"] != info["generation"]
                or prior["model_receipt"] != info["model_receipt"]):
            raise PermissionError("history requires same accepted thread and permission")
        size = len(prior["prompt"].encode()) + len(prior["reply"].encode())
        if size > remaining:
            if len(messages) == 1:
                raise ValueError("chosen reference exceeds context limit")
            break
        remaining -= size
        messages[:0] = [{"role": "user", "content": prior["prompt"]},
                        {"role": "assistant", "content": prior["reply"]}]
        seen.add(parent)
        ancestors.append(parent)
        parent = prior["parent_task"]
    if summary is not None:
        # Keep source IDs outside the model messages and their digest.
        reason = None if parent is None else "turns" if len(ancestors) == 8 else "bytes"
        summary.update(omitted=parent is not None, content_bytes=MAX_CONTEXT_BYTES - remaining,
                       ancestors=ancestors[::-1], cutoff=reason)
    return messages


def _accepted_context(db, path, ref):
    from . import check_hash
    if type(ref) is not dict or set(ref) != {"task", "artifact_digest"}:
        raise ValueError("unexpected reference")
    check_hash(ref["artifact_digest"])
    item = read_turn(db, path, identifier(ref["task"]))
    if item["state"] != "accepted" or item["artifact_digest"] != ref["artifact_digest"]:
        raise PermissionError("stale or unaccepted reply")
    summary = {}
    messages = context_messages(path, item, db=db, summary=summary)
    if digest(json.dumps(messages, sort_keys=True).encode()) != item["context_digest"]:
        raise ValueError("unverified dialogue context")
    return item, messages, summary


def _verified_pair(path, refs):
    if type(refs) is not list or len(refs) != 2 or not enabled(path):
        raise ValueError("two dialogue references required")
    with readonly(path) as db:
        return [_accepted_context(db, path, ref) for ref in refs]


def _different_history(path, refs):
    """Explain why two matching final questions do not qualify for same-input comparison."""
    pair = _verified_pair(path, refs)
    (a, left, _), (b, right, _) = pair
    if a["prompt"] != b["prompt"] or a["context_digest"] == b["context_digest"]:
        raise ValueError("identical question and distinct contexts required")
    common = 0
    for x, y in zip(reversed(left), reversed(right)):
        if x != y:
            break
        common += 1
    turns = []
    for item, messages, summary in pair:
        prior = messages[:-common]
        turns.append(dict(task=item["task"], model=item["model"], messages=len(messages),
                          context_digest=item["context_digest"], omitted=summary["omitted"],
                          preceding_role=prior[-1]["role"] if prior else None))
    return dict(turns=turns, common_tail=common, comparable=False)


def _compare(path, refs):
    """Compare two already accepted replies without sending either to another model."""
    (a, messages, _), (b, _, _) = _verified_pair(path, refs)
    pair = (a, b)
    if a["model"] == b["model"] or a["context_digest"] != b["context_digest"]:
        raise ValueError("different models and identical context required")
    keys = ("task", "attempt", "model", "model_receipt", "artifact_digest", "reply")
    return dict(prompt=a["prompt"], context_digest=a["context_digest"], messages=len(messages),
                identical=a["reply"] == b["reply"],
                replies=[{k: t[k] for k in (*keys, "engine_metrics") if k in t} for t in pair])


def command(path, args, *, engine=None):
    from .control import _fields
    from .ollama_bridge import OllamaBridge
    if type(args) is not dict:
        raise ValueError("invalid command")
    if args.get("operation") == "accepted_export":
        _fields(args, "ref", "confirmed")
        if (args["confirmed"] is not True or not enabled(path)
                or existing(path.parent.parent / "instance.toml") != path):
            raise PermissionError("confirmed isolated export required")
        with readonly(path) as db:
            item, messages, summary = _accepted_context(db, path, args["ref"])
        body = {k: item[k] for k in ("task", "model", "model_receipt", "artifact_digest", "context_digest", "reply")}
        body.update(schema="accepted-dialogue:1", messages=messages, **summary)
        payload = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        return dict(payload=payload, digest=digest(payload.encode()))
    core = _owner_core(path)
    op = args.get("operation")
    if op == "writing_compare_turns":
        from . import writing
        return writing.compare_turns(path, args)
    if op == "writing_find":
        from . import writing
        return writing.find_versions(path, args)
    if op in ("writing_export", "writing_list", "writing_read", "writing_save", "writing_withdraw", "writing_compare"):
        from . import writing
        return writing.command(core, args)
    if op == "accepted_context":
        _fields(args, "ref")
        if not enabled(path):
            raise PermissionError("dialogue workflow required")
        with readonly(path) as db:
            item, messages, summary = _accepted_context(db, path, args["ref"])
        return dict(summary, task=item["task"], messages=messages, context_digest=item["context_digest"])
    if op == "different_history":
        _fields(args, "refs")
        return _different_history(path, args["refs"])
    if op == "compare":
        _fields(args, "refs")
        return _compare(path, args["refs"])
    if op == "models":
        _fields(args)
        allowed = permitted_models(path, engine=engine)
        return {"models": sorted(allowed), "executable": type(engine) is OllamaBridge,
                "generations": {name: rec["generation"] for name, rec in allowed.items()}}
    if op == "history":
        _fields(args, optional=("thread_id", "locate"))
        return {"turns": history(path, args.get("thread_id"), locate=args.get("locate"))}
    if op == "submit":
        _fields(args, "request", "thread_id", "prompt", "deadline", optional=("mode", "model", "parent_task", "selection"))
        if "selection" in args and type(args["selection"]) is not dict:
            raise ValueError("invalid model selection")
        return submit_turn(
            core,
            request_id=args["request"],
            thread_id=args["thread_id"],
            prompt=args["prompt"],
            mode=args.get("mode", "auto"),
            model=args.get("model"),
            parent_task=args.get("parent_task"),
            deadline=args.get("deadline"), engine=engine, selection=args.get("selection"),
        )
    if op == "inspect":
        _fields(args, "task")
        return inspect_turn(path, args["task"])
    if op in ("preview", "execute"):
        if op == "execute":
            _fields(args, "task", "fingerprint", "revision", "confirmed", optional=("context_digest",))
            if type(engine) is not OllamaBridge or args["confirmed"] is not True:
                raise PermissionError("execution not enabled")
        else:
            _fields(args, "task", "fingerprint", "revision")
        integer(args["revision"], lower=0)
        identifier(args["task"])
        summary = {}
        with readonly(path) as db:
            info = read_turn(db, path, args["task"])
            if (args["fingerprint"] != info["fingerprint"] or args["revision"] != info["revision"]
                    or info["state"] not in ("waiting_authorization", "queued", "waiting_resource")
                    or min(info["deadline"], info.get("until", info["deadline"])) <= time.time()):
                raise PermissionError("inactive or stale turn")
            messages = context_messages(path, info, db=db, summary=summary)
        permission = require_permission(path, info, engine=engine)
        signature = digest(json.dumps(messages, sort_keys=True).encode())
        if op == "preview":
            return dict(summary, messages=messages, context_digest=signature, model=info["model"])
        if args.get("context_digest", signature) != signature:
            raise PermissionError("context changed")

        def run(current):
            def before_send():
                require_permission(path, current, engine=engine)
                active = inspect_turn(path, current["task"])
                if active["state"] != "running" or time.time() >= active["until"]:
                    raise PermissionError("inactive turn")
            return engine.chat(current["model"], permission["manifest_hash"], messages, before_send=before_send)

        result = execute_turn(core, args["task"], runner=run, messages=messages,
                              expected_revision=args["revision"], engine=engine)
        return result or inspect_turn(path, args["task"])
    if op == "authorize":
        _fields(args, "task", "fingerprint", "pin", "until", "confirmed")
        return authorize_turn(
            core, args["task"],
            fingerprint=args["fingerprint"], pin=args["pin"],
            until=args["until"], confirmed=args["confirmed"], engine=engine,
        )
    if op == "review":
        _fields(args, "task", "attempt", "artifact_digest", "accept", "confirmed")
        return review_turn(
            core, args["task"],
            attempt=args["attempt"], artifact_digest=args["artifact_digest"],
            accept=args["accept"], confirmed=args["confirmed"], engine=engine,
        )
    if op == "cancel":
        _fields(args, "task", "confirmed")
        if args.get("confirmed") is not True:
            raise PermissionError("confirmation required")
        inspect_turn(path, args["task"])
        core.cancel(OWNER, args["task"])
        return inspect_turn(path, args["task"])
    raise ValueError("unsupported dialogueTask operation")
