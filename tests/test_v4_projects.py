"""Explicit project scope, artifact certification and transactional closure."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os import instance_archive, studio_server
from cognitive_os.task_core import Core, cpu, projects
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


class Projects(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "fixture")
        self.core = Core(self.config, cpu.OWNER)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.deadline = int(time.time()) + 1200
        self.project = "1"*32
        self.empty = self.post("create_project", confirmed=True)
        self.submit = dict(request="a"*32, values=[66,19], deadline=self.deadline)

    def post(self, operation, **args):
        return self.app.local_request("cpuTask", dict(operation=operation, project=self.project, **args))

    def summary(self):
        return projects.listing(self.core.path)[0]

    def close(self):
        return self.post("close_project", seal=self.summary()["seal"], confirmed=True)

    def ready(self):
        item = self.post("submit", **self.submit)
        self.post("authorize", task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                  until=self.deadline, confirmed=True)
        return item

    def test_explicit_joint_queue_prioritizes_waiter_under_one_budget(self):
        from cognitive_os.task_core import cpu_batch
        from cognitive_os.task_core.nodes import Principal

        def ready(num, deadline):
            item = self.post("submit", request=f"{num:032x}", values=[num, 1], deadline=deadline)
            auth = self.post("authorize", task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                             until=deadline, confirmed=True)
            return {**{k:auth[k] for k in ("task", "revision", "fingerprint")}, "project":self.project}

        oldest = ready(1, self.deadline)
        self.project = "2"*32
        self.post("create_project", confirmed=True)
        for i in range(8):
            peer = ready(10+i, self.deadline)
            self.post("execute", **{k:v for k, v in peer.items() if k != "project"})
        urgent = ready(2, self.deadline - 100)
        outside = ready(3, self.deadline - 200)
        policy = dict(principal=Principal("host", "local", max_budget_units=1),
                      confirmed=True, stop=lambda: False)
        path = self.core.path
        with self.assertRaises(PermissionError):
            cpu_batch.run_projects(path, [urgent, dict(oldest, project=self.project)], **policy)
        with self.assertRaises(ValueError):
            cpu_batch.run_projects(path, [urgent, dict(oldest, project=None)], **policy)
        self.assertIsNone(self.core.status("owner", urgent["task"])["current_attempt"])
        result = cpu_batch.run_projects(path, [urgent, oldest], **policy)
        self.assertEqual(result["review"], [oldest["task"]])
        self.assertEqual(result["reason"], "budget")
        self.assertEqual(cpu_batch.run_projects(path, [urgent], **policy)["reason"], "budget")
        for entry in (urgent, outside):
            self.assertIsNone(self.core.status("owner", entry["task"])["current_attempt"])

    def test_project_scope_and_stale_snapshot(self):
        item = self.ready()
        task = item["task"]
        self.app.local_request("cpuTask", dict(operation="create_project", project="2"*32, confirmed=True))
        for extra in ({}, {"project":"2"*32}):
            with self.assertRaises(PermissionError):
                self.app.local_request("cpuTask", dict(operation="inspect", task=task, **extra))
        with self.assertRaises(ValueError):
            studio_server.dispatch(self.app, "cpuTask", dict(operation="projects"), request_role="test")
        with self.assertRaises(PermissionError):
            self.close()
        done = self.post("execute", task=task, revision=1, fingerprint=item["fingerprint"])
        with self.assertRaises(PermissionError):
            self.close()
        self.post("review", task=task, attempt=done["attempt"], artifact_digest=done["artifact_digest"],
                  expected=47, accept=True, confirmed=True)
        with self.assertRaises(PermissionError):
            self.post("close_project", seal=self.empty["seal"], confirmed=True)
        original = cpu.object_path(self.core.path, done["attempt"])
        original.write_bytes(b"48")
        with self.assertRaises(ValueError):
            self.close()
        original.write_bytes(b"47")
        self.assertEqual(self.close()["state"], "closed")
        with self.assertRaises(PermissionError):
            self.post("submit", **{**self.submit, "request":"b"*32})
        self.assertEqual(self.post("inspect", task=task)["result"], 47)
        anchor = instance_archive.build(self.config.parent, self.root / "backup")
        instance_archive.build(self.root / "backup", self.root / "restore", anchor)

    def test_unknown_and_cancel_requested_hold(self):
        info = self.ready()
        task = info["task"]
        ticket = self.core.claim(task, "local-difference", info["pin"])
        self.core.dispatch(ticket, "local-difference", info["pin"], b"[66,19]", "running")
        self.core.lost(ticket)
        with self.assertRaises(PermissionError):
            self.close()
        self.post("cancel", task=task, confirmed=True)
        with self.assertRaises(PermissionError):
            self.close()
        self.assertTrue(self.core.resources("owner"))

    def test_close_submit_race(self):
        def race(op):
            try:
                if op:
                    return self.post("submit", **self.submit)["state"]
                return self.post("close_project", seal=self.empty["seal"], confirmed=True)["state"]
            except (ValueError, PermissionError):
                return "refused"

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(race, (False, True)))
        self.assertEqual(results.count("refused"), 1)
        current = self.summary()
        self.assertIn((current["state"], current["tasks"]), [("open",1), ("closed",0)])
