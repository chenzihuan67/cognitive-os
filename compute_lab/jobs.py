"""Dedicated plugin state. Only an owner process may open this queue."""

import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from cognitive_os.queue import JobQueue

from .dispatch import choose, permitted
from .local import OPS, ROOT, compute, require, validate
from .pair import unique
from .protocol import CLIENTS, client
from .providers import ADAPTERS, PROMPTS, external, infer, run_suite

INSTANCE = (
    'schema_version = 1\n[projects.compute]\nruntime = "external"\nworkspace = "work"\n'
)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def save(path, value):
    payload = encode(value)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            pending = Path(temp.name)
            temp.write(payload)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(pending, path)
    except BaseException:
        # A failed flush or rename must not strand another copy of a local log.
        if pending is not None:
            pending.unlink(missing_ok=True)
        raise


def route(req):
    require(type(req) is dict and set(req) == {"op", "data"})
    op, data = req["op"], req["data"]
    require(type(op) is str and type(data) is dict)
    if op in OPS:
        validate(op, data)
        return "cpu"
    if op == "tests":
        require(not data)
        return "cpu"
    if op == "client":
        require(set(data) == {"provider"} and data["provider"] in CLIENTS)
        return "client"
    if op == "probe":
        require(set(data) == {"provider"} and data["provider"] in ADAPTERS)
        return "probe"
    require(
        op == "advice" and set(data) == {"task", "privacy", "difficulty", "provider"}
    )
    require(data["task"] in PROMPTS and data["privacy"] in ("local", "public"))
    require(data["difficulty"] in ("low", "high"))
    if data["task"] == "layout":
        require(data["provider"] in ("auto", "ollama") and data["difficulty"] == "low")
    if data["provider"] == "auto":
        if data["difficulty"] == "low":
            return "ollama"
        require(data["privacy"] == "public")
        return "owner-selection"
    if data["provider"] == "ollama":
        require(data["difficulty"] == "low")
        return "ollama"
    require(data["privacy"] == "public" and data["provider"] in ADAPTERS)
    return data["provider"]


class Lab:
    def __init__(self, directory):
        require(not os.environ.get("COS_COMPUTE_CHILD"))
        root = Path(directory).resolve()
        require(ROOT != root and ROOT not in root.parents and root not in ROOT.parents)
        config = root / "instance.toml"
        if not root.exists():
            root.mkdir(mode=0o700)
            config.write_text(INSTANCE, encoding="utf8")
        require(
            config.resolve() == config and config.read_text(encoding="utf8") == INSTANCE
        )
        self.root = root
        self.queue = JobQueue(config)

    def path(self, key, suffix):
        require(re.fullmatch("[0-9a-f]{32}", key))
        target = self.root / (key + "." + suffix)
        require(target.resolve() == target)
        return target

    def submit(self, key, request):
        backend = route(request)
        body = encode(request)
        require(len(body) <= 512000)
        digest = sha256(body).hexdigest()
        path = self.path(key, digest)
        with closing(self.queue.connect()) as db:
            previous = db.execute("SELECT argv FROM jobs WHERE id=?", (key,)).fetchone()
            if previous:
                require(json.loads(previous[0])[-1] == digest)
                return {"id": key, "route": backend, "digest": digest}
        save(path, request)
        # Inert marker: an accidental core work-once cannot launch a provider.
        argv = [sys.executable, "-I", "-S", "-c", "raise SystemExit(78)", digest]
        try:
            self.queue.enqueue("compute", argv, key)
        except sqlite3.IntegrityError:
            with closing(self.queue.connect()) as db:
                row = db.execute("SELECT argv FROM jobs WHERE id=?", (key,)).fetchone()
                if row and json.loads(row[0])[-1] != digest:
                    # Immutable queue ID. Only remove the losing request's
                    # content-addressed file, never the winner or a shared copy.
                    path.unlink(missing_ok=True)
                    raise ValueError(
                        "job already exists with different input"
                    ) from None
                require(row)
        return {"id": key, "route": backend, "digest": digest}

    @staticmethod
    def seal(key, result):
        # Detect corruption and accidental cross-job copies, not malicious owners.
        return sha256(encode(["compute-receipt-v1", key, result])).hexdigest()

    def finish(self, key, result):
        ok = result["status"] == "ok"
        state = "succeeded" if ok else "failed"
        try:
            self.queue.finish(key, state, 0 if ok else 1)
        except ValueError:
            # A simultaneous recovery may already have finalized this receipt.
            if self.status(key)["state"] != state:
                raise

    def recover(self, key):
        job = self.status(key)
        if job["state"] == "running" and job.get("checkpoint_verified") is True:
            self.finish(key, job["result"])
            return self.status(key)
        return job

    def status(self, key):
        receipt = self.path(key, "result")
        # Fetch a consistent public projection by primary key. Avoid loading
        # every other job and never expose the private argv in the response.
        with closing(self.queue.connect()) as db:
            row = db.execute(
                "SELECT id, project, state, created_at, started_at, finished_at, "
                "exit_code, error, argv FROM jobs WHERE id=? AND project='compute'",
                (key,),
            ).fetchone()
        require(row)
        job = dict(row)
        argv = job.pop("argv")
        if receipt.exists():
            require(receipt.stat().st_size <= 1048576)
            result = json.loads(receipt.read_bytes(), object_pairs_hook=unique)
            require(type(result) is dict)
            require(result.get("digest") == json.loads(argv)[-1])
            if "_seal" in result:
                seal = result.pop("_seal")
                require(seal == self.seal(key, result))
                job["checkpoint_verified"] = True
            else:
                # Older files are informational only. Never finish a running
                # job from an unsealed result.
                require(job["state"] != "running")
            job["result"] = result
        return job

    def cancel(self, key):
        if self.status(key)["state"] == "pending":
            self.queue.cancel(key)
        else:
            require(self.status(key)["state"] == "running")
            self.path(key, "cancel").touch()
        return self.status(key)

    def request(self, key, digest):
        require(re.fullmatch("[0-9a-f]{64}", digest))
        path = self.path(key, digest)
        require(path.stat().st_size <= 512000)
        raw = path.read_bytes()
        require(sha256(raw).hexdigest() == digest)
        return json.loads(raw, object_pairs_hook=unique)

    def drain(self, limit=32):
        """Bounded FIFO batch. Never start an inference or wait on a worker."""
        require(type(limit) is int and 1 <= limit <= 128)
        outcomes = []
        reason = "limit"
        for _ in range(limit):
            with closing(self.queue.connect()) as db:
                row = db.execute(
                    "SELECT id,argv,state FROM jobs WHERE state IN ('pending','running') ORDER BY rowid LIMIT 1"
                ).fetchone()
            if not row:
                reason = "empty"
                break
            if row["state"] == "running":
                recovered = self.recover(row["id"])
                if recovered["state"] in ("succeeded", "failed"):
                    outcomes.append(
                        {
                            "id": row["id"],
                            "state": recovered["state"],
                            "status": recovered["result"]["status"],
                            "recovered": True,
                        }
                    )
                    continue
                reason = "running"
                break
            key = row["id"]
            req = self.request(key, json.loads(row["argv"])[-1])
            if route(req) not in ("cpu", "probe", "client"):
                reason = "owner_required"
                break
            job = self.work(key)
            if job["state"] in ("pending", "running"):
                reason = "busy"
                break
            outcomes.append(
                {
                    "id": key,
                    "state": job["state"],
                    "status": job.get("result", {}).get("status"),
                }
            )
        return {"stop": reason, "jobs": outcomes}

    def work(self, key, *, permit=None, model=None):
        self.path(key, "result")
        job = self.queue.claim(key)
        if not job:
            return self.recover(key)
        start = time.monotonic()
        digest = json.loads(job["argv"])[-1]
        req = self.request(key, digest)
        backend = route(req)
        data, op = req["data"], req["op"]
        if (
            (backend in ADAPTERS or backend == "owner-selection")
            and isinstance(permit, dict)
            and "offers" in permit
        ):
            try:
                permit = choose(self.root, key, digest, data, permit)
            except (TypeError, ValueError, OSError):
                permit = None
        if backend == "owner-selection":
            selected = permit.get("provider") if type(permit) is dict else None
            if type(selected) is str and selected in ADAPTERS:
                backend = selected
            else:
                permit = None
        cancelled = self.path(key, "cancel").exists
        hold = None
        if cancelled():
            result = {"status": "cancelled"}
        elif op in OPS:
            try:
                result = {"status": "ok", "value": compute(op, data)}
            except (ValueError, OSError):
                # No child or external side effect exists in these pure operations.
                result = {"status": "invalid_evidence"}
        elif op == "tests":
            result = run_suite(cancelled)
        elif backend == "client":
            result = client(data["provider"], cancelled)
        elif backend == "probe":
            result = external(data["provider"], "check", cancelled, probe=True)
        elif backend == "ollama":
            result = infer(data["task"], model, cancelled)
        elif (self.root / (backend + ".hold")).exists() or not permitted(
            permit, key, backend, digest, data["task"]
        ):
            result = {"status": "blocked"}
        else:
            hold = self.root / (backend + ".hold")
            # Only the owner may clear an unresolved attempt after reconciliation.
            hold.touch(exist_ok=False)
            result = external(
                backend, data["task"], cancelled, profile=Path(permit["profile"])
            )
        result.update(
            route=backend,
            elapsed_ms=round(1000 * (time.monotonic() - start)),
            digest=digest,
        )
        save(self.path(key, "result"), dict(result, _seal=self.seal(key, result)))
        self.finish(key, result)
        # Keep the provider blocked if a successful reply cannot be recorded.
        # An interrupted save is an unknown outcome, never grounds to resubmit.
        if hold is not None and result["status"] == "ok":
            hold.unlink()
        return self.status(key)
