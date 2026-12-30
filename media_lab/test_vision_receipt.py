"""No external calls. Check single-slot behavior with an in-memory fake."""

import base64
import unittest
import json
from media_lab import vision_receipt as vr
from media_lab.windows_accept import available


def sample():
    engine = dict(
        frames=32, classes=1000, profiled_nodes=32, provider="CPUExecutionProvider"
    )
    return dict(
        public_suite_passed=True,
        wheels=True,
        public_fixtures=True,
        private_authorized=False,
        tests=dict(total=97, skipped=0, failed=0, passed=True),
        removed=True,
        cpu_vision_verified=True,
        gpu_verified=True,
        dxgi_enumerated=True,
        hardware=dict(rtx3090="detected", total_mib=24576),
        vision=dict(
            sha256=vr.SHA,
            adapter=0,
            rtx3090="pass",
            cpu=engine,
            gpu=dict(engine, provider="DmlExecutionProvider"),
            min_cosine=0.999,
            top1_matches=32,
        ),
    )


class Box:
    def __init__(self):
        self.sha = vr.INITIAL_SHA
        self.data = vr.INITIAL
        self.writes = []
        self.allow = True
        self.timeout = False

    def owner(self):
        if not self.allow:
            raise PermissionError()

    def api(self, path, payload=None):
        if payload is None:
            assert path == vr.PATH + "?ref=" + vr.BRANCH
            return dict(
                type="file",
                encoding="base64",
                size=len(self.data),
                sha=self.sha,
                content=base64.b64encode(self.data).decode(),
            )
        assert path == vr.PATH and payload["branch"] == vr.BRANCH
        assert payload["sha"] == self.sha == vr.INITIAL_SHA
        self.writes.append(payload)
        self.sha = "c" * 40
        self.data = base64.b64decode(payload["content"])
        if self.timeout:
            raise TimeoutError()
        return {"content": {"sha": self.sha}}


class Receipt(unittest.TestCase):
    def test_allowlist_and_single_cas(self):
        box = Box()
        doc = sample()
        doc["debug"] = "private sample"
        self.assertEqual(vr.publish(box, doc), "confirmed")
        self.assertEqual(
            json.loads(box.data),
            dict(
                catalog="cos-media-1",
                state="verified",
                checks=dict.fromkeys(("suite", "cpu", "rtx3090", "cleanup"), "pass"),
            ),
        )
        vr.publish(box, {})
        self.assertEqual(len(box.writes), 1)

    def test_wrong_owner_changed_slot_and_ambiguous_write(self):
        b = Box()
        b.allow = False
        with self.assertRaises(PermissionError):
            vr.publish(b, sample())
        b.allow = True
        b.data = b"{}"
        vr.publish(b, sample())
        self.assertFalse(b.writes)
        b = Box()
        b.timeout = True
        self.assertEqual(vr.publish(b, sample()), "delivery not confirmed")
        self.assertEqual(len(b.writes), 1)

    def test_no_detection_only_or_cpu_fallback(self):
        for path, bad in (
            ("vision.gpu.provider", "CPUExecutionProvider"),
            ("vision.gpu.profiled_nodes", 0),
            ("vision.gpu.frames", 6),
            ("vision.min_cosine", 0.998),
            ("vision.min_cosine", float("nan")),
            ("vision.top1_matches", 31),
            ("vision.sha256", "bad"),
            ("vision.adapter", True),
            ("gpu_verified", 1),
            ("gpu_limit", "busy"),
            ("hardware.rtx3090", "unknown"),
            ("dxgi_enumerated", False),
        ):
            doc = sample()
            obj = doc
            for key in path.split(".")[:-1]:
                obj = obj[key]
            obj[path.split(".")[-1]] = bad
            self.assertNotEqual(vr.summary(doc)["checks"]["rtx3090"], "pass", path)
        for field in ("wheels", "removed", "public_suite_passed", "public_fixtures"):
            self.assertEqual(
                vr.summary(dict(sample(), **{field: False}))["state"], "partial"
            )

    def test_bounded_wait_only_when_busy(self):
        busy = dict(rtx3090="detected", free_mib=10000, gpu_utilization=85)
        quiet = dict(busy, gpu_utilization=15)
        sleep = []
        readings = iter([busy, busy, quiet])
        self.assertTrue(
            available(
                lambda: next(readings), 1200, sleep=sleep.append, now=lambda: sum(sleep)
            )
        )
        self.assertEqual(sleep, [20, 20])
        sleep.clear()
        self.assertFalse(
            available(lambda: busy, 25, sleep=sleep.append, now=lambda: sum(sleep))
        )
        self.assertEqual(sleep, [20, 5])
        self.assertFalse(
            available(lambda: dict(rtx3090="unavailable"), 1200, sleep=self.fail)
        )

    def test_cpu_only_partial(self):
        x = sample()
        x["vision"].update(rtx3090="not_tested")
        x["gpu_verified"] = False
        self.assertEqual(vr.summary(x)["checks"]["rtx3090"], "unavailable")
