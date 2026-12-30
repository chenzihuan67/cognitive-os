"""One task lookup, privacy of failed writes and concurrent submissions."""

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from compute_lab.jobs import Lab, encode, save

KEY = "7" * 32
SUM = {"op": "sum", "data": {"values": [2, 7]}}


class QueueIO(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lab = Lab(Path(temp.name) / "state")
        # Windows TEMP may use an 8.3 alias. Compare paths under the same
        # canonical directory, still requiring exactly one matching payload.
        self.root = self.lab.root

    def test_point_lookup_returns_only_the_original_fields(self):
        self.lab.submit(KEY, SUM)
        self.lab.submit("8" * 32, SUM)
        pending = self.lab.queue.jobs()[0]
        with patch.object(self.lab.queue, "jobs", side_effect=AssertionError):
            self.assertEqual(self.lab.status(KEY), pending)
            done = self.lab.work(KEY)
            self.assertEqual(done, self.lab.status(KEY))
            self.assertEqual(
                set(done), set(pending) | {"result", "checkpoint_verified"}
            )
            self.assertNotIn("argv", done)
            self.assertNotIn("_seal", done["result"])
            self.assertEqual(done["result"]["value"], 9)
            with self.assertRaises(ValueError):
                self.lab.status("1" * 32)

    def test_failed_write_leaves_old_receipt_and_no_input_copy(self):
        target = self.root / "report.json"
        save(target, {"version": 1})
        original = set(self.root.iterdir())
        for failure in ("os.replace", "os.fsync"):
            with (
                patch("compute_lab.jobs." + failure, side_effect=OSError),
                self.assertRaises(OSError),
            ):
                save(target, {"version": 2, "text": "fixture"})
            self.assertEqual(json.loads(target.read_bytes()), {"version": 1})
            self.assertEqual(set(self.root.iterdir()), original)
        with self.assertRaises(ValueError):
            save(target, {"invalid": float("inf")})
        self.assertEqual(set(self.root.iterdir()), original)

    def submit_at_once(self, requests):
        barrier = threading.Barrier(len(requests), timeout=15)
        clients = [Lab(self.root) for _ in requests]

        def send(lab, request):
            enqueue = lab.queue.enqueue

            def synchronized(*args):
                barrier.wait()
                return enqueue(*args)

            with patch.object(lab.queue, "enqueue", synchronized):
                try:
                    return lab.submit(KEY, request)["digest"]
                except ValueError:
                    return None

        with ThreadPoolExecutor(max_workers=len(requests)) as workers:
            results = list(workers.map(send, clients, requests))
        with closing(self.lab.queue.connect()) as db:
            rows = db.execute("SELECT argv FROM jobs").fetchall()
            self.assertEqual(len(rows), 1)
            winner = json.loads(rows[0][0])[-1]
        self.assertEqual(set(self.root.glob(KEY + ".*")), {self.lab.path(KEY, winner)})
        req = self.lab.request(KEY, winner)
        self.assertEqual(winner, sha256(encode(req)).hexdigest())
        self.assertEqual(
            self.lab.work(KEY)["result"]["value"], sum(req["data"]["values"])
        )
        return winner, results

    def test_competing_content_never_leaves_losing_payload(self):
        winner, results = self.submit_at_once(
            [SUM, {"op": "sum", "data": {"values": [-1, 42]}}]
        )
        self.assertCountEqual(results, [winner, None])

    def test_concurrent_duplicate_keeps_shared_request(self):
        winner, results = self.submit_at_once([SUM, SUM])
        self.assertEqual(results, [winner, winner])
