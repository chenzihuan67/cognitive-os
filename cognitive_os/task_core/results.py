"""Immutable CSV result objects. Only committed owner events give them standing."""
import json
import sqlite3

from . import check_hash, digest, document_domain as docs, event, fetch, integer
from .control import _fields
from .inspection import readonly, require_prior_acceptance, selecting

SAVE = "csv_result_saved"
WITHDRAW = "csv_result_withdrawn"


def _source(db, path, task):
    row, spec = fetch(db, task)
    if row["workflow"] != docs.FLOW or row["state"] != "accepted":
        raise PermissionError("accepted document required")
    doc = docs.read_record(db, path, row, spec)
    if doc["kind"] != "csv" or doc["retention"] != "long_term" or not doc.get("units"):
        raise PermissionError("accepted long-term CSV required")
    raw = docs._read(docs._obj_path(path, "inputs", doc["input_hash"]), doc["input_hash"])
    return docs._totals(doc, raw)


def _object(path, ref):
    check_hash(ref)
    return docs._obj_path(path, "results", ref)


def _version(db, path, task, previous, number, expected, restored_from=None):
    report = _source(db, path, task)
    if report["digest"] != expected:
        raise ValueError("source result changed")
    data = dict(schema="csv-result:1", number=number, previous=previous,
                report_digest=expected, report=json.loads(report["payload"]))
    if restored_from is not None:
        data.update(schema="csv-result:2", restored_from=restored_from)
    return json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2).encode()


def _checked(db, path, item):
    data = docs._read(_object(path, item["id"]), item["id"])
    return _verify_body(db, path, item, data)


def _verify_body(db, path, item, data):
    if data != _version(db, path, item["task"], item["previous"],
                        item["number"], item["report_digest"], item.get("restored_from")):
        raise ValueError("result does not match source or previous version")
    return data


def history(db, path, *, verify=False):
    versions = {}
    checked = set()
    for task, kind, ref, attempt, seq in db.execute(
            "SELECT task,kind,receipt_ref,attempt,seq FROM events WHERE kind IN (?,?) ORDER BY seq",
            (SAVE, WITHDRAW)):
        if attempt is not None:
            raise ValueError("unexpected result attempt")
        if kind == WITHDRAW:
            target = versions.get(ref)
            if not target or target["task"] != task or target["withdrawn"]:
                raise ValueError("invalid withdrawal")
            target["withdrawn"] = True
            continue
        if task not in checked:
            require_prior_acceptance(db, task, seq)
            checked.add(task)
        raw = docs._read(_object(path, ref), ref)
        body = json.loads(raw)
        previous = body["previous"]
        prior = versions.get(previous)
        restored = body.get("restored_from")
        if ref in versions or (previous is not None and (not prior or not prior["latest"])):
            raise ValueError("broken result chain")
        if restored is not None:
            source = versions.get(restored)
            if (not prior or not prior["withdrawn"] or not source or source["withdrawn"]
                    or source["series"] != prior["series"] or source["task"] != task
                    or source["report_digest"] != body["report_digest"]):
                raise ValueError("invalid restored version")
        elif prior and prior["withdrawn"]:
            raise ValueError("withdrawn result head")
        if prior:
            prior["latest"] = False
        item = dict(id=ref, task=task, number=prior["number"] + 1 if prior else 1,
                    previous=previous, series=prior["series"] if prior else ref,
                    report_digest=body["report_digest"], latest=True, withdrawn=False)
        if restored is not None:
            item["restored_from"] = restored
        schema = "csv-result:2" if restored is not None else "csv-result:1"
        if body["schema"] != schema or body["report"]["task"] != task or body["number"] != item["number"]:
            raise ValueError("wrong result identity")
        if verify:
            _verify_body(db, path, item, raw)
        versions[ref] = item
    return versions


def compare(db, path, left, right, page=1):
    check_hash(left)
    check_hash(right)
    integer(page)
    if left == right:
        raise ValueError("two distinct versions required")
    versions = history(db, path)
    pair = [versions.get(key) for key in (left, right)]
    if any(not v or v["withdrawn"] for v in pair) or pair[0]["series"] != pair[1]["series"]:
        raise PermissionError("two available versions of one result required")

    def groups(item):
        rows = json.loads(_checked(db, path, item))["report"]["rows"]
        return {r["id"]: {k: r[k] for k in ("known_sum", "rows", "missing")} for r in rows}

    before, after = map(groups, pair)
    names = before.keys() | after.keys()
    changes = []
    total = 0
    start = (page - 1) * 20
    for name in sorted(names):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        if start <= total < start + 20:
            delta = None
            if old and new and not (old["missing"] or new["missing"]):
                delta = str(int(new["known_sum"]) - int(old["known_sum"]))
            changes.append(dict(id=name, before=old, after=new, delta=delta))
        total += 1
    if page > 1 and not changes:
        raise ValueError("invalid comparison page")
    return dict(left=left, right=right, page=page, more=start + len(changes) < total,
                changed=total, unchanged=len(names) - total, changes=changes)


def command(core, args):
    op = args["operation"]
    path = core.path
    if op in ("result_list", "result_download"):
        with readonly(path) as db:
            versions = history(db, path)
            if op == "result_list":
                _fields(args)
                return {"versions": list(versions.values())}
            _fields(args, "id")
            item = versions.get(args["id"])
            if not item or item["withdrawn"]:
                raise PermissionError("version unavailable")
            return dict(payload=_checked(db, path, item).decode(), digest=item["id"])
    if args.get("confirmed") is not True:
        raise PermissionError("explicit owner decision required")
    with selecting(path), core._transaction() as db:
        db.row_factory = sqlite3.Row
        versions = history(db, path)
        if op == "result_withdraw":
            _fields(args, "id", "confirmed")
            target = versions.get(args["id"])
            if not target or target["withdrawn"]:
                raise PermissionError("version unavailable")
            event(db, target["task"], WITHDRAW, receipt=target["id"])
            return {"withdrawn": target["id"]}
        if op == "result_restore":
            _fields(args, "id", "previous", "confirmed")
            source = versions.get(args["id"])
            head = versions.get(args["previous"])
            if (not head or not head["latest"] or not head["withdrawn"] or not source or source["withdrawn"]
                    or source["series"] != head["series"]):
                raise PermissionError("verified historical version and withdrawn head required")
            _checked(db, path, source)
            _checked(db, path, head)
            number = head["number"] + 1
            data = _version(db, path, source["task"], head["id"], number, source["report_digest"], source["id"])
            ref = digest(data)
            docs._write(_object(path, ref), data)
            event(db, source["task"], SAVE, receipt=ref)
            return dict(id=ref, number=number)
        _fields(args, "task", "report_digest", "previous", "confirmed")
        previous = args["previous"]
        number = 1
        if previous is not None:
            parent = versions.get(previous)
            if not parent or parent["withdrawn"] or not parent["latest"]:
                raise PermissionError("stale result head")
            if parent["report_digest"] == args["report_digest"]:
                raise ValueError("unchanged result")
            # Saving a successor depends on the same source proof as a
            # download or restoration of the current head.
            _checked(db, path, parent)
            number = parent["number"] + 1
        data = _version(db, path, args["task"], previous, number, args["report_digest"])
        ref = digest(data)
        if ref in versions:
            raise PermissionError("result already registered")
        docs._write(_object(path, ref), data)
        event(db, args["task"], SAVE, receipt=ref)
        return dict(id=ref, number=number)
