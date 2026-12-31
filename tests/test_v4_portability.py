"""Disposable spawn-mode rehearsals. Windows qualification requires a Windows run."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cognitive_os import instance_archive
from cognitive_os.queue import JobQueue
from cognitive_os.task_core import Core, cpu, inspection
from init_instance import initialize


def _open(config, legacy, gate):
    gate.wait(timeout=20)
    try:
        if legacy:
            JobQueue(config)
            return "jobs.sqlite3"
        Core(config, "owner")
        return "tasks.sqlite3"
    except inspection.MixedAuthority:
        return None


def _hold(config, ready, release):
    core = Core(config, "owner")
    with inspection.selecting(core.path):
        ready.set()
        release.wait(timeout=30)


class PortableAuthority(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "临时 工作区")
        self.ctx = multiprocessing.get_context("spawn")

    def test_process_race_unicode_and_spaces(self):
        with self.ctx.Manager() as manager, ProcessPoolExecutor(2, mp_context=self.ctx) as pool:
            gate = manager.Barrier(2)
            futures = [pool.submit(_open, self.config, legacy, gate) for legacy in (True, False)]
            results = [f.result(timeout=30) for f in futures]
        self.assertEqual(results.count(None), 1)
        self.assertEqual([p.name for p in (self.config.parent / ".cognitive-os").glob("*.sqlite3")],
                         [r for r in results if r])

    def test_process_exit_releases_selection_but_never_changes_authority(self):
        ready, release = self.ctx.Event(), self.ctx.Event()
        child = self.ctx.Process(target=_hold, args=(self.config, ready, release))
        child.start()
        try:
            self.assertTrue(ready.wait(timeout=20))
        finally:
            if child.is_alive():
                child.terminate()
            child.join(timeout=10)
        self.assertIsNotNone(child.exitcode)
        self.assertNotEqual(child.exitcode, 0)
        with self.assertRaises(inspection.MixedAuthority):
            JobQueue(self.config)
        core = Core(self.config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        backup = self.root / "冷备 1"
        anchor = instance_archive.build(self.config.parent, backup)
        restored = self.root / "还原 1"
        instance_archive.build(backup, restored, anchor)
        with inspection.readonly(restored / "data" / ".cognitive-os" / "tasks.sqlite3") as db:
            self.assertEqual(db.execute("SELECT id FROM workflows").fetchone()[0], cpu.FLOW)
