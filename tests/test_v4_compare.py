"""Two explicitly permitted synthetic models over the existing loopback workflow."""
import json
import unittest
from uuid import uuid4

from cognitive_os.task_core import dialogue, installation
from tests.test_v4_dialogue import lab, MODEL

OTHER = "synthetic_llama_tiny"


def enable_pair(env):
    env.app.dialogue_engine = env.engine
    core = env.core
    source = env.root / "second"
    source.mkdir()
    (source / "manifest.bin").write_bytes(f"synthetic-catalog-v1:{OTHER}".encode())
    item = installation.submit_catalog(core, uuid4().hex, OTHER, env.until)
    task = item["task"]
    installation.authorize(core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                           until=env.until, confirmed=True)
    ready = installation.execute(core, task, source)
    installed = installation.review(core, task, attempt=ready["attempt"],
                                    receipt_digest=ready["receipt_digest"], accept=True, confirmed=True)
    installation.set_permission(core, task, model=OTHER, receipt_digest=installed["receipt_digest"],
                                allowed=True, confirmed=True)
    env.tags[OTHER + ":latest"] = installed["manifest_hash"]


def answer(env, model, prompt="同一问题", *, accept=True, parent=None):
    post = env.post
    item = post("submit", request=uuid4().hex, thread_id=model, prompt=prompt,
                deadline=env.until, mode="manual", model=model, parent_task=parent)
    auth = post("authorize", task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                until=env.until, confirmed=True)
    reply = post("execute", task=item["task"], fingerprint=item["fingerprint"],
                 revision=auth["revision"], confirmed=True)
    if accept:
        post("review", task=item["task"], attempt=reply["attempt"], artifact_digest=reply["artifact_digest"],
             confirmed=True, accept=True)
    return {k: reply[k] for k in ("task", "artifact_digest")}


def legacy_dependency(env, first):
    item = env.post("submit", request=uuid4().hex, thread_id=MODEL, prompt="旧版任务依赖",
                    deadline=env.until, mode="manual", model=OTHER, parent_task=first["task"])
    env.post("authorize", task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
             until=env.until, confirmed=True)
    reply = dialogue.execute_turn(env.core, item["task"], runner=lambda _: "独立结果", engine=env.engine)
    return env.post("review", task=item["task"], attempt=reply["attempt"], artifact_digest=reply["artifact_digest"],
                    confirmed=True, accept=True)


class Compare(unittest.TestCase):
    def test_legacy_dependency_cannot_seed_a_model_context(self):
        with lab() as env:
            enable_pair(env)
            first = answer(env, MODEL)
            child = legacy_dependency(env, first)
            before = env.core.path.read_bytes()
            args = dict(request=uuid4().hex, thread_id=MODEL, deadline=env.until, mode="manual",
                        model=OTHER, prompt="追问", selection={"model": OTHER, "generation": child["generation"]})
            for prior in (child, first):
                env.post("submit", status=400, parent_task=prior["task"], **args)
                self.assertEqual(env.core.path.read_bytes(), before)
            self.assertIsNone(env.post("submit", **args)["parent_task"])
            self.assertEqual(len(env.calls), 1)

    def test_direct_reference_limit_before_registration_and_exact_utf8_boundary(self):
        with lab() as env:
            env.app.dialogue_engine = env.engine
            first = answer(env, MODEL, "a"*16384)
            parent = answer(env, MODEL, "b"*16384, parent=first["task"])
            prior = env.post("history")["turns"][-1]
            space = 65536 - len(prior["prompt"].encode()) - len(prior["reply"].encode())
            self.assertTrue(4 < space < 16384)
            prompt = "c"*(space-4) + "🪴"
            before = env.core.path.read_bytes()
            inputs = list(env.core.path.parent.rglob("*"))
            args = dict(request=uuid4().hex, thread_id=MODEL, deadline=env.until, mode="manual",
                        model=MODEL, parent_task=parent["task"])
            env.post("submit", status=400, prompt=prompt+"!", **args)
            self.assertEqual(env.core.path.read_bytes(), before)
            self.assertEqual(list(env.core.path.parent.rglob("*")), inputs)
            item = env.post("submit", prompt=prompt, **args)
            auth = env.post("authorize", task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                            until=env.until, confirmed=True)
            preview = env.post("preview", task=item["task"], fingerprint=item["fingerprint"],
                               revision=auth["revision"])
            self.assertEqual(preview["content_bytes"], 65536)
            self.assertEqual(preview["ancestors"], [parent["task"]])
            self.assertEqual(preview["cutoff"], "bytes")
            self.assertEqual(len(env.calls), 2)

    def test_context_export_cutoff_regrant_and_cold_replay(self):
        from cognitive_os import instance_archive
        from tests.probe_v4_continuity import restore
        with lab() as env:
            env.app.dialogue_engine = env.engine
            chain = []
            for i in range(10):
                chain.append(answer(env, MODEL, "第 " + str(i) + " 个问题", parent=chain[-1]["task"] if i else None))
            ref = chain[-1]
            request = dict(operation="accepted_export", ref=ref, confirmed=True)
            original = env.post(**request)
            data = json.loads(original["payload"])
            self.assertEqual(data["messages"], env.calls[-1]["messages"])
            self.assertEqual(data["ancestors"], [r["task"] for r in chain[1:-1]])
            self.assertEqual(data["cutoff"], "turns")
            self.assertTrue(data["omitted"])
            self.assertEqual(data["content_bytes"], sum(len(m["content"].encode()) for m in data["messages"]))
            # The engine may quote earlier material inside a reply. Only direct
            # message membership, not absence of quoted text, is guaranteed.
            self.assertNotIn(chain[0]["task"], data["ancestors"])
            env.regrant()
            env.app.dialogue_engine = None
            self.assertEqual(env.post(**request), original)
            env.close_http()
            backup = env.root / "archive"
            anchor = instance_archive.build(env.config.parent, backup)
            recovered = restore(env.root, backup, anchor, "restored")
            self.assertEqual(dialogue.command(recovered.path, request), original)
            with self.assertRaises(PermissionError):
                dialogue.command(recovered.path, dict(operation="submit", request=uuid4().hex,
                                 thread_id=MODEL, prompt="新问题", deadline=env.until, mode="manual",
                                 model=MODEL, parent_task=ref["task"]))
            self.assertEqual(len(env.calls), 10)

    def test_same_question_different_history_remains_ineligible(self):
        with lab() as env:
            enable_pair(env)
            a = answer(env, MODEL, "历史原文")
            b = answer(env, OTHER, "历史原文")
            left = answer(env, MODEL, parent=a["task"])
            right = answer(env, OTHER, parent=b["task"])
            blank = answer(env, OTHER)
            pending = answer(env, OTHER, accept=False)
            env.app.dialogue_engine = None
            before = env.core.path.read_bytes()
            env.post("compare", 400, refs=[left, right])
            for ref, source in ((left, a), (right, b)):
                history = env.post("accepted_context", ref=ref)
                self.assertEqual(history["ancestors"], [source["task"]])
                self.assertIsNone(history["cutoff"])
            report = env.post("different_history", refs=[left, right])
            self.assertFalse(report["comparable"])
            self.assertEqual(report["common_tail"], 1)
            self.assertEqual([r["preceding_role"] for r in report["turns"]], ["assistant"]*2)
            self.assertEqual([r["messages"] for r in report["turns"]], [3, 3])
            self.assertNotIn("历史原文", str(report))
            short = env.post("different_history", refs=[blank, right])
            self.assertIsNone(short["turns"][0]["preceding_role"])
            for refs in ([a, b], [a, left], [left, pending], [left, dict(right, artifact_digest="0"*64)]):
                env.post("different_history", 400, refs=refs)
            self.assertEqual(len(env.calls), 6)
            self.assertEqual(before, env.core.path.read_bytes())
            attempt = env.post("inspect", task=a["task"])["attempt"]
            dialogue._obj_path(env.core.path, "replies", attempt).write_bytes(b"bad")
            env.post("different_history", 400, refs=[left, right])

    def test_same_input_only_verified_replies_no_dispatch(self):
        with lab() as env:
            enable_pair(env)
            env.metrics = dict(eval_count=9, eval_duration=500000000, prompt_eval_count=0)
            a = answer(env, MODEL)
            env.metrics = {}
            b = answer(env, OTHER)
            c = answer(env, OTHER, parent=b["task"])
            pending = answer(env, OTHER, accept=False)
            env.app.dialogue_engine = None
            for bad in (a, c, pending, dict(b, role="owner"), dict(b, artifact_digest="0"*64)):
                env.post("compare", 400, refs=[a, bad])
            context = env.post("accepted_context", ref=c)
            self.assertEqual(context["messages"], env.calls[2]["messages"])
            self.assertEqual(len(context["messages"]), 3)
            self.assertFalse(context["omitted"])
            before = env.core.path.read_bytes()
            exported = env.post("accepted_export", ref=c, confirmed=True)
            self.assertEqual(exported["digest"], dialogue.digest(exported["payload"].encode()))
            parsed = json.loads(exported["payload"])
            self.assertEqual(parsed["messages"], env.calls[2]["messages"])
            self.assertEqual(parsed["ancestors"], [b["task"]])
            self.assertEqual(parsed["reply"], env.post("inspect", task=c["task"])["reply"])
            self.assertNotIn("generation", parsed)
            self.assertNotIn("thread_id", parsed)
            self.assertEqual(c["artifact_digest"], parsed["artifact_digest"])
            self.assertEqual(before, env.core.path.read_bytes())
            env.post("accepted_export", 400, ref=c, confirmed=1)
            for bad in (pending, dict(c, context_digest="0"*64), dict(c, artifact_digest="0"*64)):
                env.post("accepted_context", 400, ref=bad)
                env.post("accepted_export", 400, ref=bad, confirmed=True)
            result = env.post("compare", refs=[a, b])
            self.assertFalse(result["identical"])
            self.assertEqual([x["model"] for x in result["replies"]], [MODEL, OTHER])
            self.assertEqual(result["messages"], 1)
            first, second = result["replies"]
            self.assertEqual(first["engine_metrics"]["task.decode.throughput"], 18)
            self.assertEqual(first["engine_metrics"]["task.tokens.input"], 0)
            self.assertNotIn("engine_metrics", second)
            self.assertEqual(env.post("compare", refs=[b, a])["replies"], [second, first])
            dialogue._obj_path(env.core.path, "replies", result["replies"][1]["attempt"]).write_bytes(b"bad")
            env.post("compare", 400, refs=[a, b])
            env.post("accepted_context", 400, ref=c)
            env.post("accepted_export", 400, ref=c, confirmed=True)
            self.assertEqual(len(env.calls), 4)
