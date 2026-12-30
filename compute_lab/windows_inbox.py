"""Single Windows inbox operation. GitHub transports data only, never code or commands.

The existing owner session handles the three-party writer protocol. This adapter
cannot grant itself a lock, launch Codex, start services or execute a request.
"""
import base64
from datetime import datetime
import json
import os
import subprocess
import sys
import time

from .local import require
from .pair import unique
from .relay import Mailbox, OWNER, encode
from .work_order import BRANCH, FILE, LIMIT, _hex, check_edge, read, transition

REPO = OWNER + "/cognitive-os"
ROOT = "repos/" + REPO + "/"
LOCK = "COGNITIVE-OS-WRITER-CLAIM.json"
WRITER = "coordination/cognitive-os-writer"

# Atomic branch-level compare and swap, including when a different file moved.
MUTATION = """mutation($in:CreateCommitOnBranchInput!) {
  createCommitOnBranch(input:$in) { commit { oid } }
}"""


def commit_input(head, doc):
    return {"query": MUTATION, "variables": {"in": {
        "branch": {"repositoryNameWithOwner": REPO, "branchName": BRANCH},
        "expectedHeadOid": head,
        "message": {"headline": "Record Windows task " + doc["state"] + " [skip ci]"},
        "fileChanges": {"additions": [
            {"path": FILE, "contents": base64.b64encode(encode(doc)).decode("ascii")}
        ]}
    }}}


class Inbox(Mailbox):
    """Reuse the personal gh identity and read transport, not the old test branch."""

    def head(self):
        oid = self.api(ROOT + "git/ref/heads/" + BRANCH)["object"]["sha"]
        _hex(oid, 40)
        return oid

    def _file(self, path, ref):
        file = self.api(ROOT + "contents/" + path + "?ref=" + ref)
        require(file["type"] == "file" and file["encoding"] == "base64")
        require(0 < file["size"] <= LIMIT)
        raw = base64.b64decode(file["content"])
        require(len(raw) == file["size"])
        return raw, file["sha"]

    def document(self, ref):
        _hex(ref, 40)
        return read(self._file(FILE, ref)[0])

    def writer(self, identity):
        raw, blob = self._file(LOCK, WRITER)
        lock = json.loads(raw, object_pairs_hook=unique)
        require(lock["schema"] == "cognitive-os-single-writer:1" and lock["state"] == "CLAIMED")
        require(type(identity) is str and identity and lock["claimId"] == identity)
        require(lock["experimentBranch"] == BRANCH and lock["pr"] == 6)
        pr = self.api(ROOT + "pulls/6")
        require(pr["state"] == "open" and pr["draft"] is True)
        require(pr["head"]["sha"] == lock["candidateHead"])
        return blob

    def parent(self, head, base):
        commit = self.api(ROOT + "git/commits/" + head)
        require([p["sha"] for p in commit["parents"]] == [base])
        require("[skip ci]" in commit["message"])
        return int(datetime.fromisoformat(commit["committer"]["date"]).timestamp())

    def queued_parent(self, head, doc):
        base = doc["request"]["base"]
        stamp = self.parent(head, base)
        diff = self.api(ROOT + "compare/" + base + "..." + head)
        require(diff["ahead_by"] == 1 and diff["behind_by"] == 0)
        require([x["filename"] for x in diff["files"]] == [FILE])
        change = diff["files"][0]["status"]
        require(change in ("added", "modified"))
        previous = None if change == "added" else self.document(base)
        check_edge(previous, doc, base, stamp)

    def publish(self, head, doc):
        payload = encode(commit_input(head, doc))
        proc = subprocess.run([self.gh, "api", "--hostname", "github.com", "graphql",
                               "--method", "POST", "--input", "-"],
                              input=payload, env=self.env, capture_output=True,
                              timeout=25, check=True)
        require(len(proc.stdout) < 65536)
        reply = json.loads(proc.stdout)
        require(not reply.get("errors"))
        return reply["data"]["createCommitOnBranch"]["commit"]["oid"]


def _put(box, head, before, event, writer, anchor, now):
    after = transition(before, head, event, now)
    box.owner()
    require(box.writer(writer) == anchor and box.head() == head)
    # At most one mutation. If its response is lost, only reconcile the exact
    # generated transition. Never resume a pre-existing running task on poll.
    try:
        expected = box.publish(head, after)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError):
        expected = None
    actual = box.head()
    require(actual != head and (expected is None or expected == actual))
    check_edge(before, after, head, box.parent(actual, head))
    require(box.document(actual) == after and box.writer(writer) == anchor and box.head() == actual)
    return actual, after


def exchange(box, event, clock=time.time):
    box.owner()
    head = box.head()
    doc = box.document(head)
    if event == {"action": "peek"}:
        return {"head": head, "document": doc}
    # Only explicit local calls with an independently held writer claim.
    event = dict(event)
    writer = event.pop("writer")
    require(head == event.pop("head"))
    anchor = box.writer(writer)
    if event["action"] == "take":
        require(doc["state"] == "queued")
        box.queued_parent(head, doc)
    else:
        require(event["action"] == "report" and doc["state"] == "running")
        require(doc["request"]["kind"] != "roundtrip" or event["outcome"] == "blocked")
    head, doc = _put(box, head, doc, event, writer, anchor, int(clock()))
    if doc["state"] == "running" and doc["request"]["kind"] == "roundtrip":
        # The only automatic response is a mailbox readback. No project operation.
        proof = dict(action="report", ticket=doc["ticket"], claim=doc["claim"],
                     outcome="pass", passed=1, total=1, reason="complete")
        head, doc = _put(box, head, doc, proof, writer, anchor, int(clock()))
    return {"head": head, "document": doc}


def main():
    try:
        require(os.name == "nt")
        line = sys.stdin.buffer.read(LIMIT+1)
        require(len(line) <= LIMIT)
        event = json.loads(line.decode("utf8"), object_pairs_hook=unique)
        require(type(event) is dict)
        sys.stdout.buffer.write(encode(exchange(Inbox(), event)))
        return 0
    except (OSError, KeyError, ValueError, TypeError, RuntimeError, RecursionError,
            subprocess.SubprocessError):
        print('{"state":"unconfirmed","retry":false}')
        return 1


if __name__ == "__main__":
    sys.exit(main())
