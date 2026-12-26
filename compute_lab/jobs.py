"""Dedicated plugin state. Only an owner process may open this queue."""

import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from cognitive_os.queue import JobQueue

from .local import OPS, ROOT, compute, require
from .providers import ADAPTERS, PROMPTS, external, infer, run_suite

INSTANCE = (
    'schema_version = 1\n[projects.compute]\nruntime = "external"\nworkspace = "work"\n'
)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(encode(value))
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def route(req):
    require(type(req) is dict and set(req) == {"op", "data"})
    op, data = req["op"], req["data"]
    require(type(op) is str and type(data) is dict)
    if op in OPS:
        compute(op, data)  # validate before persistence
        return "cpu"
    if op == "tests":
        require(not data)
        return "cpu"
    if op == "probe":
        require(set(data) == {"provider"} and data["provider"] in ADAPTERS)
        return "probe"
    require(
        op == "advice" and set(data) == {"task", "privacy", "difficulty", "provider"}
    )
    require(data["task"] in PROMPTS and data["privacy"] in ("local", "public"))
    require(data["difficulty"] in ("low", "high"))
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


def permitted(permit, key, backend, digest):
    return (
        type(permit) is dict
        and permit.get("id") == key
        and permit.get("provider") == backend
        and permit.get("digest") == digest
        and permit.get("personal_subscription_only") is True
        and permit.get("paid_fallback_disabled") is True
        and permit.get("reliable") is True
        and type(permit.get("remaining")) is int
        and permit["remaining"] > 0
        and type(permit.get("expires")) is int
        and time.time() < permit["expires"] <= time.time() + 300
        and type(permit.get("profile")) is str
        and Path(permit["profile"]).is_absolute()
        and Path(permit["profile"]).is_dir()
    )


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
        save(path, request)
        # Inert marker: an accidental core work-once cannot launch a provider.
        argv = [sys.executable, "-I", "-S", "-c", "raise SystemExit(78)", digest]
        try:
            self.queue.enqueue("compute", argv, key)
        except sqlite3.IntegrityError:
            from contextlib import closing

            with closing(self.queue.connect()) as db:
                row = db.execute("SELECT argv FROM jobs WHERE id=?", (key,)).fetchone()
                require(row and json.loads(row[0])[-1] == digest)
        return {"id": key, "route": backend, "digest": digest}

    def status(self, key):
        receipt = self.path(key, "result")
        job = next((j for j in self.queue.jobs() if j["id"] == key), None)
        require(job)
        if receipt.exists():
            job["result"] = json.loads(receipt.read_bytes())
        return job

    def cancel(self, key):
        if self.status(key)["state"] == "pending":
            self.queue.cancel(key)
        else:
            require(self.status(key)["state"] == "running")
            self.path(key, "cancel").touch()
        return self.status(key)

    def work(self, key, *, permit=None, model=None):
        self.path(key, "result")
        job = self.queue.claim(key)
        if not job:
            return self.status(key)
        start = time.monotonic()
        digest = json.loads(job["argv"])[-1]
        require(re.fullmatch("[0-9a-f]{64}", digest))
        raw = self.path(key, digest).read_bytes()
        require(sha256(raw).hexdigest() == digest)
        req = json.loads(raw)
        backend = route(req)
        data, op = req["data"], req["op"]
        if backend == "owner-selection":
            selected = permit.get("provider") if type(permit) is dict else None
            if type(selected) is str and selected in ADAPTERS:
                backend = selected
            else:
                permit = None
        cancelled = self.path(key, "cancel").exists
        if cancelled():
            result = {"status": "cancelled"}
        elif op in OPS:
            result = {"status": "ok", "value": compute(op, data)}
        elif op == "tests":
            result = run_suite(cancelled)
        elif backend == "probe":
            result = external(data["provider"], "check", cancelled, probe=True)
        elif backend == "ollama":
            result = infer(data["task"], model, cancelled)
        elif (self.root / (backend + ".hold")).exists() or not permitted(
            permit, key, backend, digest
        ):
            result = {"status": "blocked"}
        else:
            hold = self.root / (backend + ".hold")
            # Only the owner may clear an unresolved attempt after reconciliation.
            hold.touch(exist_ok=False)
            result = external(
                backend, data["task"], cancelled, profile=Path(permit["profile"])
            )
            if result["status"] == "ok":
                hold.unlink()
        result.update(
            route=backend,
            elapsed_ms=round(1000 * (time.monotonic() - start)),
            digest=digest,
        )
        save(self.path(key, "result"), result)
        ok = result["status"] == "ok"
        self.queue.finish(key, "succeeded" if ok else "failed", 0 if ok else 1)
        return self.status(key)
