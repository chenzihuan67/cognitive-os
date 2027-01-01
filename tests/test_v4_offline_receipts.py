import json
import unittest

from cognitive_os.task_core import digest, offline_receipts as replay


def encode(records):
    return b"".join(json.dumps(record, ensure_ascii=False).encode() + b"\n" for record in records)


def codex_fixture():
    def notification(method, **fields):
        return dict(method=method, params=dict(threadId="thread", **fields))

    turn = dict(id="turn", clientTurnId=None, rootTurnId=None, items=[], itemsView="notLoaded",
                error=None, startedAt=1, completedAt=None, durationMs=None)
    item = dict(type="agentMessage", id="answer", text="", phase="final_answer",
                memoryCitation=None, delivery=None, moderation=None, fileEnvironment=None, questions=None)
    return [
        notification("turn/started", turn=dict(turn, status="inProgress")),
        notification("item/started", turnId="turn", item=item, startedAtMs=1001),
        notification("item/agentMessage/delta", turnId="turn", itemId="answer", delta="合成"),
        notification("item/agentMessage/delta", turnId="turn", itemId="answer", delta="回复"),
        notification("item/completed", turnId="turn", item=dict(item, text="合成回复"), completedAtMs=1900),
        notification("turn/completed", turn=dict(turn, status="completed", completedAt=2, durationMs=1000)),
    ]


class Codex(unittest.TestCase):
    def read(self, raw):
        return replay.codex(raw, thread_id="thread", turn_id="turn")

    def test_text_notification_receipt_only(self):
        records = codex_fixture()
        result = self.read(encode(records))
        self.assertEqual(result["text_digest"], digest("合成回复".encode()))
        self.assertNotIn("合成", str(result))
        self.assertTrue(result["offline"])
        self.assertIsNone(result["actual_cost"])
        self.assertEqual(self.read(encode(records[:2]+records[-2:]))["text_digest"], result["text_digest"])

    def test_wrong_identity_interruption_partial_or_unexpected_action(self):
        for index, field, value in ((0, "threadId", "other"), (2, "itemId", "wrong"),
                                    (2, "delta", "extra"), (4, "turnId", "late"),
                                    (1, "startedAtMs", True)):
            events = codex_fixture()
            events[index]["params"][field] = value
            with self.assertRaises(ValueError):
                self.read(encode(events))
        for status in ("interrupted", "failed", "inProgress"):
            events = codex_fixture()
            events[-1]["params"]["turn"]["status"] = status
            with self.assertRaises(ValueError):
                self.read(encode(events))
        events = codex_fixture()
        for raw in (encode(events[:-1]), encode(events*2), encode(events[::-1]),
                    encode(events).replace(b"final_answer", b"commentary"),
                    encode(events).replace(b"agentMessage", b"commandExecution"),
                    encode(events).replace(b'"params":', b'"params": {}, "params":'),
                    b"{}\n"*257, b" "*262145):
            with self.assertRaises(ValueError):
                self.read(raw)
