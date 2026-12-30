"""One outstanding personal project request. Pure data, no transport or execution."""
import hashlib
import json
import re
import secrets
import sys
import time

from .local import require
from .pair import unique
from .relay import encode

FORMAT = "cos-work-1"
FILE = "studio_kit/WINDOWS-TASK.json"
BRANCH = "experiment/video-understanding-20261227"
LIMIT = 4096
DAYS = 7 * 86400
CHECK = {"roundtrip": "windows_mail", "develop": "regression", "debug": "reproduction",
         "verify": "verification", "install": "signed_health"}
BLOCKERS = ("unavailable", "scope", "access", "backup", "trust", "cost",
            "dependency", "conflict", "interrupted", "stale")
FINAL = ("accepted", "rejected", "cancelled", "expired")


def digest(data):
    return hashlib.sha256(encode(data)).hexdigest()


def _hex(value, size):
    require(type(value) is str and re.fullmatch("[0-9a-f]{%d}" % size, value))


def _brief(text):
    # Plain, public project summary. Never a program, path, URL or prompt to execute.
    require(type(text) is str and 1 <= len(text) <= 160 and text == text.strip())
    require(re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9 ，。、（）+-]+", text))


def _fields(obj, names):
    require(type(obj) is dict and set(obj) == set(names.split()))


def _proof(task, proof):
    _fields(proof, "ticket claim revision outcome check passed total reason")
    require(proof["ticket"] == task["ticket"] and proof["claim"] == task["claim"])
    _hex(proof["revision"], 40)
    ok, total = proof["passed"], proof["total"]
    require(type(ok) is type(total) is int and 0 <= ok <= total <= 100000)
    require(proof["check"] == CHECK[task["request"]["kind"]])
    if proof["outcome"] == "pass":
        require(ok == total > 0 and proof["reason"] == "complete")
    elif proof["outcome"] == "fail":
        require(ok < total and proof["reason"] == "failed")
    else:
        require(proof["outcome"] == "blocked" and proof["reason"] in BLOCKERS)
        require(ok == total == 0)


def validate(doc):
    require(type(doc) is dict and len(encode(doc)) <= LIMIT and doc.get("schema") == FORMAT)
    r = doc["request"]
    _fields(r, "seq base issued expires kind goal acceptance")
    require(type(r["seq"]) is int and 0 < r["seq"] < 2**31)
    _hex(r["base"], 40)
    require(type(r["expires"]) is type(r["issued"]) is int and r["issued"] > 0)
    require(0 < r["expires"] - r["issued"] <= DAYS and r["kind"] in CHECK)
    _brief(r["goal"])
    _brief(r["acceptance"])
    require(doc["ticket"] == digest(r))
    state = doc["state"]
    fields = "schema request ticket state"
    if state in ("queued", "expired", "cancelled"):
        _fields(doc, fields)
        return doc
    require(state in ("running", "reported", "accepted", "rejected"))
    fields += " claim dispatch"
    _hex(doc["claim"], 32)
    _hex(doc["dispatch"], 40)
    if state != "running":
        fields += " receipt"
        _proof(doc, doc["receipt"])
        if state != "reported":
            fields += " review"
            review = doc["review"]
            _fields(review, "evidence report")
            require(review["evidence"] == digest(doc["receipt"]))
            _hex(review["report"], 40)
            require(state != "accepted" or doc["receipt"]["outcome"] == "pass")
    _fields(doc, fields)
    return doc


def read(raw):
    require(type(raw) is bytes and len(raw) <= LIMIT)
    return validate(json.loads(raw.decode("utf8"), object_pairs_hook=unique))


def issue(previous, base, kind, goal, acceptance, now, ttl=DAYS):
    if previous is not None:
        require(validate(previous)["state"] in FINAL)
    seq = previous["request"]["seq"] + 1 if previous else 1
    r = dict(seq=seq, base=base, kind=kind, issued=now, expires=now+ttl,
             goal=goal, acceptance=acceptance)
    return validate(dict(schema=FORMAT, state="queued", request=r, ticket=digest(r)))


def transition(doc, head, event, now):
    """Require exact inputs. head is the parent of the new Git commit."""
    validate(doc)
    require(type(now) is int and now >= doc["request"]["issued"])
    _hex(head, 40)
    require(event["ticket"] == doc["ticket"])
    state = doc["state"]
    action = event["action"]
    if state == "queued":
        _fields(event, "action ticket")
        r = doc["request"]
        if action in ("expire", "cancel"):
            require(action == "cancel" or now >= r["expires"])
            return validate(dict(doc, state="expired" if action == "expire" else "cancelled"))
        require(action == "take" and r["issued"] <= now < r["expires"])
        return validate(dict(doc, state="running", dispatch=head, claim=secrets.token_hex(16)))
    if state == "running":
        _fields(event, "action ticket claim outcome passed total reason")
        require(action == "report" and event["claim"] == doc["claim"])
        proof = {k: v for k, v in event.items() if k != "action"}
        proof.update(revision=head, check=CHECK[doc["request"]["kind"]])
        return validate(dict(doc, state="reported", receipt=proof))
    require(state == "reported" and action in ("accept", "reject"))
    _fields(event, "action ticket evidence")
    review = dict(evidence=event["evidence"], report=head)
    return validate(dict(doc, state="accepted" if action == "accept" else "rejected",
                         review=review))


def check_edge(before, after, parent, stamp):
    """Validate a Git history edge independently, including immutable request fields."""
    require(type(stamp) is int and stamp > 0)
    validate(after)
    _hex(parent, 40)
    state = after["state"]
    if state == "queued":
        r = after["request"]
        require(r["base"] == parent and r["issued"] <= stamp < r["expires"])
        require(after == issue(before, parent, r["kind"], r["goal"], r["acceptance"],
                              r["issued"], r["expires"]-r["issued"]))
        return
    event = {"ticket": after["ticket"]}
    if state == "running":
        expected = transition(before, parent, dict(event, action="take"), stamp)
        require(after == dict(expected, claim=after["claim"]))
        return
    if state == "reported":
        event.update({k:v for k,v in after["receipt"].items() if k not in ("check", "revision")})
        event["action"] = "report"
    elif state in ("accepted", "rejected"):
        event.update(action="accept" if state == "accepted" else "reject",
                     evidence=after["review"]["evidence"])
    else:
        event["action"] = "expire" if state == "expired" else "cancel"
    require(transition(before, parent, event, stamp) == after)


def main():
    """Offline cloud helper, reading one bounded JSON event. No online calls."""
    try:
        raw = sys.stdin.buffer.read(3*LIMIT+1)
        require(len(raw) <= 3*LIMIT)
        args = json.loads(raw.decode("utf8"), object_pairs_hook=unique)
        now = int(time.time())
        if args["action"] == "issue":
            _fields(args, "action previous head kind goal acceptance")
            result = issue(args["previous"], args["head"], args["kind"],
                           args["goal"], args["acceptance"], now)
        elif args["action"] == "edge":
            _fields(args, "action previous document parent stamp")
            check_edge(args["previous"], args["document"], args["parent"], args["stamp"])
            result = {"valid": True}
            if args["document"]["state"] == "reported":
                result["evidence"] = digest(args["document"]["receipt"])
        else:
            _fields(args, "action document head event")
            require(args["action"] == "review" and args["event"]["action"] in
                    ("accept", "reject", "expire", "cancel"))
            result = transition(args["document"], args["head"], args["event"], now)
        sys.stdout.buffer.write(encode(result))
    except (ValueError, KeyError, TypeError, RecursionError):
        print('{"error":"invalid_transition"}')
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
