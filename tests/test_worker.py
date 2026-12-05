import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
import unittest
from unittest.mock import patch

from cognitive_os.queue import JobQueue
from cognitive_os.worker import BrowserWorker


class WorkerTests(unittest.TestCase):
    def test_background_and_fifo(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            instance = root / "instance.toml"
            instance.write_text('schema_version = 1\n[projects.lab]\nruntime = "external"\nworkspace = "projects/lab"\n', encoding="utf-8")
            queue = JobQueue(instance)
            lock = Lock()
            worker = BrowserWorker(queue, lock)
            ids = [queue.enqueue("lab", [sys.executable, "-c", "pass"]) for _ in range(3)]
            entered, release = Event(), Event()
            calls = []

            def run(plan, argv):
                calls.append(1)
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test deadline")
                return 0

            with patch.dict("cognitive_os.queue.ADAPTERS", {"external": run}):
                thread = None
                try:
                    with lock:
                        worker.submit(ids[1])
                        self.assertFalse(worker.active())
                        self.assertTrue(worker.kick(manual=True))
                        thread = worker.thread
                    self.assertTrue(entered.wait(5))
                    # This lock is available while the first job is executing.
                    self.assertTrue(lock.acquire(timeout=1))
                    try:
                        worker.submit(ids[1])
                        self.assertFalse(worker.kick(manual=True))
                    finally:
                        lock.release()
                finally:
                    release.set()
                    if thread is not None:
                        thread.join(5)
                self.assertFalse(worker.active())
                self.assertEqual([j["state"] for j in queue.jobs()],
                                 ["succeeded", "succeeded", "pending"])
                self.assertEqual(len(calls), 2)
