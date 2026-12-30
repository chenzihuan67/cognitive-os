"""No network, GitHub account, devices or actual project actions."""
import base64
from copy import deepcopy
from datetime import datetime, timezone
import json
import subprocess
from unittest import TestCase
from unittest.mock import patch

from . import work_order as work
from . import windows_inbox as windows

T = 1800000000
BASE, DISPATCH, TAKE, REPORT, CHANGE = [x * 40 for x in "abcde"]
WRITER = "fixture"
USER = "chenzihuan67"


def task(kind="roundtrip"):
    return work.issue(None, BASE, kind, "合成任务", "核对结果", T)


def event(doc, head=DISPATCH, **extra):
    return dict(dict(action="take", writer=WRITER, head=head, ticket=doc["ticket"]), **extra)


def evidence(running, head=TAKE, **extra):
    return dict(event(running, head, action="report", claim=running["claim"],
                      passed=2, total=2, outcome="pass", reason="complete"), **extra)


def file(doc):
    body = work.encode(doc)
    return dict(type="file", sha="0"*40, encoding="base64", size=len(body),
                content=base64.b64encode(body).decode("ascii"))


class Fixture(windows.Inbox):
    """In-memory REST reads and guarded GraphQL mutations."""
    def __init__(self, kind="roundtrip"):
        self.docs = {DISPATCH: task(kind)}
        self.parents = {DISPATCH: BASE}
        self.latest = DISPATCH
        self.login = USER
        self.owner_id = WRITER
        self.writes = []
        self.lost = self.reject = self.extra_file = False
        self.gh = "fixture-gh"
        self.env = {}

    def api(self, path, payload=None):
        assert payload is None
        if path == "user":
            return {"login": self.login}
        assert path.startswith(windows.ROOT)
        key = path[len(windows.ROOT):]
        if key == "git/ref/heads/" + work.BRANCH:
            return {"object": {"sha": self.latest}}
        if key == "contents/" + windows.LOCK + "?ref=" + windows.WRITER:
            return file(dict(schema="cognitive-os-single-writer:1", state="CLAIMED",
                             claimId=self.owner_id, experimentBranch=work.BRANCH, pr=6,
                             candidateHead=BASE))
        if key == "pulls/6":
            return dict(state="open", draft=True, head={"sha": BASE})
        if key.startswith("contents/" + work.FILE + "?ref="):
            return file(self.docs[key.split("=")[-1]])
        if key.startswith("git/commits/"):
            stamp = datetime.fromtimestamp(T+2, timezone.utc).isoformat()
            return dict(committer={"date": stamp}, message="fixture [skip ci]",
                        parents=[dict(sha=self.parents[key.split("/")[-1]])])
        if key == "compare/" + BASE + "..." + DISPATCH:
            files = [dict(filename=work.FILE, status="added")]
            if self.extra_file:
                files.append(dict(filename="unexpected"))
            return dict(ahead_by=1, behind_by=0, files=files)
        raise AssertionError(key)

    def send(self, argv, **kw):
        assert argv == ["fixture-gh", "api", "--hostname", "github.com", "graphql",
                        "--method", "POST", "--input", "-"]
        payload = json.loads(kw["input"])
        assert payload["query"] == windows.MUTATION
        data = payload["variables"]["in"]
        assert data["branch"] == dict(repositoryNameWithOwner=USER+"/cognitive-os",
                                      branchName=work.BRANCH)
        assert data["message"]["headline"].endswith("[skip ci]")
        change, = data["fileChanges"]["additions"]
        assert change["path"] == work.FILE
        assert data["expectedHeadOid"] == self.latest
        self.writes.append(self.latest)
        if self.reject:
            raise OSError
        new = [TAKE, REPORT][len(self.writes)-1]
        self.docs[new] = work.read(base64.b64decode(change["contents"]))
        self.parents[new], self.latest = self.latest, new
        if self.lost:
            raise subprocess.TimeoutExpired("fixture", 1)
        result = {"data": {"createCommitOnBranch": {"commit": {"oid": new}}}}
        return subprocess.CompletedProcess(argv, 0, stdout=work.encode(result))

    def run(self, data, now=T+2):
        with patch.object(subprocess, "run", self.send):
            return windows.exchange(self, data, lambda: now)


class Exchange(TestCase):
    def test_full_roundtrip_and_separate_review(self):
        box = Fixture()
        start = box.run({"action": "peek"})["document"]
        self.assertFalse(box.writes)
        reported = box.run(event(start))["document"]
        self.assertEqual(box.writes, [DISPATCH, TAKE])
        self.assertEqual(reported["state"], "reported")
        self.assertEqual(reported["receipt"]["revision"], TAKE)
        review = dict(action="accept", ticket=start["ticket"], evidence=work.digest(reported["receipt"]))
        accepted = work.transition(reported, REPORT, review, T+10)
        work.check_edge(reported, accepted, REPORT, T+11)
        self.assertEqual(accepted["state"], "accepted")
        nxt = work.issue(accepted, CHANGE, "verify", "复查", "复核", T+12)
        work.check_edge(accepted, nxt, CHANGE, T+13)
        self.assertEqual(nxt["request"]["seq"], 2)

    def test_lost_replies_only_read_back(self):
        box = Fixture()
        box.lost = True
        result = box.run(event(box.docs[DISPATCH]))
        self.assertEqual(result["head"], REPORT)
        self.assertEqual(len(box.writes), 2)
        with self.assertRaises(ValueError):
            box.run(event(box.docs[DISPATCH]))
        self.assertEqual(len(box.writes), 2)

    def test_no_commit_after_unknown_response(self):
        box = Fixture()
        box.reject = True
        with self.assertRaises(ValueError):
            box.run(event(box.docs[DISPATCH]))
        self.assertEqual(box.writes, [DISPATCH])

    def test_wrong_owner_writer_parent_and_bundled_changes(self):
        for key, value in (("login", "other"), ("owner_id", "other"),
                           ("parents", {DISPATCH: CHANGE}), ("extra_file", True)):
            box = Fixture()
            setattr(box, key, value)
            with self.subTest(key=key), self.assertRaises((PermissionError, ValueError)):
                box.run(event(box.docs[DISPATCH]))
            self.assertFalse(box.writes)

    def test_no_late_or_duplicate_take(self):
        box = Fixture("debug")
        order = box.docs[DISPATCH]
        for stamp in (T-1, T+work.DAYS):
            with self.assertRaises(ValueError):
                box.run(event(order), now=stamp)
        running = box.run(event(order))["document"]
        self.assertEqual(running["state"], "running")
        with self.assertRaises(ValueError):
            box.run(event(order, TAKE))
        self.assertEqual(len(box.writes), 1)
        with self.assertRaises(ValueError):
            work.issue(running, TAKE, "debug", "重复", "重复", T+20)

    def test_stale_head_and_wrong_claim(self):
        box = Fixture("develop")
        running = box.run(event(box.docs[DISPATCH]))["document"]
        for data in (evidence(running, head=DISPATCH), evidence(running, claim="0"*32),
                     evidence(running, ticket="0"*64), evidence(running, passed=True),
                     evidence(running, passed=1), evidence(running, total=0, passed=0),
                     evidence(running, path="unexpected")):
            with self.assertRaises(ValueError):
                box.run(data)
        self.assertEqual(box.writes, [DISPATCH])
        result = box.run(evidence(running))["document"]
        self.assertEqual(result["receipt"]["check"], "regression")
        with self.assertRaises(ValueError):
            work.transition(result, REPORT, dict(action="accept", ticket=result["ticket"],
                                                 evidence="0"*64), T+10)

    def test_no_accepting_incomplete_or_interrupted_work(self):
        for outcome, reason, ok, total in (("fail", "failed", 2, 3), ("blocked", "interrupted", 0, 0)):
            box = Fixture("install")
            running = box.run(event(box.docs[DISPATCH]))["document"]
            reported = box.run(evidence(running, passed=ok, total=total,
                                        outcome=outcome, reason=reason))["document"]
            review = dict(action="accept", ticket=reported["ticket"],
                          evidence=work.digest(reported["receipt"]))
            with self.assertRaises(ValueError):
                work.transition(reported, REPORT, review, T+20)
            rejected = work.transition(reported, REPORT, dict(review, action="reject"), T+21)
            work.check_edge(reported, rejected, REPORT, T+22)

    def test_expire_and_cancel_only_before_start(self):
        item = task()
        for op, when in (("expire", T+work.DAYS), ("cancel", T+1)):
            event_ = dict(action=op, ticket=item["ticket"])
            final = work.transition(item, DISPATCH, event_, when)
            work.check_edge(item, final, DISPATCH, when)
            with self.assertRaises(ValueError):
                work.transition(final, TAKE, event_, when)
            with self.assertRaises(ValueError):
                work.check_edge(item, final, DISPATCH, float("inf"))

    def test_duplicate_extra_edited_or_oversized_fields(self):
        raw = work.encode(task())
        for data in (b'{"state":"queued",'+raw[1:], b" "*4097, raw.replace(b"roundtrip",b"develop"),
                     b'{"command":"no",'+raw[1:]):
            with self.assertRaises(ValueError):
                work.read(data)
        for goal in ("", "https://invalid", "a/b", "C:\\temp", "x\ny", "a"*161):
            with self.assertRaises(ValueError):
                work.issue(None, BASE, "verify", goal, "检查", T)

    def test_substituted_or_skipped_history(self):
        box = Fixture()
        result = box.run(event(box.docs[DISPATCH]))["document"]
        for before, after, parent in ((box.docs[DISPATCH], result, TAKE),
                                      (box.docs[TAKE], result, CHANGE),
                                      (box.docs[DISPATCH], box.docs[TAKE], CHANGE)):
            with self.assertRaises(ValueError):
                work.check_edge(before, after, parent, T+10)
        forged = deepcopy(result)
        forged["receipt"]["check"] = "signed_health"
        with self.assertRaises(ValueError):
            work.check_edge(box.docs[TAKE], forged, TAKE, T+10)

    def test_lock_lost_during_take_stops_before_receipt(self):
        box = Fixture()
        original = box.publish

        def lose(head, doc):
            commit = original(head, doc)
            box.owner_id = "other"
            return commit

        box.publish = lose
        with self.assertRaises(ValueError):
            box.run(event(box.docs[DISPATCH]))
        self.assertEqual(box.writes, [DISPATCH])
        self.assertEqual(box.docs[box.latest]["state"], "running")

    def test_concurrent_winner_never_becomes_our_claim(self):
        box = Fixture()
        other = work.transition(box.docs[DISPATCH], DISPATCH,
                                dict(action="take", ticket=box.docs[DISPATCH]["ticket"]), T+1)

        def conflict(head, doc):
            box.latest = TAKE
            box.parents[TAKE] = head
            box.docs[TAKE] = other
            raise OSError

        box.publish = conflict
        with self.assertRaises(ValueError):
            box.run(event(box.docs[DISPATCH]))
        self.assertEqual(box.docs[TAKE], other)
        self.assertNotIn(REPORT, box.docs)

    def test_stale_after_new_code_requires_new_evidence(self):
        box = Fixture("verify")
        running = box.run(event(box.docs[DISPATCH]))["document"]
        box.latest = CHANGE
        box.docs[CHANGE] = deepcopy(running)
        with self.assertRaises(ValueError):
            box.run(evidence(running))
        doc = box.run(evidence(running, head=CHANGE))["document"]
        self.assertEqual(doc["receipt"]["revision"], CHANGE)
