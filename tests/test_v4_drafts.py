from concurrent.futures import ThreadPoolExecutor
import unittest

from cognitive_os import studio_server
from cognitive_os.task_core.dialogue import SessionDraft
from tests.test_v4_dialogue import lab


class Draft(unittest.TestCase):
    def test_slot_race_stale_clear_and_isolation(self):
        with lab() as env:
            slot = SessionDraft()
            path = env.core.path
            before = slot.command(path, dict(operation="status"))
            req = dict(operation="save", revision=before["revision"], text="private fixture")
            for bad in (dict(role="owner"), dict(model="model"), dict(text="  "), dict(text="x\ry"), dict(text="x\r\ny"),
                        dict(text="长"*6000)):
                with self.assertRaises(ValueError):
                    slot.command(path, {**req, **bad})
            with self.assertRaises(ValueError):
                studio_server.dispatch(env.app, "dialogueDraft", req, request_role="test")

            def save(text):
                try:
                    return slot.command(path, dict(req, text=text))
                except PermissionError:
                    return None

            with ThreadPoolExecutor(2) as pool:
                saved, = filter(None, pool.map(save, ("first", "second")))
            self.assertEqual(set(saved), {"revision", "saved"})
            self.assertTrue(saved["saved"])
            ref = dict(operation="restore", revision=saved["revision"])
            self.assertIn(slot.command(path, ref)["text"], ("first", "second"))
            with self.assertRaises(PermissionError):
                SessionDraft().command(path, ref)
            with self.assertRaises(PermissionError):
                slot.command(path, dict(operation="clear", revision=before["revision"]))
            self.assertFalse(slot.command(path, dict(ref, operation="clear"))["saved"])
            with self.assertRaises(PermissionError):
                slot.command(path, ref)
            current = slot.command(path, dict(operation="status"))
            text = "  第一行\n\n    第二行\n"
            saved = slot.command(path, dict(req, revision=current["revision"], text=text))
            self.assertEqual(slot.command(path, dict(ref, revision=saved["revision"]))["text"], text)
            self.assertFalse(env.post("history")["turns"])
            self.assertFalse(env.calls)
