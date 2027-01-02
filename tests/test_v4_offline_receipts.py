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


def codex_full():
    records = codex_fixture()
    for record in (records[0], records[-1]):
        record["params"]["turn"].update(clientTurnId="client", rootTurnId="root", itemsView="full")
    records[-1]["params"]["turn"]["items"] = [records[-2]["params"]["item"]]
    return records


def codex_metered():
    records = codex_full()
    last = dict(inputTokens=80, cachedInputTokens=50, outputTokens=30,
                reasoningOutputTokens=20, totalTokens=110)
    usage = dict(last=last, total=dict(last, inputTokens=120, cacheWriteInputTokens=4, totalTokens=150),
                 modelContextWindow=8192)
    records.insert(-1, dict(method="thread/tokenUsage/updated",
                            params=dict(threadId="thread", turnId="turn", tokenUsage=usage)))
    return records


def codex_progress():
    records = codex_metered()
    earlier = codex_metered()[-2]
    usage = earlier["params"]["tokenUsage"]
    usage["last"].update(outputTokens=25, totalTokens=105)
    usage["total"].update(outputTokens=25, totalTokens=145)
    records.insert(3, earlier)
    return records


class Codex(unittest.TestCase):
    def read(self, raw):
        return replay.codex(raw, thread_id="thread", turn_id="turn")

    def test_distinct_usage_updates_keep_final_observation_without_billing(self):
        events = codex_progress()
        result = self.read(encode(events))
        self.assertEqual(result["usage_observations"], 2)
        self.assertEqual(result["reported_usage"], events[-2]["params"]["tokenUsage"])
        self.assertIsNone(result["actual_cost"])
        self.assertEqual(result["text_digest"], self.read(encode(codex_fixture()))["text_digest"])
        for field in ("threadId", "turnId"):
            for index in (3, -2):
                bad = codex_progress()
                bad[index]["params"][field] = "other"
                with self.assertRaises(ValueError):
                    self.read(encode(bad))
        for changes in (dict(totalTokens=145), dict(inputTokens=119), dict(cachedInputTokens=49),
                        dict(cacheWriteInputTokens=3), dict(reasoningOutputTokens=19), dict(outputTokens=24)):
            bad = codex_progress()
            bad[-2]["params"]["tokenUsage"]["total"].update(changes)
            with self.assertRaises(ValueError):
                self.read(encode(bad))
        bad = codex_progress()
        bad[-2]["params"]["tokenUsage"]["total"].pop("cacheWriteInputTokens")
        with self.assertRaises(ValueError):
            self.read(encode(bad))
        bad = codex_progress()
        bad[3], bad[-2] = bad[-2], bad[3]
        with self.assertRaises(ValueError):
            self.read(encode(bad))
        # The last request can shrink even as cumulative usage grows.
        events[-2]["params"]["tokenUsage"]["last"].update(inputTokens=70, totalTokens=100)
        self.assertEqual(self.read(encode(events))["reported_usage"]["last"]["inputTokens"], 70)

    def test_thread_usage_is_scoped_and_never_billed_or_summed(self):
        events = codex_metered()
        result = self.read(encode(events))
        self.assertEqual(result["reported_usage"]["last"]["totalTokens"], 110)
        self.assertEqual(result["reported_usage"]["total"]["totalTokens"], 150)
        self.assertIsNone(result["actual_cost"])
        self.assertNotIn("reported_usage", self.read(encode(codex_full())))
        self.assertEqual(result["text_digest"], self.read(encode(codex_full()))["text_digest"])
        for pos in (2, 3, 4):
            sample = codex_metered()
            sample.insert(pos, sample.pop(-2))
            self.assertEqual(self.read(encode(sample))["reported_usage"], result["reported_usage"])
        for bad in (events[:-1]+events[-2:], events+[events[-2]], events[:1]+[events[-2]]+events[1:-2]+events[-1:]):
            with self.assertRaises(ValueError):
                self.read(encode(bad))
        for change in (dict(turnId="other"), dict(threadId="other"), dict(tokenUsage={}), dict(extra={})):
            sample = codex_metered()
            sample[-2]["params"].update(change)
            with self.assertRaises(ValueError):
                self.read(encode(sample))
        for field, value in (("inputTokens", True), ("totalTokens", -1), ("other", 3),
                             ("cacheWriteInputTokens", 1<<63), ("cachedInputTokens", "0")):
            sample = codex_metered()
            sample[-2]["params"]["tokenUsage"]["last"][field] = value
            with self.assertRaises(ValueError):
                self.read(encode(sample))

    def test_text_notification_receipt_only(self):
        records = codex_fixture()
        result = self.read(encode(records))
        self.assertEqual(result["text_digest"], digest("合成回复".encode()))
        self.assertNotIn("合成", str(result))
        self.assertTrue(result["offline"])
        self.assertIsNone(result["actual_cost"])
        self.assertEqual(self.read(encode(records[:2]+records[-2:]))["text_digest"], result["text_digest"])

    def test_full_view_and_unloaded_turn_require_consistent_events(self):
        self.assertEqual(self.read(encode(codex_full()))["text_digest"],
                         self.read(encode(codex_fixture()))["text_digest"])
        for index, change in ((0, dict(durationMs=0)), (0, dict(completedAt=2)),
                              (-1, dict(itemsView="notLoaded")), (-1, dict(items=[])),
                              (-1, dict(itemsView="unknown")), (-1, dict(clientTurnId="changed")),
                              (-1, dict(rootTurnId=None)), (-1, dict(startedAt=2)),
                              (-1, dict(startedAt=True)), (-1, dict(completedAt=0)),
                              (-1, dict(durationMs=-1)), (-1, dict(durationMs=1<<63))):
            events = codex_full()
            events[index]["params"]["turn"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.read(encode(events))
        for start, end in ((999, 1900), (1001, 3000), (1001, 1<<63)):
            events = codex_full()
            events[1]["params"]["startedAtMs"] = start
            events[-2]["params"]["completedAtMs"] = end
            with self.assertRaises(ValueError):
                self.read(encode(events))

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


PROMPT = "12345678-aaaa-4000-8000-123456789012"


def claude_fixture():
    ids = dict(session_id="session", user_message_uuid=PROMPT, user_message_uuids=[PROMPT])
    return [
        dict(type="assistant", **ids, parent_tool_use_id=None,
             message=dict(model="fixture", stop_reason="end_turn", content=[dict(type="text", text="合成回复")])),
        dict(type="result", **ids, subtype="success", duration_ms=250, duration_api_ms=50, num_turns=1,
             is_error=False, terminal_reason="completed", stop_reason="end_turn", result="合成回复"),
    ]


def claude_identified():
    records = claude_fixture()
    records[0]["uuid"] = "assistant-event"
    records[1].update(uuid="result-event", total_cost_usd=0.25)
    return records


def claude_metered():
    records = claude_identified()
    records[0]["message"]["usage"] = dict(input_tokens=30, output_tokens=15)
    records[1]["usage"] = dict(input_tokens=100, output_tokens=20, cache_read_input_tokens=12)
    records[1]["modelUsage"] = dict(fixture=dict(
        inputTokens=100, outputTokens=20, cacheReadInputTokens=12, cacheCreationInputTokens=0,
        webSearchRequests=0, costUSD=0.25, contextWindow=8192, maxOutputTokens=1024,
        canonicalModel="canonical-fixture", provider="firstParty"))
    return records


class Claude(unittest.TestCase):
    def read(self, records):
        return replay.claude(encode(records), session_id="session", prompt_id=PROMPT, model="fixture")

    def test_usage_scopes_are_separate_and_costs_are_not_accepted_as_billing(self):
        self.assertNotIn("reported_usage", self.read(claude_fixture()))
        output = self.read(claude_metered())
        usage = output["reported_usage"]
        self.assertEqual(usage["assistant"]["input_tokens"], 30)
        self.assertEqual(usage["result"]["input_tokens"], 100)
        self.assertEqual(usage["model"]["cacheReadInputTokens"], 12)
        self.assertIsNone(output["actual_cost"])
        for value in ("firstParty", "canonical-fixture", "costUSD", "0.25", "fixture"):
            self.assertNotIn(value, str(output))
        for key, value in (("webSearchRequests", 1), ("webSearchRequests", False), ("costUSD", -1),
                           ("inputTokens", 1<<63), ("tool", {}), ("provider", {})):
            events = claude_metered()
            events[1]["modelUsage"]["fixture"][key] = value
            with self.assertRaises(ValueError):
                self.read(events)
        events = claude_metered()
        events[1]["modelUsage"]["other"] = events[1]["modelUsage"]["fixture"]
        with self.assertRaises(ValueError):
            self.read(events)
        for index in (0, 1):
            for change in (dict(input_tokens=False), dict(output_tokens=-1), dict(tool_use={})):
                events = claude_metered()
                target = events[0]["message"] if index == 0 else events[1]
                target["usage"].update(change)
                with self.assertRaises(ValueError):
                    self.read(events)

    def test_same_text_distinct_protocol_receipts(self):
        records = claude_fixture()
        records[1]["total_cost_usd"] = 42.5  # unverified synthetic number
        result = self.read(records)
        other = replay.codex(encode(codex_fixture()), thread_id="thread", turn_id="turn")
        self.assertEqual(result["text_digest"], other["text_digest"])
        self.assertNotEqual(result["transcript_digest"], other["transcript_digest"])
        self.assertIsNone(result["actual_cost"])
        with self.assertRaises(ValueError):
            self.read(codex_fixture())

    def test_optional_event_ids_are_distinct_and_reported_cost_is_never_billing(self):
        self.assertIsNone(self.read(claude_identified())["actual_cost"])
        for change in (dict(uuid=PROMPT), dict(uuid="assistant-event"), dict(uuid=[]),
                       dict(total_cost_usd=True), dict(total_cost_usd="0"), dict(total_cost_usd=-1),
                       dict(total_cost_usd={"tool": "hidden"}), dict(duration_api_ms=1<<63)):
            events = claude_identified()
            events[-1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.read(events)

    def test_success_subtype_cannot_mask_error_cancellation_or_other_prompt(self):
        for extra in (dict(is_error=True), dict(is_error=0), dict(api_error_status=429),
                      dict(terminal_reason="aborted_streaming"), dict(terminal_reason="max_turns"),
                      dict(terminal_reason=None), dict(num_turns=True), dict(result="different"),
                      dict(user_message_uuid="wrong"), dict(user_message_uuids=["other", PROMPT]),
                      dict(session_id="other"), dict(permission_denials=["tool"]),
                      dict(deferred_tool_use={}), dict(errors=["failed"]), dict(duration_ms=-1)):
            data = claude_fixture()
            data[-1].update(extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.read(data)
        data = claude_fixture()
        data[0]["message"]["content"].append(dict(type="tool_use"))
        for events in (data, data[:1], data[::-1], data*2):
            with self.assertRaises(ValueError):
                self.read(events)


class Comparison(unittest.TestCase):
    def setUp(self):
        self.left = encode(codex_fixture())
        self.right = encode(claude_fixture())
        self.spec = dict(task="task", request_digest=digest(b"input"),
                         codex=dict(thread_id="thread", turn_id="turn", node="a",
                                    transcript_digest=digest(self.left)),
                         claude=dict(session_id="session", prompt_id=PROMPT, model="fixture",
                                     node="b", transcript_digest=digest(self.right)))

    def compare(self, request=b"input", pin=None):
        data = encode([self.spec])
        return replay.compare(request, codex_raw=self.left, claude_raw=self.right,
                              manifest=data, expected_digest=pin or digest(data))

    def test_identical_and_disagreeing_output(self):
        result = self.compare()
        self.assertTrue(result["same_text"])
        self.assertFalse(result["delivery_verified"])
        self.assertNotIn(PROMPT, str(result))
        self.right = self.right.replace("合成".encode(), b"alternative")
        with self.assertRaises(ValueError):
            self.compare()
        self.spec["claude"]["transcript_digest"] = digest(self.right)
        self.assertFalse(self.compare()["same_text"])

    def test_independent_event_refs_cannot_be_replaced_by_a_new_transcript_hash(self):
        self.assertFalse(any(r["event_refs_checked"] for r in self.compare()["receipts"]))
        self.left = encode(codex_full())
        self.right = encode(claude_identified())
        self.spec["codex"].update(transcript_digest=digest(self.left),
                                  event_refs=dict(client_turn_id="client", root_turn_id="root", item_id="answer"))
        self.spec["claude"].update(transcript_digest=digest(self.right),
                                   event_refs=dict(assistant_uuid="assistant-event", result_uuid="result-event"))
        result = self.compare()
        self.assertTrue(all(r["event_refs_checked"] for r in result["receipts"]))
        self.assertFalse(result["delivery_verified"])
        self.assertNotIn("assistant-event", str(result))
        for side, attr in (("codex", "left"), ("claude", "right")):
            entry = self.spec[side]
            refs, raw = entry["event_refs"], getattr(self, attr)
            for value in refs.values():
                changed = raw.replace(json.dumps(value).encode(), b'"other"')
                setattr(self, attr, changed)
                entry["transcript_digest"] = digest(changed)
                with self.assertRaises(ValueError):
                    self.compare()
            setattr(self, attr, raw)
            entry["transcript_digest"] = digest(raw)
            for bad in (None, {}, dict(refs, extra="other")):
                entry["event_refs"] = bad
                with self.assertRaises(ValueError):
                    self.compare()
            entry["event_refs"] = refs

    def test_changed_manifest_request_identity_or_duplicate_node(self):
        with self.assertRaises(ValueError):
            self.compare(b"wrong")
        pin = digest(encode([self.spec]))
        self.spec["task"] = "changed"
        with self.assertRaises(ValueError):
            self.compare(pin=pin)
        for key, value in (("node", "a"), ("prompt_id", "wrong"), ("model", "other")):
            old = self.spec["claude"][key]
            self.spec["claude"][key] = value
            with self.assertRaises(ValueError):
                self.compare()
            self.spec["claude"][key] = old

    def test_reversed_time_hidden_actions_and_overflow(self):
        for raw in (self.left.replace(b"1900", b"900"),
                    self.left.replace(b'"delivery": null', b'"delivery": {}'),
                    self.left.replace(b'"delta":', b'"tool": {}, "delta":')):
            with self.assertRaises(ValueError):
                replay.codex(raw, thread_id="thread", turn_id="turn")
        for raw in (self.right.replace(b'"num_turns":', b'"total_cost_usd": 1e999, "num_turns":'),
                    self.right.replace(b'"text":', b'"tool": {}, "text":')):
            with self.assertRaises(ValueError):
                replay.claude(raw, session_id="session", prompt_id=PROMPT, model="fixture")


class CheckpointComparison(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import time
        from init_instance import initialize
        from cognitive_os.task_core import Core, Request, handoff

        root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(root / "lab")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", "flow", "project", "goal")
        self.request = b"isolated sample"
        self.task = self.core.submit("owner", "check", Request(
            "flow", "cpu.digest.v1", "fixture", digest(self.request), int(time.time())+600))
        raw = encode(codex_metered())
        other = encode(claude_metered())
        self.spec = dict(task=self.task, request_digest=digest(self.request),
                         codex=dict(thread_id="thread", turn_id="turn", node="a", transcript_digest=digest(raw)),
                         claude=dict(session_id="session", prompt_id=PROMPT, model="fixture",
                                     node="b", transcript_digest=digest(other)))
        package = handoff.build_package(self.core.path, revision_ref="b"*40, next_step="private hint")
        self.args = dict(codex_raw=raw, claude_raw=other, package=package,
                         package_digest=package["package_digest"], expected_revision="b"*40)

    def check(self, **changes):
        spec = dict(self.spec, **changes.pop("fields", {}))
        request = changes.pop("request", self.request)
        manifest = encode([spec])
        return replay.compare_checkpoint(self.core.path, request, manifest=manifest, expected_digest=digest(manifest),
                                         **{**self.args, **changes})

    def test_comparison_checks_entire_ledger_without_opening_unrelated_inputs(self):
        import time
        from unittest.mock import patch
        from cognitive_os.task_core import handoff, document_domain as docs
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        until = int(time.time()) + 600
        item = docs.submit(self.core, "a"*32, content_bytes=b"unrelated", kind="txt", deadline=until)
        docs.authorize(self.core, item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                       until=until, confirmed=True)
        package = handoff.build_package(self.core.path, revision_ref="b"*40)
        with patch.object(docs, "_read", side_effect=AssertionError("unrelated input read")):
            with self.assertRaises(ValueError):
                self.check()
            current = self.check(package=package, package_digest=package["package_digest"])
            self.assertTrue(current["same_text"])
            self.assertNotIn(item["task"], str(current))

    def test_usage_updates_require_independent_transcript_pin(self):
        raw = encode(codex_progress())
        before = self.core.path.read_bytes()
        with self.assertRaises(ValueError):
            self.check(codex_raw=raw)
        result = self.check(codex_raw=raw, fields=dict(codex=dict(self.spec["codex"], transcript_digest=digest(raw))))
        self.assertEqual(result["receipts"][0]["usage_observations"], 2)
        self.assertTrue(result["same_text"])
        self.assertFalse(result["automatic_acceptance"] or result["delivery_verified"])
        self.assertEqual(self.core.path.read_bytes(), before)

    def test_task_input_and_independent_pins_required_even_for_identical_replies(self):
        before = self.core.path.read_bytes()
        result = self.check()
        self.assertTrue(result["same_text"])
        self.assertFalse(result["automatic_acceptance"] or result["delivery_verified"])
        self.assertEqual((result["state"], result["authority"]), ("waiting_authorization", "none"))
        for marker in ("private hint", "isolated sample", PROMPT, "合成回复"):
            self.assertNotIn(marker, str(result))
        for bad in (dict(fields=dict(task="other")), dict(expected_revision=None), dict(expected_revision="c"*40),
                    dict(package_digest="0"*64), dict(request=b"other", fields=dict(request_digest=digest(b"other")))):
            with self.assertRaises(ValueError):
                self.check(**bad)
        self.assertEqual(self.core.path.read_bytes(), before)

    def test_two_agreeing_agents_can_both_miss_an_independent_accepted_difference(self):
        import time
        from cognitive_os.task_core import handoff, cpu
        self.core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        path = self.core.path
        until = int(time.time()) + 900
        def call(operation, **args):
            return cpu.command(path, dict(operation=operation, **args))
        def check(left, right):
            package = handoff.build_package(path, revision_ref="b"*40)
            def text(raw, number):
                return raw.replace("合成".encode(), number[:1]).replace("回复".encode(), number[1:])
            a = text(self.args["codex_raw"], left)
            b = text(self.args["claude_raw"], right)
            fields = dict(task=task, request_digest=digest(b"[84,37]"),
                          codex=dict(self.spec["codex"], transcript_digest=digest(a)),
                          claude=dict(self.spec["claude"], transcript_digest=digest(b)))
            return self.check(request=b"[84,37]", fields=fields, codex_raw=a, claude_raw=b,
                              package=package, package_digest=package["package_digest"])
        for i, scope in enumerate(({}, dict(project="d"*32))):
            if scope:
                call("create_project", confirmed=True, **scope)
            item = call("submit", request=str(i)*32, values=[84,37], deadline=until, **scope)
            task = item["task"]
            self.assertNotIn("accepted_difference", check(b"47", b"47"))
            auth = call("authorize", task=task, pin=item["pin"], fingerprint=item["fingerprint"],
                        confirmed=True, until=until, **scope)
            done = call("execute", task=task, revision=auth["revision"], fingerprint=item["fingerprint"], **scope)
            self.assertNotIn("accepted_difference", check(b"47", b"47"))
            call("review", task=task, attempt=done["attempt"], artifact_digest=done["artifact_digest"],
                 confirmed=True, expected=47, accept=True, **scope)
            before = path.read_bytes()
            bad = check(b"48", b"48")
            self.assertTrue(bad["same_text"])
            self.assertEqual(list(bad["accepted_difference"].values()), [False, False])
            mixed = check(b"47", b"47 ")
            self.assertEqual(list(mixed["accepted_difference"].values()), [True, False])
            self.assertFalse(mixed["automatic_acceptance"] or mixed["delivery_verified"])
            self.assertEqual(path.read_bytes(), before)
            result_file = cpu.object_path(path, done["attempt"])
            result_file.write_bytes(b"48")
            with self.assertRaises(ValueError):
                check(b"48", b"48")
            result_file.write_bytes(b"47")

    def test_accepted_dialogue_text_is_not_a_correctness_or_delivery_receipt(self):
        from cognitive_os.task_core import dialogue, handoff
        from tests.test_v4_compare import answer, lab, MODEL
        with lab() as env:
            env.app.dialogue_engine = env.engine
            first = answer(env, MODEL, "先前问题")
            child = answer(env, MODEL, "新的追问", parent=first["task"])
            pending = answer(env, MODEL, accept=False)
            old = dialogue.submit_turn(env.core, request_id="c"*32, thread_id="legacy", prompt="旧问题",
                                       mode="manual", model=MODEL, deadline=env.until)
            dialogue.authorize_turn(env.core, old["task"], fingerprint=old["fingerprint"], pin=old["pin"],
                                    until=env.until, confirmed=True)
            historic = dialogue.execute_turn(env.core, old["task"], runner=lambda _: "旧回执")
            dialogue.review_turn(env.core, old["task"], attempt=historic["attempt"],
                                 artifact_digest=historic["artifact_digest"], accept=True, confirmed=True)
            env.app.dialogue_engine = None
            path = env.core.path
            package = handoff.build_package(path, revision_ref="b"*40)
            records = {t["task"]: t for t in env.post("history")["turns"]}

            def compare(ref, left, right):
                task = ref["task"]
                entry, = [t for t in package["completed_evidence"] + package["pending_pool"] if t["task"] == task]
                request = dialogue._obj_path(path, "prompts", entry["input_hash"]).read_bytes()

                def text(raw, value):
                    return raw.replace("合成".encode(), value[:1].encode()).replace("回复".encode(), value[1:].encode())
                a = text(self.args["codex_raw"], left)
                b = text(self.args["claude_raw"], right)
                manifest = encode([dict(task=task, request_digest=digest(request),
                                       codex=dict(self.spec["codex"], transcript_digest=digest(a)),
                                       claude=dict(self.spec["claude"], transcript_digest=digest(b)))])
                return replay.compare_checkpoint(path, request, manifest=manifest, expected_digest=digest(manifest),
                         package=package, package_digest=package["package_digest"], expected_revision="b"*40,
                         codex_raw=a, claude_raw=b)

            before = path.read_bytes()
            reply = records[child["task"]]["reply"]
            report = compare(child, reply, reply + " ")
            self.assertEqual(list(report["accepted_reply_match"].values()), [True, False])
            self.assertNotIn("新的追问", str(report))
            self.assertNotIn("先前问题", str(report))
            self.assertFalse(report["delivery_verified"] or report["automatic_acceptance"])
            self.assertEqual(list(compare(child, "相同错误", "相同错误")["accepted_reply_match"].values()),
                             [False, False])
            legacy = compare(old, "旧回执", "旧回执")
            self.assertTrue(legacy["same_text"])
            self.assertNotIn("accepted_reply_match", legacy)
            self.assertNotIn("accepted_reply_match", compare(pending, reply, reply))
            self.assertEqual(path.read_bytes(), before)
            dialogue._obj_path(path, "replies", records[first["task"]]["attempt"]).write_bytes(b"bad")
            with self.assertRaises(ValueError):
                compare(child, reply, reply)
            self.assertEqual(len(env.calls), 3)

    def test_successor_offline_recheck_uses_only_existing_authority_and_independent_pins(self):
        import subprocess
        import sys
        from base64 import b64encode
        from init_instance import initialize
        manifest = encode([self.spec])
        body = {k: b64encode(v).decode() for k, v in
                dict(request=self.request, codex_raw=self.args["codex_raw"],
                     claude_raw=self.args["claude_raw"], manifest=manifest).items()}
        raw = encode([dict(body, package=self.args["package"])])
        before = self.core.path.read_bytes()

        def run(payload, config=self.config, pin=digest(manifest), success=False):
            proc = subprocess.run([sys.executable, "-B", "-S", "-m", "cognitive_os.task_core.offline_receipts",
                                   "--instance", str(config), "--revision", self.args["expected_revision"],
                                   "--package-digest", self.args["package_digest"], "--manifest-digest", pin],
                                  input=payload, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0 if success else 1)
            if success:
                self.assertFalse(proc.stderr)
                self.assertEqual(json.loads(proc.stdout), self.check())
            else:
                self.assertFalse(proc.stdout)
                self.assertNotIn(b"private hint", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)
        run(raw, success=True)
        run(raw, pin="0"*64)
        run(raw + raw)
        run(raw.replace(b'"package":', b'"package": {}, "package":'))
        run(raw.replace(body["request"].encode(), b"***"))
        run(b" "*(2*1024*1024) + raw)
        empty = initialize(self.config.parent.parent / "empty")
        files = list(empty.parent.iterdir())
        run(raw, config=empty)
        self.assertEqual(list(empty.parent.iterdir()), files)
        self.assertEqual(self.core.path.read_bytes(), before)
        self.core.cancel("owner", self.task)
        run(raw)

    def test_cancellation_during_replay_invalidates_match(self):
        from unittest.mock import patch
        from cognitive_os.task_core import handoff
        parse = replay.claude
        def cancel(*a, **kw):
            self.core.cancel("owner", self.task)
            return parse(*a, **kw)
        with patch.object(replay, "claude", cancel), self.assertRaises(ValueError):
            self.check()
        newer = handoff.build_package(self.core.path, revision_ref="b"*40)
        with self.assertRaises(ValueError):
            self.check(package=newer, package_digest=newer["package_digest"])

    def test_previously_reviewed_task_keeps_its_own_artifact(self):
        import time
        from cognitive_os.task_core import handoff
        pin = digest(b"local")
        self.core.authorize("owner", self.task, "worker", pin, int(time.time())+120)
        ticket = self.core.claim(self.task, "worker", pin)
        self.core.dispatch(ticket, "worker", pin, self.request, "session")
        output = b"independent artifact"
        self.core.completed(ticket, "worker", pin, "session", ticket.attempt, output)
        self.core.review("owner", self.task, ticket.attempt, output, criteria_ref="check",
                         evidence_hash=digest(b"review"), accept=True)
        with self.assertRaises(ValueError):
            self.check()
        updated = handoff.build_package(self.core.path, revision_ref="b"*40)
        result = self.check(package=updated, package_digest=updated["package_digest"])
        self.assertEqual(result["state"], "accepted")
        self.assertFalse(result["automatic_acceptance"])
        self.assertEqual(self.core.result("owner", self.task)["digest"], digest(output))
