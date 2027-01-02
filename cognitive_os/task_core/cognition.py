"""Cognitive assets core: epistemic separation, provenance, contradiction, revision, and withdrawal (C7 + C9).

Directly implements cumulative requirements #01, #07, #09, #12, #14, #17:
- Separates raw_evidence, fact, interpretation, opinion, and abstract_experience.
- Never auto-promotes or auto-deletes long-term assets; requires explicit owner confirmation.
- Preserves provenance (optional verified link to an accepted task_core artifact digest),
  explicit contradictions, unknown markers, versioned revisions, and withdrawal/retirement.
- Stored independently under cognition-v1/ so it survives model/engine replacement and cold backups.
"""
import json
import os
import re
import tempfile
import time
from uuid import uuid4

from . import Core, check_hash, digest, identifier, inspection
from ..vault_candidate import plain, syncdir

KINDS = ("raw_evidence", "fact", "interpretation", "opinion", "abstract_experience")
STATUSES = ("active", "conflicting", "unknown", "retracted", "retired")
MAX_BODY_BYTES = 16384


def _store_dir(path):
    return path.parent / "cognition-v1"


def _record_path(path, entry_id):
    if not isinstance(entry_id, str) or not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise ValueError("invalid cognition entry id")
    return _store_dir(path) / (entry_id + ".json")


class _EntryExists(ValueError):
    pass


def _write_record(path, entry_id, record, *, expected=None, parent=None, peer=None, exit_impact=None):
    raw = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    target = _record_path(path, entry_id)
    with inspection.selecting(path):
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        plain(target.parent)
        if peer is not None:
            other = read_entry(path, peer["id"])
            if (other["entry_digest"] != peer["expected"] or not other.get("citation")
                    or other["status"] in ("retired", "retracted") or peer["id"] == entry_id):
                raise PermissionError("conflict evidence changed")
        if parent is not None and read_entry(path, parent["id"])["entry_digest"] != parent["digest"]:
            action = "branching" if record["kind"] == "owner_goal" else "labeling"
            raise PermissionError("goal changed before " + action)
        if expected is not None:
            if read_entry(path, entry_id)["entry_digest"] != expected:
                raise PermissionError("stale entry update")
        elif target.exists() or target.is_symlink():
            raise _EntryExists("entry already exists")
        if exit_impact is not None:
            from .owner_goals import verify_exit_impact
            verify_exit_impact(path, entry_id, exit_impact)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, target)
        syncdir(target.parent)
    return record


def read_entry(path, entry_id):
    record = _read_single(path, entry_id)
    if record["kind"] == "owner_goal":
        from .owner_goals import verify_lineage
        verify_lineage(record, lambda key: _read_single(path, key))
    return record


def _read_single(path, entry_id):
    target = plain(_record_path(path, entry_id))
    info = target.stat()
    if not target.is_file() or info.st_nlink != 1:
        raise ValueError("invalid cognition entry")
    record = json.loads(target.read_bytes())
    expected = record.get("entry_digest")
    body = {k: v for k, v in record.items() if k != "entry_digest"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if (digest(canonical) != expected or record["id"] != entry_id
            or record["status"] not in STATUSES or record["kind"] not in (*KINDS, "owner_goal")):
        raise ValueError("cognition entry tampered")
    if record["kind"] == "owner_goal" or "goal_history" in record:
        from .owner_goals import verify
        verify(record)
    if any(k in body for k in ("status_history", "updated_ns", "status_reason", "conflict_peer")):
        _verify_status_history(body)
    if "edits" in record:
        _verify_edits(body)
    return record


def _seal(body):
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {**body, "entry_digest": digest(canonical)}


def _verify_status_history(body):
    """Rebuild the original record and each later decision up to the current one."""
    prefix = dict(body)
    history = prefix.pop("status_history", None)
    current = dict(status=prefix.pop("status"), at=prefix.pop("updated_ns", None),
                   reason=prefix.pop("status_reason", None))
    if "conflict_peer" in prefix:
        current["peer"] = prefix.pop("conflict_peer")
    if type(history) is not list or not history:
        raise ValueError("missing status decisions")
    for i, step in enumerate([*history, current]):
        last = i == len(history)
        keys = {"status", "at", "reason"} if last else {"status", "at", "reason", "digest"}
        prefix.pop("conflict_peer", None)
        if type(step) is dict and "peer" in step:
            peer = step["peer"]
            if (not i or step.get("status") != "conflicting" or not body.get("citation")
                    or type(peer) is not dict or set(peer) != {"id", "expected"}
                    or type(peer["id"]) is not str or not re.fullmatch(r"[a-f0-9]{32}", peer["id"])
                    or peer["id"] == body["id"]):
                raise ValueError("invalid conflict evidence")
            check_hash(peer["expected"])
            prefix["conflict_peer"] = peer
            keys.add("peer")
        if (type(step) is not dict or set(step) != keys or type(step["at"]) is not int
                or step["status"] not in STATUSES or (not last and step["status"] in ("retracted", "retired"))):
            raise ValueError("invalid status decision")
        prefix["status"] = step["status"]
        if i == 0:
            if step["at"] != body["created_ns"] or step["reason"] is not None:
                raise ValueError("invalid initial status")
        else:
            if (step["status"] == "active" or type(step["reason"]) is not str
                    or not 1 <= len(step["reason"].strip()) <= 512):
                raise ValueError("invalid status transition")
            prefix.update(status_history=history[:i], updated_ns=step["at"], status_reason=step["reason"])
        if not last and _seal(prefix)["entry_digest"] != step["digest"]:
            raise ValueError("broken status history")


def _verify_edits(body):
    """Replay the immutable prefixes of a cited note before any status changes."""
    original = dict(body)
    edits = original.pop("edits")
    if not original.get("citation") or type(edits) is not list or not 1 <= len(edits) <= 33:
        raise ValueError("invalid note history")
    # An existing note may have used all 32 revisions to save feedback.
    # Reserve one final transition solely for withdrawing those labels.
    if len(edits) == 33:
        last = edits[-1]
        if (type(last) is not dict or not last.get("feedback") or not body.get("retrieval")
                or "restored_from" in last or "feedback" in body or last.get("content") != body["content"]):
            raise ValueError("final revision reserved for stopping feedback")
    if original["status"] != "active":
        history = original.pop("status_history", [])
        if not history or history[0]["status"] != "active":
            raise ValueError("missing status history")
        original["status"] = "active"
        original.pop("updated_ns", None)
        original.pop("status_reason", None)
        original.pop("conflict_peer", None)
        if _seal({**original, "edits": edits})["entry_digest"] != history[0]["digest"]:
            raise ValueError("status does not bind revised note")
    for index, edit in enumerate(edits):
        if (type(edit) is not dict or set(edit) - {"feedback", "restored_from"} != {"previous", "content", "reason", "at_ns"}
                or type(edit["content"]) is not str or type(edit["reason"]) is not str
                or not 1 <= len(edit["reason"].strip()) <= 512 or type(edit["at_ns"]) is not int):
            raise ValueError("invalid revision")
        if "restored_from" in edit:
            target = edit["restored_from"]
            restored = edits[index+1] if index+1 < len(edits) else body
            if (type(target) is not int or not 1 <= target <= index or type(restored) is not dict
                    or restored.get("content") != edits[target-1]["content"]
                    or restored["content"] == edit["content"] or "feedback" in restored):
                raise ValueError("invalid restoration")
        original.pop("feedback", None)
        if "feedback" in edit:
            original["feedback"] = edit["feedback"]
        original["content"] = edit["content"]
        if index:
            original["edits"] = edits[:index]
        if _seal(original)["entry_digest"] != edit["previous"]:
            raise ValueError("broken revision history")


def _revise(path, item, args, *, feedback=None, goal=None):
    content, reason = args["content"], args["reason"]
    if item["status"] != "active" or args["confirmed"] is not True:
        raise PermissionError("active note and explicit confirmation required")
    stopping = args.get("operation") == "stop_feedback"
    if stopping and (not item.get("feedback") or not item.get("retrieval") or feedback is not None
                     or content != item["content"]):
        raise PermissionError("no saved labels to stop")
    if (type(content) is not str or not content.strip()
            or (content.strip() == item["content"] and feedback is None and not stopping)
            or len(content.encode()) > MAX_BODY_BYTES or type(reason) is not str
            or not 1 <= len(reason.strip()) <= 512):
        raise ValueError("changed content and reason required")
    body = dict(item)
    expected = body.pop("entry_digest")
    body["edits"] = [*body.get("edits", []), dict(previous=expected, content=item["content"],
                                                 reason=reason.strip(), at_ns=time.time_ns())]
    if "target" in args:
        body["edits"][-1]["restored_from"] = args["target"]
    if "feedback" in body:
        body["edits"][-1]["feedback"] = body.pop("feedback")
    if feedback is not None:
        body["feedback"] = feedback
    body["content"] = content.strip()
    _verify_edits(body)
    return _write_record(path, item["id"], _seal(body), expected=expected, parent=goal)


def record_entry(path, *, kind, content, source_ref, status="active",
                 task_id=None, artifact_digest=None, contradicts=(), supersedes=None,
                 confirmed=False, citation=None, retrieval=None, request=None, lookup_only=False):
    """Record a typed cognitive entry. Promoting to fact or abstract_experience requires confirmed=True."""
    if kind not in KINDS:
        raise ValueError("unsupported cognitive kind")
    if status not in STATUSES:
        raise ValueError("unsupported cognitive status")
    if kind in ("fact", "abstract_experience") and confirmed is not True:
        raise PermissionError(f"explicit owner confirmation required for {kind}")
    if not isinstance(content, str) or not content.strip() or len(content.encode()) > MAX_BODY_BYTES:
        raise ValueError("invalid cognitive content")
    identifier(source_ref)

    if task_id is not None:
        with inspection.readonly(path) as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row or row["state"] != "accepted":
                raise PermissionError("provenance task must be accepted")
            art = Core._artifact(db, task_id, row)
            if artifact_digest is not None:
                check_hash(artifact_digest)
                if art["digest"] != artifact_digest:
                    raise ValueError("provenance artifact digest mismatch")
            artifact_digest = art["digest"]

    if supersedes is not None:
        prev = read_entry(path, supersedes)
        version = prev["version"] + 1
    else:
        version = 1

    contradict_list = list(contradicts)
    for cid in contradict_list:
        read_entry(path, cid)

    if request is not None:
        if confirmed is not True or not citation or type(request) is not str or not re.fullmatch("[0-9a-f]{32}", request):
            raise ValueError("invalid cited note request")
        entry_id = digest(b"cited-note-request-v1:" + request.encode())[:32]
    else:
        entry_id = uuid4().hex
    body = {
        "id": entry_id,
        "kind": kind,
        "status": "conflicting" if contradict_list and status == "active" else status,
        "version": version,
        "content": content.strip(),
        "source_ref": source_ref,
        "task_id": task_id,
        "artifact_digest": artifact_digest,
        "contradicts": contradict_list,
        "supersedes": supersedes,
        "created_ns": time.time_ns(),
    }
    if citation is not None:
        body["citation"] = citation
    if retrieval is not None:
        body["retrieval"] = retrieval
    if not lookup_only:
        try:
            return _write_record(path, entry_id, _seal(body))
        except _EntryExists:
            if request is None:
                raise
    elif request is None:
        raise ValueError("missing decision reference")
    try:
        existing = read_entry(path, entry_id)
    except FileNotFoundError as exc:
        raise ValueError("original decision unavailable") from exc
    first = existing["entry_digest"]
    if existing.get("edits"):
        first = existing["edits"][0]["previous"]
    elif existing.get("status_history"):
        first = existing["status_history"][0]["digest"]
    if _seal(dict(body, created_ns=existing["created_ns"]))["entry_digest"] != first:
        raise PermissionError("note request already bound to another decision")
    if lookup_only:
        return dict(id=entry_id, status=existing["status"], read_only=True,
                    revisions=len(existing.get("edits", [])))
    return existing


def transition_status(path, entry_id, *, new_status, reason, confirmed, expected=None, peer=None):
    """Explicitly retract, retire, or mark unknown/conflicting without deleting history."""
    if confirmed is not True:
        raise PermissionError("explicit confirmation required")
    if new_status not in ("retracted", "retired", "unknown", "conflicting"):
        raise ValueError("unsupported status transition")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 512:
        raise ValueError("reason required")
    cur = read_entry(path, entry_id)
    if cur["kind"] == "owner_goal":
        raise PermissionError("use explicit goal action")
    if expected is not None and cur["entry_digest"] != expected:
        raise PermissionError("stale entry")
    if cur["status"] in ("retracted", "retired"):
        raise PermissionError("terminal entry requires a separate revision")
    body = {k: v for k, v in cur.items() if k != "entry_digest"}
    body["status_history"] = [*cur.get("status_history", []), {
        "status": cur["status"], "reason": cur.get("status_reason"), "digest": cur["entry_digest"],
        "at": cur.get("updated_ns", cur["created_ns"])}]
    if "conflict_peer" in body:
        body["status_history"][-1]["peer"] = body.pop("conflict_peer")
    if peer is not None:
        body["conflict_peer"] = peer
    body["status"] = new_status
    body["status_reason"] = reason.strip()
    body["updated_ns"] = time.time_ns()
    _verify_status_history(body)
    return _write_record(path, entry_id, _seal(body), expected=cur["entry_digest"], peer=peer)


def iter_entries(path, *, kind=None, status=None):
    """Validate one record at a time in stable file order."""
    folder = _store_dir(path)
    if not folder.exists():
        return
    checked = plain(folder)
    for p in sorted(checked.iterdir()):
        if p.suffix == ".json":
            rec = read_entry(path, p.stem)
            if kind is not None and rec["kind"] != kind:
                continue
            if status is not None and rec["status"] != status:
                continue
            yield rec


def list_entries(path, *, kind=None, status=None):
    items = list(iter_entries(path, kind=kind, status=status))
    items.sort(key=lambda r: r["created_ns"])
    return items


def _terms(rule, text):
    if (type(rule) is not dict or set(rule) != {"term", "alias"}
            or any(type(v) is not str or not 1 <= len(v) <= 64 or v.strip() != v
                   or not v.isprintable() or v.casefold() not in text.casefold()
                   for v in rule.values())):
        raise ValueError("both terms must occur in the cited text")
    term, alias = rule["term"].casefold(), rule["alias"].casefold()
    if term == alias:
        raise ValueError("equivalent search terms")
    return term, alias


CELL_METHOD = "bigrams_cells_v1"
SAVED_METHODS = ("bigrams_v1", CELL_METHOD)


def _example_text(record, unit, method=CELL_METHOD):
    """Rules are printable, so a newline keeps matches within one cell."""
    from .document_domain import table_cells
    if method == "bigrams_v1":
        return unit["text"]
    cells = table_cells(record["kind"], unit)
    return unit["text"] if cells is None else "\n".join(cells)


def _frozen_hits(db, path, item, labels, *, method, evaluation=None):
    """Resolve exactly the saved sources for live use and cold validation alike."""
    from . import document_domain as docs, fetch, integer
    if type(labels) is not list or not 4 <= len(labels) <= 20:
        raise ValueError("invalid saved sample size")
    if evaluation is not None:
        if type(evaluation) is not list or not 1 <= len(evaluation) <= 20:
            raise ValueError("invalid evaluation sample size")
        labels = labels + evaluation
    seen = {item["citation"]["content_digest"]}
    hits = {}
    for label in labels:
        if type(label) is not dict or "task" not in label or "index" not in label:
            raise ValueError("invalid saved label")
        identifier(label["task"])
        record = docs.read_record(db, path, *fetch(db, label["task"]))
        index = label["index"]
        integer(index, 0, len(record.get("units", ())) - 1)
        raw = docs._read(docs._obj_path(path, "inputs", record["input_hash"]), record["input_hash"])
        identity = digest(docs.original_bytes(json.loads(raw)))
        unit = record["units"][index]
        example = _example_text(record, unit, method)
        text = example.casefold()
        if (record["retention"] != "long_term" or record["state"] != "accepted" or identity in seen
                or item["retrieval"]["term"].casefold() in text
                or item["retrieval"]["alias"].casefold() not in text):
            raise ValueError("unbound saved label")
        seen.add(identity)
        hits[label["task"], index] = dict(artifact_digest=record["artifact_digest"], text=example,
                                           content_digest=identity,
                                           source_label=record["source_label"], location=unit["location"])
    return hits


def _rule_source(path, item):
    from . import document_domain as docs
    if (item["status"] != "active" or item["kind"] != "interpretation"
            or not item.get("retrieval") or not item.get("citation")):
        raise PermissionError("inactive search suggestion")
    ref = item["citation"]
    source = docs.cite(path, item["task_id"], index=ref["index"], input_hash=ref["input_hash"],
                       artifact_digest=item["artifact_digest"])
    if source["content_digest"] != ref["content_digest"] or type(source["original"]) is not str:
        raise ValueError("unverified source text")
    term, alias = _terms(item["retrieval"], source["original"])
    return source, term, alias


def _compare(path, item, *, focus=None, excluded=(), past_contexts=(), scopes=None, assess=None):
    """One local, explicit comparison. No edits to the index or future queries."""
    from . import document_domain as docs
    source, term, alias = _rule_source(path, item)
    baseline, extra = [], []
    seen = {source["content_digest"], *excluded}
    duplicates = 0
    for doc in docs._records(path):
        if (doc["state"] != "accepted" or doc["retention"] != "long_term"
                or doc["task"] == item["task_id"]):
            continue
        # A new task, source label or version is not another independent sample.
        raw = docs._read(docs._obj_path(path, "inputs", doc["input_hash"]), doc["input_hash"])
        identity = digest(docs.original_bytes(json.loads(raw)))
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        for index, unit in enumerate(doc["units"]):
            example = _example_text(doc, unit)
            text = example.casefold()
            if term not in text and alias not in text:
                continue
            if focus is not None and (term in text or focus.casefold() not in text):
                continue
            if past_contexts and not past_contexts.isdisjoint(_context_keys(example, alias)):
                continue
            if scopes is not None:
                # Retain at most 21 matches per phrase and no source text.
                if term not in text:
                    matched = [bucket for phrase, bucket in scopes.items() if len(bucket) <= 20 and phrase in text]
                    if matched:
                        priority = assess(example)
                        for bucket in matched:
                            bucket.append((identity, priority))
                continue
            result = baseline if term in text else extra
            if len(result) < 21:
                result.append(dict(task=doc["task"], index=index, input_hash=doc["input_hash"],
                                   artifact_digest=doc["artifact_digest"], source_label=doc["source_label"],
                                   version=doc["version"], location=unit["location"], text=example))
    if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
        raise PermissionError("suggestion changed")
    return dict(baseline=baseline[:20], additional=extra[:20], truncated=max(len(baseline), len(extra)) > 20,
                sample_digest=digest(json.dumps(extra[:20], sort_keys=True).encode()),
                duplicate_documents=duplicates, rule_digest=item["entry_digest"], automatic_application=False)


def _trial(path, item, labels, sample_digest, *, reuse=False, evaluation=None, draft=None):
    """Rebuild the classifier from verified local examples. Never filter automatically."""
    if draft is not None:
        _rule_source(path, item)
        with inspection.readonly(path) as db:
            hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
        result = _classify(item, hits, labels, draft=draft)
        if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
            raise PermissionError("suggestion changed")
        return result
    comparison = _compare(path, item)
    if not reuse and sample_digest != comparison["sample_digest"]:
        raise PermissionError("comparison changed")
    if comparison["truncated"] or type(labels) is not list or not 4 <= len(labels) <= 20:
        raise ValueError("need a bounded complete sample")
    hits = {(h["task"], h["index"]): h for h in comparison["additional"]}
    result = _classify(item, hits, labels)
    if evaluation is not None:
        result = _evaluate(path, item, hits, labels, evaluation, result)

    if reuse:
        _reuse_predictions(item, hits, labels, result)

    if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
        raise PermissionError("suggestion changed")
    return result


def _reuse_predictions(item, hits, labels, result):
    # Keep the original bigram rows and counts for existing readers. Match
    # by source, since one method may omit a duplicate the other can score.
    words = _classify(item, hits, labels, whole_words=True)
    remaining = {(r["task"], r["index"]): r for r in words["rows"]}
    for row in result["rows"]:
        row["predictions"] = {"bigrams": row["predicted"]}
        peer = remaining.pop((row["task"], row["index"]), None)
        if peer is not None:
            row["predictions"]["words"] = peer["predicted"]
    result.update(selected=_select_method(result, words), selection_costs=_selection_costs(result, words),
                  selection_correct=dict(bigrams=result["correct"], words=words["correct"]),
                  words_only=[dict(r, predictions={"words": r["predicted"]}) for r in remaining.values()])
    return result


def _reuse_page(path, item, args):
    """Keep the training set fixed and page only additional long-term matches."""
    from . import document_domain as docs, integer
    page = args["page"]
    integer(page)
    source, term, alias = _rule_source(path, item)
    labels = item["feedback"]["labels"]
    with inspection.readonly(path) as db:
        hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
    seen = {source["content_digest"], *(h["content_digest"] for h in hits.values())}
    training = {key for h in hits.values() for key in _context_keys(h["text"], alias)}
    sources = []
    total = repeated = 0
    start = (page - 1) * 20
    for doc in docs._records(path):
        if doc["state"] != "accepted" or doc["retention"] != "long_term":
            continue
        raw = docs._read(docs._obj_path(path, "inputs", doc["input_hash"]), doc["input_hash"])
        identity = digest(docs.original_bytes(json.loads(raw)))
        if identity in seen:
            continue
        seen.add(identity)
        for index, unit in enumerate(doc["units"]):
            text = _example_text(doc, unit)
            folded = text.casefold()
            if term in folded or alias not in folded:
                continue
            if not sources or sources[-1][0] != doc["task"]:
                sources.append((doc["task"], doc["input_hash"], doc["artifact_digest"]))
            if all(key in training for key in _context_keys(text, alias)):
                repeated += 1
                continue
            if start <= total < start + 20:
                hits[doc["task"], index] = dict(text=text, location=unit["location"],
                                               source_label=doc["source_label"])
            total += 1
    stamp = digest(json.dumps([item["entry_digest"], sources, total, repeated]).encode())
    if (page != 1 or "snapshot" in args) and args.get("snapshot") != stamp:
        raise PermissionError("reuse sources changed")
    pages = max(1, (total + 19) // 20)
    if page > pages:
        raise ValueError("invalid reuse page")
    result = _reuse_predictions(item, hits, labels, _classify(item, hits, labels))
    if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
        raise PermissionError("suggestion changed")
    return dict(result, total=total, page=page, pages=pages, snapshot=stamp, repeated=repeated)


def _selection_costs(bigrams, words):
    """Sensitivity check only. Charge one for abstention, double one kind of error."""
    policies = {}
    for penalty in ("missed", "false_positive"):
        costs = {method: _loss(trial, penalty)
                 for method, trial in (("bigrams", bigrams), ("words", words))}
        policies[penalty] = dict(costs=costs, method="words" if costs["words"] < costs["bigrams"] else "bigrams")
    return policies


def _loss(counts, penalty):
    return counts["uncertain"] + counts["missed"] + counts["false_positive"] + counts[penalty]


def _nested_selection(path, item):
    """Estimate the selection procedure, without reusing the test fold for selection."""
    _rule_source(path, item)
    feedback = item["feedback"]
    labels = feedback["labels"]
    with inspection.readonly(path) as db:
        hits = _frozen_hits(db, path, item, labels, method=feedback["method"])
    for whole in (False, True):
        _classify(item, hits, labels, whole_words=whole, validate_only=True)
    positives = sum(r["relevant"] for r in labels)
    if min(positives, len(labels) - positives) < 3:
        raise ValueError("need three documents per class for nested selection")
    counts = {name: dict(correct=0, missed=0, false_positive=0, uncertain=0)
              for name in ("bigrams", "words", "selected")}
    weighted = {penalty: dict(counts=dict.fromkeys(counts["selected"], 0), changed=0)
                for penalty in ("missed", "false_positive")}
    cases = []
    positions = {(r["task"], r["index"]): i for i, r in enumerate(labels)}
    for index, outer in enumerate(labels):
        inner = labels[:index] + labels[index+1:]
        trials = {key: _classify(item, hits, inner, whole_words=key == "words", explain=positions)
                  for key in ("bigrams", "words")}
        chosen = _select_method(trials["bigrams"], trials["words"])
        policies = _selection_costs(trials["bigrams"], trials["words"])
        # The remaining unlabelled row is scored only after the method is fixed.
        predictions, neighbors = {}, {}
        for key, trial in trials.items():
            held, = (r for r in trial["rows"] if not r["held_out"])
            predictions[key] = held["predicted"]
            neighbors[key] = held["neighbors"]
        predictions["selected"] = predictions[chosen]
        outcomes = {key: _metric(value, outer["relevant"]) for key, value in predictions.items()}
        for name, metric in outcomes.items():
            counts[name][metric] += 1
        for penalty, policy in policies.items():
            totals = weighted[penalty]
            totals["counts"][outcomes[policy["method"]]] += 1
            totals["changed"] += policy["method"] != chosen
        cases.append(dict(position=index, method=chosen, neighbors=neighbors, predicted=predictions[chosen], selection_costs=policies,
                          inner_correct={k: t["correct"] for k, t in trials.items()}, outcomes=outcomes))
    if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
        raise PermissionError("suggestion changed")
    for penalty, totals in weighted.items():
        totals["loss"] = _loss(totals["counts"], penalty)
        totals["default_loss"] = _loss(counts["selected"], penalty)
    return dict(scope="nested_saved_labels", training=len(labels), counts=counts, cases=cases, weighted=weighted,
                automatic_application=False)


def _select_method(baseline, words):
    # Both counts are leave-one-document-out on the same frozen training labels.
    return "words" if words["correct"] > baseline["correct"] else "bigrams"


def _features(text, alias, whole_words):
    words = re.findall(r"\w+", text.casefold().replace(alias, " "))
    if whole_words:
        return set(words)
    return {word[i:i+2] for word in words for i in range(len(word)-1)}


def _context_keys(text, alias):
    # Use the very same representations as selection. Keep only fixed-size
    # fingerprints after each historical example has been checked.
    for mode in (False, True):
        features = sorted(_features(text, alias, mode))
        yield mode, digest(json.dumps(features, separators=(",", ":")).encode())


def _past_training(db, path, item):
    """Resolve prior training rows even when a later sample kept another row of the file."""
    seen = {(r["task"], r["index"], CELL_METHOD) for r in item["feedback"]["labels"]}
    originals, contexts = set(), set()
    alias = item["retrieval"]["alias"].casefold()
    for version in reversed(item.get("edits", [])):
        feedback = version.get("feedback")
        if not feedback:
            continue
        method = feedback["method"]
        if all((r["task"], r["index"], method) in seen for r in feedback["labels"]):
            continue
        prior = _frozen_hits(db, path, item, feedback["labels"], method=method)
        for (task, index), hit in prior.items():
            if (task, index, method) not in seen:
                originals.add(hit["content_digest"])
                contexts.update(_context_keys(hit["text"], alias))
                seen.add((task, index, method))
    return originals, contexts


def _evaluate(path, item, hits, labels, evaluation, baseline):
    """Select using saved labels only. Never feed evaluation labels back into fitting."""
    words = _classify(item, hits, labels, whole_words=True)
    selected = _select_method(baseline, words)
    if type(evaluation) is not list or not 1 <= len(evaluation) <= len(hits)-len(labels):
        raise ValueError("missing evaluation documents")
    # Validate both representations, including cross-set duplicate features and documents.
    for mode in (False, True):
        _classify(item, hits, labels + evaluation, whole_words=mode, validate_only=True)
    if any("feedback" in version for version in item.get("edits", [])):
        with inspection.readonly(path) as db:
            prior, contexts = _past_training(db, path, item)
            if prior:
                verified = _frozen_hits(db, path, item, labels, method=CELL_METHOD, evaluation=evaluation)
                alias = item["retrieval"]["alias"].casefold()
                for row in evaluation:
                    hit = verified[row["task"], row["index"]]
                    if hit["content_digest"] in prior or not contexts.isdisjoint(_context_keys(hit["text"], alias)):
                        raise PermissionError("previous training original or context")
    # Rows follow the submitted order. The caller already has the source
    # references and text for this sample and need not receive them again.
    cases = [{} for _ in evaluation]
    results = {}
    for method, trial in (("bigrams", baseline), ("words", words)):
        predictions = {(r["task"], r["index"]): r["predicted"] for r in trial["rows"] if not r["held_out"]}
        counts = dict(correct=0, missed=0, false_positive=0, uncertain=0)
        for case, label in zip(cases, evaluation):
            value = predictions[label["task"], label["index"]]
            case[method] = _metric(value, label["relevant"])
            counts[case[method]] += 1
        results[method] = dict(counts, selection_correct=trial["correct"])
    # Exercise the editor itself with unseen contexts, without adding evaluation
    # labels to training. Never truncate long passages into a different example.
    editor = {name: dict(correct=0, missed=0, false_positive=0, uncertain=0)
              for name in ("nearest", "bayes", "advice")}
    skipped = 0
    for case, label in zip(cases, evaluation):
        text = hits[label["task"], label["index"]]["text"]
        if len(text) > 1000:
            skipped += 1
            continue
        check = _classify(item, hits, labels, draft=text)
        check["advice"] = {"expand": True, "other_meaning": False, "clarify": None}[check["advice"]]
        for key, counts in editor.items():
            case[key] = _metric(check[key], label["relevant"])
            counts[case[key]] += 1
    return dict(selected=selected, results=results, cases=cases, training=len(labels), evaluated=len(evaluation),
                selection_costs=_selection_costs(baseline, words),
                editor=editor, editor_skipped=skipped, automatic_application=False)


def _compare_versions(path, item, args):
    """Compare consecutive active training sets without reinstating an earlier version."""
    _rule_source(path, item)
    edit = item["edits"][-1] if item.get("edits") else {}
    current, previous = item["feedback"], edit.get("feedback", {})
    if (args["confirmed"] is not True or edit.get("previous") != args["previous"]
            or current["method"] != CELL_METHOD or previous.get("method") != CELL_METHOD):
        raise PermissionError("confirm adjacent training versions")
    if args["operation"] == "compare_draft":
        if type(args["draft"]) is not str:
            raise ValueError("text required")
        with inspection.readonly(path) as db:
            def advise(feedback):
                labels = feedback["labels"]
                hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
                return _classify(item, hits, labels, draft=args["draft"])
            before, after = advise(previous), advise(current)
        if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
            raise PermissionError("suggestion changed")
        return dict(before=before, after=after, automatic_application=False)
    evaluation = args["evaluation"]
    if type(evaluation) is not list:
        raise ValueError("missing evaluation")
    with inspection.readonly(path) as db:
        samples = [(f["labels"], _frozen_hits(db, path, item, f["labels"], method=CELL_METHOD,
                                             evaluation=evaluation)) for f in (current, previous)]

    def measure(labels, hits):
        # Both versions inherit all exclusions, including retired training examples.
        score = _evaluate(path, item, hits, labels, evaluation, _classify(item, hits, labels))
        method = score["selected"]
        counts = score["results"][method]
        summary = dict(training=len(labels), selected=method,
                       **{k: counts[k] for k in ("correct", "missed", "false_positive", "uncertain")})
        return summary, [case[method] for case in score["cases"]], [case.get("advice") for case in score["cases"]]

    (after, new, new_advice), (before, old, old_advice) = (measure(*sample) for sample in samples)
    if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
        raise PermissionError("suggestion changed")
    cases = [dict(before=a, after=b) for a, b in zip(old, new, strict=True)]
    # Judge the editor separately. Long passages are outside the editor contract
    # for both versions and must not count as uncertain advice.
    advice = [dict(before=a, after=b) for a, b in zip(old_advice, new_advice, strict=True)]

    def changes(rows):
        return dict(cases=rows,
                    gained=sum(c["after"] == "correct" and c["before"] != "correct" for c in rows),
                    lost=sum(c["before"] == "correct" and c["after"] != "correct" for c in rows))

    return dict(before=before, after=after, evaluated=len(evaluation), automatic_application=False,
                editor=dict(skipped=old_advice.count(None), **changes(advice)), **changes(cases))


def _evaluation_report(item, evaluation, score):
    """Aggregate only. Bind each held-out judgment to its own outcome regardless of UI order."""
    pairs = sorted(zip(evaluation, score["cases"], strict=True), key=lambda pair: pair[0]["task"])
    inputs = dict(version=item["entry_digest"], cases=pairs)
    receipt = digest(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode())
    report = dict(schema="owner-retrieval-evaluation:1", scope="selected_sample_only",
                  evidence_digest=receipt, **{k: score[k] for k in (
                      "training", "evaluated", "selected", "results", "editor",
                      "editor_skipped", "automatic_application")})
    payload = json.dumps(report, indent=2, sort_keys=True)
    return dict(payload=payload, digest=digest(payload.encode()))


def _metric(outcome, truth):
    return ("uncertain" if outcome is None else "correct" if truth == outcome
            else "missed" if truth else "false_positive")


def _draft_check(training, tokens):
    """One-shot editor advice. No network, persistent adaptation or prompt generation."""
    from collections import Counter
    from math import fsum, log, isclose
    if not tokens or any(tokens == sample for sample, _ in training.values()):
        raise ValueError("provide a distinct draft with context")
    counts = {True: Counter(), False: Counter()}
    for sample, relevant in training.values():
        counts[relevant].update(sample)
    vocabulary = set(counts[True]) | set(counts[False])
    observed = sorted(tokens & vocabulary)
    # Equal class priors, Laplace smoothing, one observation per distinct bigram.
    def likelihood(label):
        bag = counts[label]
        denominator = sum(bag.values()) + len(vocabulary)
        return fsum(log((bag[token] + 1) / denominator) for token in observed)

    scores = {label: likelihood(label) for label in counts}
    bayes = None if isclose(scores[True], scores[False]) else scores[True] > scores[False]
    return bayes, len(observed)


def _training(item, hits, labels, whole_words):
    from . import integer
    alias = item["retrieval"]["alias"].casefold()

    def features(text):
        return _features(text, alias, whole_words)

    training = {}
    documents = set()
    distinct = set()
    for label in labels:
        if type(label) is not dict or set(label) != {"task", "index", "artifact_digest", "relevant"}:
            raise ValueError("invalid label")
        identifier(label["task"])
        integer(label["index"], lower=0)
        key = label["task"], label["index"]
        hit = hits.get(key)
        if (not hit or type(label["relevant"]) is not bool or key[0] in documents
                or label["artifact_digest"] != hit["artifact_digest"]):
            raise ValueError("unverified or repeated document")
        tokens = frozenset(features(hit["text"]))
        if not tokens or tokens in distinct:
            raise ValueError("insufficient distinct contexts")
        documents.add(key[0])
        distinct.add(tokens)
        training[key] = (tokens, label["relevant"])
    positives = sum(y for _, y in training.values())
    if min(positives, len(training) - positives) < 2:
        raise ValueError("need two examples of each class")

    return training, documents, distinct, positives


def _nearest(training, key, tokens, evidence=None, explain=None):
    best = {True: 0, False: 0}
    for ref, (sample, relevant) in training.items():
        if key[0] == ref[0]:
            continue
        common = len(tokens & sample)
        total = len(tokens) + len(sample) - common
        score = common / total
        if evidence is not None and common and score >= best[relevant]:
            group = "relevant" if relevant else "unrelated"
            if score > best[relevant]:
                evidence[group] = []
            evidence[group].append(dict(position=explain[ref], common=common, total=total))
        best[relevant] = max(best[relevant], score)
    if best[True] == best[False]:
        return None
    return best[True] > best[False]


def _classify(item, hits, labels, *, whole_words=False, validate_only=False, draft=None, explain=None):
    alias = item["retrieval"]["alias"].casefold()

    def features(text):
        return _features(text, alias, whole_words)

    training, documents, distinct, positives = _training(item, hits, labels, whole_words)
    if validate_only:
        return

    if draft is not None:
        if (type(draft) is not str or not 1 <= len(draft) <= 1000 or alias not in draft.casefold()
                or item["retrieval"]["term"].casefold() in draft.casefold()):
            raise ValueError("ambiguous alias required")
        tokens = frozenset(features(draft))
        bayes, overlap = _draft_check(training, tokens)
        # Positions refer only to the frozen version used for this draft.
        # Return counts, never the draft, feature strings or source text.
        explain = {key: pos for pos, key in enumerate(training)}
        neighbors = {}
        nearest = _nearest(training, (None, None), tokens, neighbors, explain)
        # Guard against incidental fragments in otherwise unrelated draft text.
        # A conservative editor policy, not a calibrated confidence estimate.
        enough = 4 * overlap >= len(tokens)
        advice = ("expand" if nearest else "other_meaning") if (
            enough and nearest is not None and nearest == bayes) else "clarify"
        return dict(nearest=nearest, neighbors=neighbors, bayes=bayes, overlap=overlap, total=len(tokens), advice=advice,
                    automatic_application=False)

    counts = dict(correct=0, missed=0, false_positive=0, uncertain=0)
    rows = []
    for key, hit in hits.items():
        if key[0] in documents and key not in training:
            continue
        tokens = frozenset(features(hit["text"]))
        if key not in training and tokens in distinct:
            continue
        # Only explain the outer comparison, never return original text
        # or task identifiers with the nested report.
        evidence = {} if explain is not None and key not in training else None
        outcome = _nearest(training, key, tokens, evidence, explain)
        if key in training:
            truth = training[key][1]
            counts[_metric(outcome, truth)] += 1
        rows.append(dict(task=key[0], index=key[1], predicted=outcome, held_out=key in training,
                         source_label=hit["source_label"], location=hit["location"], text=hit["text"]))
        if evidence is not None:
            rows[-1]["neighbors"] = evidence
    return dict(counts, baseline_false_positive=len(training)-positives, samples=len(training),
                rows=rows, automatic_application=False)


def _start_sample(path, item, args):
    """Train on a deliberate, bounded selection when the full comparison cannot fit."""
    if item.get("feedback") or args["confirmed"] is not True:
        raise PermissionError("new owner sample required")
    _rule_source(path, item)
    labels = args["labels"]
    with inspection.readonly(path) as db:
        hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
    _classify(item, hits, labels, validate_only=True)
    return _revise(path, item, dict(args, content=item["content"]),
                   feedback=dict(method=CELL_METHOD, labels=labels))


def _check_hit(path, item, args):
    """Use one selected non-training source without scanning the rest of the library."""
    from . import document_domain as docs, fetch, integer
    _, term, alias = _rule_source(path, item)
    labels = item["feedback"]["labels"]
    task, index = args["task"], args["index"]
    identifier(task)
    integer(index, 0)
    with inspection.readonly(path) as db:
        hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
        record = docs.read_record(db, path, *fetch(db, task))
        if (record["state"] != "accepted" or record["retention"] != "long_term"
                or record["input_hash"] != args["input_hash"]
                or record["artifact_digest"] != args["artifact_digest"]
                or index >= len(record.get("units", ()))):
            raise PermissionError("current accepted long-term unit required")
        raw = docs._read(docs._obj_path(path, "inputs", record["input_hash"]), record["input_hash"])
        identity = digest(docs.original_bytes(json.loads(raw)))
        if identity == item["citation"]["content_digest"] or any(
                h["content_digest"] == identity for h in hits.values()):
            raise PermissionError("source or training document")
        unit = record["units"][index]
        example = _example_text(record, unit)
        text = example.casefold()
        if term in text or alias not in text:
            raise ValueError("not an additional alias match")
        hits[task, index] = dict(text=example, location=unit["location"],
                                 artifact_digest=record["artifact_digest"], source_label=record["source_label"])
    if args["operation"] == "append_hit":
        if (args["confirmed"] is not True or type(args["relevant"]) is not bool
                or args["content_digest"] != identity or len(labels) >= 20):
            raise PermissionError("explicit label on an independent original required")
        # The owner explicitly expands the training set. This original can no
        # longer be counted as an independent evaluation in the new version.
        addition = {k: args[k] for k in ("task", "index", "artifact_digest", "relevant")}
        updated = [*labels, addition]
        _classify(item, hits, updated, validate_only=True)
        return _revise(path, item, dict(args, content=item["content"]),
                       feedback=dict(method=CELL_METHOD, labels=updated))
    result = _classify(item, hits, labels)
    if args["operation"] == "evaluate_hit":
        label = {k: args[k] for k in ("task", "index", "artifact_digest", "relevant")}
        score = _evaluate(path, item, hits, labels, [label], result)
        if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
            raise PermissionError("suggestion changed")
        return dict(task=task, index=index, content_digest=identity, automatic_application=False,
                    selected=score["selected"], metrics=score["cases"][0])
    words = _classify(item, hits, labels, whole_words=True)
    if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
        raise PermissionError("suggestion changed")
    selected = _select_method(result, words)
    predictions = {}
    for name, trial in (("bigrams", result), ("words", words)):
        for row in trial["rows"]:
            if not row["held_out"]:
                predictions[name] = row["predicted"]
    return dict(task=task, index=index, content_digest=identity, automatic_application=False,
                duplicate_features="bigrams" not in predictions, predicted=predictions.get("bigrams"),
                selected=selected, predictions=predictions, training=len(labels),
                selection_correct=dict(bigrams=result["correct"], words=words["correct"]))


def _goal_phrases(content, alias):
    """Keep literal goal words and adjacent Han pairs. Never infer new goal text."""
    choices = {}
    for match in re.finditer(r"[㐀-鿿]+|[^\W_㐀-鿿]+", content):
        word = match[0]
        fragments = [word] if 2 <= len(word) <= 80 else []
        if re.match(r"[㐀-鿿]", word):
            fragments.extend(word[i:i+2] for i in range(len(word)-1))
        for phrase in fragments:
            key = phrase.casefold()
            if key != alias:
                choices.setdefault(key, phrase)
            if len(choices) == 64:
                return choices
    return choices


def _priority(a, b):
    if a is not None and a == b:
        return None
    return 0 if None not in (a, b) else 1 if a != b else 2


def _next_example(path, item, args):
    """One owner-triggered query by committee. Never save an inferred label."""
    goal = read_entry(path, args["goal"])
    suggest = args["operation"] == "suggest_focus"
    focus = None if suggest else args["focus"]
    if (goal["kind"] != "owner_goal" or goal["status"] != "active"
            or goal["entry_digest"] != args["goal_digest"]):
        raise PermissionError("active goal version required")
    if not suggest and (type(focus) is not str or not 1 <= len(focus.strip()) <= 80 or focus != focus.strip()
            or focus.casefold() not in goal["content"].casefold()):
        raise ValueError("choose a literal phrase from this goal")
    labels = item["feedback"]["labels"]
    with inspection.readonly(path) as db:
        hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
        prior, contexts = _past_training(db, path, item)
    for hit in hits.values():
        contexts.update(_context_keys(hit["text"], item["retrieval"]["alias"].casefold()))
    if suggest:
        phrases = _goal_phrases(goal["content"], item["retrieval"]["alias"].casefold())
        scopes = {phrase: [] for phrase in phrases}
        alias = item["retrieval"]["alias"].casefold()
        models = [_training(item, hits, labels, mode)[0] for mode in (False, True)]

        def assess(text):
            pairs = _features(text, alias, False)
            if not pairs:
                return None
            # Training originals and duplicate feature sets were excluded before scoring.
            return _priority(_nearest(models[0], (None, None), pairs),
                             _nearest(models[1], (None, None), _features(text, alias, True)))

        _compare(path, item, scopes=scopes, assess=assess, past_contexts=contexts,
                 excluded=prior | {h["content_digest"] for h in hits.values()})
        with inspection.selecting(path):
            for record in (item, goal):
                if read_entry(path, record["id"])["entry_digest"] != record["entry_digest"]:
                    raise PermissionError("goal or interpretation changed")
        options = []
        for key, rows in scopes.items():
            eligible = [(source, priority) for source, priority in rows if priority is not None]
            if eligible and len(rows) <= 20:
                options.append(dict(focus=phrases[key], matches=len(rows), originals=len({v[0] for v in rows}),
                                    eligible=len(eligible), eligible_originals=len({v[0] for v in eligible}),
                                    disagreements=sum(priority == 0 for _, priority in eligible)))
        options.sort(key=lambda opt: (-opt["eligible_originals"], -opt["disagreements"],
                                      opt["matches"], -len(opt["focus"])))
        return dict(choices=options[:8], checked=len(scopes), broad=sum(len(v)>20 for v in scopes.values()),
                    automatic_application=False)
    # Keep all verified training examples even if they do not contain the
    # goal phrase. Bound only the new alias-only matches in the chosen scope.
    sample = _compare(path, item, focus=focus, past_contexts=contexts,
                      excluded=prior | {h["content_digest"] for h in hits.values()})
    if sample["truncated"]:
        raise ValueError("narrow the goal phrase")
    hits.update({(h["task"], h["index"]): h for h in sample["additional"]})
    stamp = digest(json.dumps([item["entry_digest"], goal["entry_digest"], focus,
                               sample["sample_digest"]], sort_keys=True).encode())

    def votes(words):
        trial = _classify(item, hits, labels, whole_words=words)
        return {(r["task"], r["index"]): r["predicted"] for r in trial["rows"] if not r["held_out"]}

    pairs, words = votes(False), votes(True)
    choices = []
    for key in pairs.keys() & words.keys():
        hit = hits[key]
        # Contexts without any bigram cannot be added to the training set.
        context = hit["text"].casefold().replace(item["retrieval"]["alias"].casefold(), " ")
        if not re.search(r"\w{2}", context) or focus.casefold() not in hit["text"].casefold():
            continue
        a, b = pairs[key], words[key]
        priority = _priority(a, b)
        if priority is None:
            continue
        choices.append((priority, hit["input_hash"], hit["index"], key))
    rank = 1
    if "rank" in args or "pool_digest" in args:
        from . import integer
        rank = args.get("rank")
        integer(rank, 1, len(choices))
        if args.get("pool_digest") != stamp:
            raise PermissionError("candidate pool changed")
    result = dict(candidate=None, eligible=len(choices), sample_digest=stamp, pool_digest=stamp, rank=rank,
                  automatic_application=False)
    if choices:
        priority, _, _, key = sorted(choices)[rank - 1]
        if rank > 1:
            result["sample_digest"] = digest(json.dumps([stamp, rank, key]).encode())
        result.update(candidate=hits[key], reason=("disagree", "one_uncertain", "both_uncertain")[priority])
    with inspection.selecting(path):
        for record in (item, goal):
            if read_entry(path, record["id"])["entry_digest"] != record["entry_digest"]:
                raise PermissionError("goal or interpretation changed")
        return result


def _label_example(path, item, args):
    """Append one human judgment, bound to the exact suggestion and active goal."""
    if args["confirmed"] is not True or type(args["relevant"]) is not bool:
        raise PermissionError("explicit owner label required")
    result = _next_example(path, item, args)
    hit = result["candidate"]
    if (not hit or args["sample_digest"] != result["sample_digest"]
            or type(args["index"]) is not int
            or any(args[key] != hit[key] for key in ("task", "index", "artifact_digest"))):
        raise PermissionError("suggestion changed")
    label = {k: args[k] for k in ("task", "index", "artifact_digest", "relevant")}
    labels = [*item["feedback"]["labels"], label]
    with inspection.readonly(path) as db:
        hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
    _classify(item, hits, labels, validate_only=True)
    goal = dict(id=args["goal"], digest=args["goal_digest"])
    return _revise(path, item, dict(args, content=item["content"]), goal=goal,
                   feedback=dict(method=CELL_METHOD, labels=labels, goal=goal))


def _review_label(path, item, args):
    """Resolve or correct one frozen example without resampling unrelated documents."""
    from . import document_domain as docs, integer
    _rule_source(path, item)
    historical = args["operation"] == "past_label"
    if historical:
        edits = item.get("edits", [])
        version = args["version"]
        integer(version, 1, len(edits))
        edit = edits[version-1]
        saved = edit.get("feedback", {})
        if edit["previous"] != args["previous"] or saved.get("method") not in SAVED_METHODS:
            raise PermissionError("unavailable feedback revision")
    else:
        saved = item["feedback"]
    labels = list(saved["labels"])
    pos = args["position"]
    integer(pos, 0, len(labels)-1)
    label = labels[pos]
    with inspection.readonly(path) as db:
        hits = _frozen_hits(db, path, item, labels, method=saved["method"])
    _classify(item, hits, labels, validate_only=True)
    identity = hits[label["task"], label["index"]]["content_digest"]
    source = docs.inspect(path, label["task"])
    citation = docs.cite(path, label["task"], index=label["index"], input_hash=source["input_hash"],
                         artifact_digest=label["artifact_digest"])
    if (citation["content_digest"] != identity
            or read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]):
        raise PermissionError("label or source changed")
    if historical:
        return dict(citation=citation, relevant=label["relevant"], position=pos, version=version,
                    previous=edit["previous"], read_only=True)
    if args["operation"] == "review_label":
        return dict(citation=citation, relevant=label["relevant"], position=pos,
                    can_flip=sum(other["relevant"] == label["relevant"] for other in labels) > 2)
    if (args["confirmed"] is not True or type(args["relevant"]) is not bool
            or args["relevant"] == label["relevant"] or args["content_digest"] != identity):
        raise PermissionError("confirmed correction to this source required")
    labels[pos] = dict(label, relevant=args["relevant"])
    _classify(item, hits, labels, validate_only=True)
    return _revise(path, item, dict(args, content=item["content"]), feedback=dict(saved, labels=labels))


def _feedback_receipt(path, args):
    """Match the exact transition, even after a later edit. Never reapply it."""
    from .control import _fields
    correcting = args["operation"] == "check_correction"
    extra = ("position", "relevant", "content_digest") if correcting else ()
    starting = args["operation"] == "check_sample_start"
    replacing = args["operation"] == "check_alias_labels"
    adding = args["operation"] == "check_hit_append"
    if starting or replacing:
        extra = ("labels",)
    if adding:
        extra = ("task", "index", "artifact_digest", "relevant", "input_hash", "content_digest")
    appending = args["operation"] == "check_goal_label"
    if appending:
        extra = ("task", "index", "artifact_digest", "relevant", "goal", "goal_digest")
    _fields(args, "id", "expected", "reason", *extra)
    check_hash(args["expected"])
    reason = args["reason"]
    if type(reason) is not str or not 1 <= len(reason.strip()) <= 512:
        raise ValueError("reason required")
    item = read_entry(path, args["id"])
    edits = item.get("edits", [])
    for version, edit in enumerate(edits, 1):
        if edit["previous"] != args["expected"]:
            continue
        saved = edit.get("feedback")
        after = edits[version] if version < len(edits) else item
        if ((not replacing and (saved is None) != starting) or edit["reason"] != reason.strip() or after["content"] != edit["content"]
                or item["status"] != "active"):
            break
        if starting or replacing or adding or appending:
            # Verify the recorded outcome, independent of the search window.
            if starting or replacing:
                labels = args["labels"]
            else:
                if type(args["index"]) is not int or type(args["relevant"]) is not bool:
                    break
                label = {k: args[k] for k in ("task", "index", "artifact_digest", "relevant")}
                labels = [*saved["labels"], label]
            outcome = dict(method=CELL_METHOD, labels=labels)
            if appending:
                outcome["goal"] = goal = dict(id=args["goal"], digest=args["goal_digest"])
            if after.get("feedback") != outcome:
                break
            if appending:
                from . import owner_goals
                history = read_entry(path, goal["id"]).get("goal_history", [])
                if not any(step["action"] != "exit" and
                           owner_goals._entry(goal["id"], history[:n])["entry_digest"] == goal["digest"]
                           for n, step in enumerate(history, 1)):
                    break
            if adding:
                from . import document_domain as docs
                citation = docs.cite(path, args["task"], index=args["index"],
                                     input_hash=args["input_hash"], artifact_digest=args["artifact_digest"])
                if citation["content_digest"] != args["content_digest"]:
                    break
            _rule_source(path, item)
            with inspection.readonly(path) as db:
                hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD)
            _classify(item, hits, labels, validate_only=True)
        elif correcting:
            check_hash(args["content_digest"])
            pos = args["position"]
            past = _review_label(path, item, dict(operation="past_label", version=version,
                                 previous=edit["previous"], position=pos))
            if (type(args["relevant"]) is not bool or args["relevant"] == past["relevant"]
                    or past["citation"]["content_digest"] != args["content_digest"]):
                break
            labels = list(saved["labels"])
            labels[pos] = dict(labels[pos], relevant=args["relevant"])
            if after.get("feedback") != dict(saved, labels=labels):
                break
        elif "feedback" in after:
            break
        return dict(id=item["id"], previous=edit["previous"], version=version + 1,
                    later=len(edits) - version, read_only=True)
    raise PermissionError("matching feedback revision unavailable")


def _find_notes(path, args):
    """Search live cited bodies. Never persist a second index or return old text."""
    from . import integer
    from ..file_retrieval import query_text, matches
    query = query_text(args["query"])
    page = args.get("page", 1)
    integer(page)
    kind = args.get("kind", "all")
    if kind not in ("all", "fact", "interpretation", "opinion"):
        raise ValueError("unknown note type")

    def catalog(*, bodies=False):
        with inspection.selecting(path):
            rows = [(n["created_ns"], n["id"], n["entry_digest"], n["content"] if bodies else None)
                    for n in iter_entries(path, status="active")
                    if n.get("citation") and kind in ("all", n["kind"])]
        rows.sort(reverse=True)
        return ([dict(id=key, expected=stamp) for _, key, stamp, _ in rows],
                [dict(text=text) for _, _, _, text in rows] if bodies else None)

    refs, units = catalog(bodies=True)
    stamp = digest(json.dumps([query, kind, refs], sort_keys=True).encode())
    if (page != 1 or "snapshot" in args) and args.get("snapshot") != stamp:
        raise PermissionError("note selection changed")
    indices, _ = matches(units, query)
    del units
    pages = max(1, (len(indices)+19)//20)
    if page > pages:
        raise ValueError("invalid note page")
    if refs != catalog()[0]:
        raise PermissionError("notes changed during search")
    return dict(items=[refs[i] for i in indices[(page-1)*20:page*20]],
                total=len(indices), pages=pages, snapshot=stamp)


def command(path, args):
    """Local owner notes only. No free-form provenance, arbitrary task or auto-promotion."""
    from . import document_domain as docs
    from .control import _fields
    if not docs.enabled(path) or type(args) is not dict:
        raise PermissionError("document workspace required")
    op = args.get("operation")
    if type(op) is str and op.startswith("goal_"):
        from . import owner_goals
        return owner_goals.command(path, args)
    if op == "list":
        _fields(args)
        return {"notes": [r for r in list_entries(path) if r.get("citation")]}
    if op in ("check_correction", "check_feedback_stop", "check_goal_label",
              "check_sample_start", "check_hit_append", "check_alias_labels"):
        return _feedback_receipt(path, args)
    if op == "find_notes":
        _fields(args, "query", optional=("kind", "page", "snapshot"))
        return _find_notes(path, args)
    if op == "resolve_alias":
        from ..goal_binding import exact_aliases
        _fields(args, "query")

        def candidates():
            rules = {n["id"]: n for n in list_entries(path, kind="interpretation", status="active")
                     if n.get("citation") and n.get("retrieval")}
            catalog = (dict(id=key, aliases=list(n["retrieval"].values())) for key, n in rules.items())
            ids = exact_aliases(args["query"], catalog)
            return [dict(id=k, expected=rules[k]["entry_digest"]) for k in ids]

        with inspection.selecting(path):
            refs = candidates()
        if len(refs) > 20:
            raise ValueError("too many ambiguous interpretations")
        sources = [command(path, dict(operation="source", **ref)) for ref in refs]
        with inspection.selecting(path):
            if candidates() != refs:
                raise PermissionError("alias selection changed")
            for ref, source in zip(refs, sources):
                note = read_entry(path, ref["id"])
                _terms(note["retrieval"], source["original"])
        return dict(matches=refs, candidate=refs[0] if len(refs) == 1 else None, automatic_application=False)
    if op == "mark_conflict":
        _fields(args, "left", "right", "reason", "confirmed")
        if args["confirmed"] is not True:
            raise PermissionError("confirm a one-sided status change")
        left, right = args["left"], args["right"]
        command(path, dict(operation="compare_notes", left=left, right=right))
        return transition_status(path, left["id"], expected=left["expected"], new_status="conflicting",
                                 reason=args["reason"], confirmed=True, peer=right)
    if op in ("compare_notes", "recall", "note_bundle"):
        if op == "compare_notes":
            _fields(args, "left", "right")
            refs = [args["left"], args["right"]]
        elif op == "note_bundle":
            _fields(args, "refs", "confirmed")
            if args["confirmed"] is not True:
                raise PermissionError("explicit export required")
            refs = args["refs"]
        else:
            from ..file_retrieval import matches, query_text
            _fields(args, "refs", "query")
            query = query_text(args["query"])
            refs = args["refs"]
        if (type(refs) is not list or not 1 <= len(refs) <= 8
                or any(type(r) is not dict or set(r) != {"id", "expected"} or type(r["id"]) is not str
                       for r in refs) or len({r["id"] for r in refs}) != len(refs)):
            raise ValueError("distinct exact note references required")
        # Recheck the entire selection after cite() releases its individual locks.
        sources = [command(path, dict(operation="source", **ref)) for ref in refs]
        with inspection.selecting(path):
            notes = [read_entry(path, ref["id"]) for ref in refs]
            if any(note["entry_digest"] != ref["expected"] for note, ref in zip(notes, refs)):
                raise PermissionError("notes changed during comparison")
            if op == "compare_notes":
                return {"sources": sources, "same_content": sources[0]["content_digest"] == sources[1]["content_digest"]}
            if any(note["status"] != "active" for note in notes):
                raise PermissionError("only active notes can be recalled")
            if op == "note_bundle":
                rows = [dict(ref=ref, kind=note["kind"], content=note["content"], source=source)
                        for ref, note, source in zip(refs, notes, sources)]
                # Exclude previous revisions, other source units, feedback labels and goals.
                rows.sort(key=lambda row: row["ref"]["id"])
                view = dict(schema="owner-note-excerpts:1", records=rows, claim_truth_verified=False,
                            automatic_application=False, scope="snapshot_only")
                payload = json.dumps(view, ensure_ascii=False, indent=2, sort_keys=True)
                if len(payload.encode()) > 512*1024:
                    raise ValueError("export fewer notes")
                return dict(payload=payload, digest=digest(payload.encode()))
        units = []
        for i, (note, source) in enumerate(zip(notes, sources)):
            units.append(dict(text=note["content"], index=i, field="note"))
            original = source["original"]
            for text in original if type(original) is list else [original]:
                units.append(dict(text=text, index=i, field="source"))
        indices, backend = matches(units, query)
        fields = {}
        for index in indices:
            unit = units[index]
            fields.setdefault(unit["index"], set()).add(unit["field"])
        hits = [dict(ref=refs[i], kind=notes[i]["kind"], content=notes[i]["content"], source=sources[i],
                     fields=sorted(fields[i])) for i in range(len(refs)) if i in fields]
        return dict(hits=hits, backend=backend, automatic_application=False, claim_truth_verified=False)
    lookup_only = op == "lookup_note"
    if lookup_only:
        _fields(args, "decision")
        args = args["decision"]
        if type(args) is not dict or not args.get("request") or args.get("operation") not in ("record", "suggest_alias"):
            raise ValueError("exact registration decision required")
        op = args["operation"]
    if op in ("record", "suggest_alias"):
        _fields(args, "task", "index", "input_hash", "artifact_digest", "kind", "content", "confirmed",
                *(("term", "alias") if op == "suggest_alias" else ()), optional=("request",))
        if "request" in args and args["request"] is None:
            raise ValueError("missing note request")
        if args["confirmed"] is not True or args["kind"] not in ("interpretation", "opinion", "fact"):
            raise PermissionError("explicit decision required")
        task = args["task"]
        if docs.inspect(path, task)["retention"] != "long_term":
            raise PermissionError("only long-term sources can support persistent notes")
        ref = {key: args[key] for key in ("index", "input_hash", "artifact_digest")}
        result = docs.cite(path, task, **ref)
        rule = None
        if op == "suggest_alias":
            if args["kind"] != "interpretation" or type(result["original"]) is not str:
                raise PermissionError("only interpretive suggestions from text")
            rule = dict(term=args["term"], alias=args["alias"])
            _terms(rule, result["original"])
        return record_entry(path, retrieval=rule, request=args.get("request"), lookup_only=lookup_only,
                            task_id=task, artifact_digest=result["artifact_digest"],
                            source_ref=result["source_label"], kind=args["kind"], content=args["content"],
                            confirmed=True, citation={**ref, "version": result["version"],
                                                      "content_digest": result["content_digest"],
                                                      "location": result["location"]})
    if op in ("source", "status", "compare_alias", "revise", "restore_note", "trial_alias", "save_alias", "start_sample", "stop_feedback", "reuse_alias", "nested_selection", "evaluate_alias", "evaluate_sample", "compare_sample", "compare_draft", "check_draft", "check_hit", "evaluate_hit", "append_hit", "suggest_focus", "next_example", "label_example", "review_label", "past_label", "correct_label"):
        extra = {"status": ("new_status", "reason", "confirmed"), "revise": ("content", "reason", "confirmed")}
        extra["past_label"] = ("version", "previous", "position")
        extra["review_label"] = ("position",)
        extra["correct_label"] = ("position", "relevant", "content_digest", "confirmed", "reason")
        extra["stop_feedback"] = ("reason", "confirmed")
        extra["restore_note"] = ("target", "reason", "confirmed")
        extra["suggest_focus"] = ("goal", "goal_digest")
        extra["next_example"] = ("goal", "goal_digest", "focus")
        extra["label_example"] = extra["next_example"] + (
            "task", "index", "artifact_digest", "sample_digest", "confirmed", "relevant", "reason")
        extra["check_hit"] = ("task", "index", "input_hash", "artifact_digest")
        extra["evaluate_hit"] = (*extra["check_hit"], "relevant")
        extra["append_hit"] = (*extra["evaluate_hit"], "content_digest", "confirmed", "reason")
        extra["compare_draft"] = ("draft", "previous", "confirmed")
        extra["check_draft"] = ("draft",)
        extra["compare_sample"] = ("evaluation", "previous", "confirmed")
        extra["evaluate_sample"] = ("evaluation",)
        extra["evaluate_alias"] = ("evaluation", "sample_digest")
        extra["start_sample"] = ("labels", "confirmed", "reason")
        extra["trial_alias"] = ("labels", "sample_digest")
        extra["save_alias"] = ("labels", "sample_digest", "confirmed", "reason")
        _fields(args, "id", "expected", *extra.get(op, ()),
                optional=("rank", "pool_digest") if op in ("next_example", "label_example")
                 else ("page", "snapshot") if op == "reuse_alias" else ())
        item = read_entry(path, args["id"])
        citation = item.get("citation")
        if not citation or item["entry_digest"] != args["expected"]:
            raise PermissionError("stale or unrelated entry")
        if op == "past_label":
            return _review_label(path, item, args)
        if op == "stop_feedback":
            return _revise(path, item, dict(args, content=item["content"]))
        if op == "start_sample":
            return _start_sample(path, item, args)
        if op == "save_alias":
            if args["confirmed"] is not True:
                raise PermissionError("explicit long-term storage required")
            _trial(path, item, args["labels"], args["sample_digest"])
            feedback = dict(method=CELL_METHOD, labels=args["labels"])
            if item.get("feedback") == feedback:
                raise ValueError("unchanged feedback")
            return _revise(path, item, dict(args, content=item["content"]), feedback=feedback)
        if op in ("reuse_alias", "nested_selection", "evaluate_alias", "evaluate_sample", "compare_sample", "compare_draft", "check_draft", "check_hit", "evaluate_hit", "append_hit", "suggest_focus", "next_example", "label_example", "review_label", "correct_label"):
            saved = item.get("feedback", {})
            if saved.get("method") not in SAVED_METHODS:
                raise PermissionError("no active saved feedback")
            if op == "nested_selection":
                return _nested_selection(path, item)
            if op in ("review_label", "correct_label"):
                return _review_label(path, item, args)
            if op == "label_example":
                return _label_example(path, item, args)
            if op in ("next_example", "suggest_focus"):
                return _next_example(path, item, args)
            if op in ("check_hit", "evaluate_hit", "append_hit"):
                return _check_hit(path, item, args)
            if op == "check_draft":
                if type(args["draft"]) is not str:
                    raise ValueError("text required")
                return _trial(path, item, saved["labels"], None, reuse=True, draft=args["draft"])
            if op in ("compare_sample", "compare_draft"):
                return _compare_versions(path, item, args)
            if op == "evaluate_sample":
                _rule_source(path, item)
                labels, evaluation = saved["labels"], args["evaluation"]
                if evaluation is None:
                    raise ValueError("missing evaluation")
                with inspection.readonly(path) as db:
                    hits = _frozen_hits(db, path, item, labels, method=CELL_METHOD, evaluation=evaluation)
                score = _evaluate(path, item, hits, labels, evaluation, _classify(item, hits, labels))
                if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
                    raise PermissionError("suggestion changed")
                return dict(score, report=_evaluation_report(item, evaluation, score))
            if op == "evaluate_alias":
                if type(args["evaluation"]) is not list:
                    raise ValueError("invalid evaluation")
                return _trial(path, item, saved["labels"], args["sample_digest"], evaluation=args["evaluation"])
            if "page" in args or "snapshot" in args:
                if "page" not in args or saved["method"] != CELL_METHOD:
                    raise ValueError("current cell method and page required")
                return _reuse_page(path, item, args)
            return _trial(path, item, saved["labels"], None, reuse=True)
        if op == "trial_alias":
            return _trial(path, item, args["labels"], args["sample_digest"])
        if op == "compare_alias":
            return _compare(path, item)
        if op == "status":
            return transition_status(path, args["id"], new_status=args["new_status"], reason=args["reason"],
                                     confirmed=args["confirmed"], expected=args["expected"])
        source = docs.cite(path, item["task_id"], index=citation["index"], input_hash=citation["input_hash"],
                           artifact_digest=item["artifact_digest"])
        if (source["source_label"] != item["source_ref"] or any(source[k] != citation[k] for k in
                ("version", "content_digest", "location", "artifact_digest"))):
            raise ValueError("citation mismatch")
        if op in ("revise", "restore_note"):
            if op == "restore_note":
                target = args["target"]
                if type(target) is not int or not 1 <= target <= len(item.get("edits", [])):
                    raise ValueError("choose an older revision")
                args = dict(args, content=item["edits"][target-1]["content"])
            if docs.inspect(path, item["task_id"])["retention"] != "long_term":
                raise PermissionError("long term source required")
            return _revise(path, item, args)
        if read_entry(path, item["id"])["entry_digest"] != item["entry_digest"]:
            raise PermissionError("note changed during source lookup")
        return source
    raise ValueError("unknown note operation")


def verify_archive(db, path):
    """Check file identity, revision links, provenance receipts and cited units."""
    from . import document_domain as docs, fetch, integer
    records = {entry["id"]: entry for entry in list_entries(path)}
    for item in records.values():
        integer(item["version"])
        prior = item["supersedes"]
        if item["version"] != (records[prior]["version"] + 1 if prior else 1):
            raise ValueError("missing previous version")
        if any(link not in records or link == item["id"] for link in item["contradicts"]):
            raise ValueError("missing conflict evidence")
        links = [step["peer"] for step in item.get("status_history", []) if "peer" in step]
        if "conflict_peer" in item:
            links.append(item["conflict_peer"])
        for link in links:
            other = records.get(link["id"])
            if not other or not other.get("citation") or link["expected"] not in {
                    other["entry_digest"], *(step["digest"] for step in other.get("status_history", [])),
                    *(edit["previous"] for edit in other.get("edits", []))}:
                raise ValueError("lost conflict version")
        task = item["task_id"]
        for version in [item, *item.get("edits", [])]:
            if "feedback" not in version:
                continue
            saved = version["feedback"]
            if (not item.get("retrieval") or not item.get("edits") or type(saved) is not dict
                    or set(saved) - {"goal"} != {"method", "labels"} or saved["method"] not in SAVED_METHODS
                    or type(saved["labels"]) is not list or not 4 <= len(saved["labels"]) <= 20):
                raise ValueError("invalid saved retrieval trial")
            if "goal" in saved:
                from . import owner_goals
                ref = saved["goal"]
                if type(ref) is not dict or set(ref) != {"id", "digest"} or type(ref["id"]) is not str:
                    raise ValueError("invalid learning goal")
                steps = records.get(ref["id"], {}).get("goal_history", [])
                if not any(steps[n-1]["action"] != "exit" and
                           owner_goals._entry(ref["id"], steps[:n])["entry_digest"] == ref["digest"]
                           for n in range(1, len(steps)+1)):
                    raise ValueError("unverified learning goal")
            hits = _frozen_hits(db, path, item, saved["labels"], method=saved["method"])
            _classify(item, hits, saved["labels"])
        if "retrieval" in item and (not item.get("citation") or item["kind"] != "interpretation"):
            raise ValueError("unbound search suggestion")
        if task is None:
            if item.get("citation"):
                raise ValueError("missing source")
            continue
        row, spec = fetch(db, task)
        if row["state"] != "accepted" or Core._artifact(db, task, row)["digest"] != item["artifact_digest"]:
            raise ValueError("damaged provenance")
        ref = item.get("citation")
        if ref:
            doc = docs.read_record(db, path, row, spec)
            integer(ref["index"], 0, len(doc.get("units", ())) - 1)
            raw = docs._read(docs._obj_path(path, "inputs", doc["input_hash"]), doc["input_hash"])
            if (doc["retention"] != "long_term" or doc["version"] != ref["version"]
                    or doc["source_label"] != item["source_ref"] or doc["input_hash"] != ref["input_hash"]
                    or doc["artifact_digest"] != ref["artifact_digest"]
                    or digest(docs.original_bytes(json.loads(raw))) != ref["content_digest"]
                    or doc["units"][ref["index"]]["location"] != ref["location"]):
                raise ValueError("unbound citation")
            if "retrieval" in item:
                if doc["kind"] == "csv":
                    raise ValueError("text source required")
                _terms(item["retrieval"], doc["units"][ref["index"]]["text"])
