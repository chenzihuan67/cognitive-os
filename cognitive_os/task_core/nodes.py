"""Multi-node execution foundation: NodeDriver, capability registry, principal/quota isolation, and ACP stdio adapter.

Strict boundaries:
- Principals (account/billing subjects) are isolated; quota exhaustion never auto-switches accounts.
- Metered billing scopes require explicit per-dispatch approval.
- No raw credentials are stored or copied into child process environments.
- Uncertain driver outcomes (timeout, crash, protocol error) call core.lost() and hold leases
  until explicit owner confirm_stopped.
"""
from dataclasses import dataclass
import json
import os
import subprocess
import time
from threading import RLock
from uuid import uuid4

from . import Core, RESOURCES, check_hash, digest, identifier, integer

PROTOCOLS = ("local", "acp_stdio", "codex_stdio")
BILLING_SCOPES = ("local_free", "subscription", "api_metered")
ACP_PROTOCOL_VERSION = 1


class QuotaExhaustedError(PermissionError):
    """Raised when a principal's quota window or budget is exhausted. Never auto-switches."""


@dataclass(frozen=True)
class Principal:
    principal_id: str
    provider: str
    billing_scope: str = "local_free"
    allow_metered: bool = False
    max_budget_units: int = 10
    window_seconds: int = 3600
    credential_ref: str | None = None

    def __post_init__(self):
        identifier(self.principal_id)
        identifier(self.provider)
        if self.billing_scope not in BILLING_SCOPES:
            raise ValueError("unsupported billing scope")
        if type(self.allow_metered) is not bool:
            raise ValueError("allow_metered must be bool")
        integer(self.max_budget_units, 1, 10**9)
        integer(self.window_seconds, 1, 86400 * 30)
        if self.credential_ref is not None:
            identifier(self.credential_ref)


@dataclass(frozen=True)
class NodeRegistration:
    node_id: str
    principal_id: str
    capabilities: tuple
    protocol: str
    pin: str
    max_concurrent: int = 1

    def __post_init__(self):
        identifier(self.node_id)
        identifier(self.principal_id)
        if self.protocol not in PROTOCOLS:
            raise ValueError("unsupported node protocol")
        check_hash(self.pin)
        integer(self.max_concurrent, 1, 64)
        if type(self.capabilities) is not tuple or not self.capabilities:
            raise ValueError("capabilities must be a non-empty tuple")
        for cap in self.capabilities:
            if cap not in RESOURCES:
                raise ValueError(f"unsupported capability: {cap}")


class NodeRegistry:
    """Tracks principals, nodes, capabilities, and rolling per-principal quota windows."""

    def __init__(self, *, clock=time.monotonic):
        self._lock = RLock()
        self._clock = clock
        self._principals = {}
        self._nodes = {}
        self._usage = {}  # principal_id -> list[(timestamp, units)]

    def register_principal(self, principal):
        if not isinstance(principal, Principal):
            raise ValueError("expected Principal")
        if principal.principal_id in self._principals:
            raise ValueError("principal already registered")
        self._principals[principal.principal_id] = principal
        self._usage[principal.principal_id] = []

    def register_node(self, node):
        if not isinstance(node, NodeRegistration):
            raise ValueError("expected NodeRegistration")
        if node.principal_id not in self._principals:
            raise ValueError("unknown principal")
        if node.node_id in self._nodes:
            raise ValueError("node already registered")
        self._nodes[node.node_id] = node

    def principal_of(self, node_id):
        node = self._nodes[node_id]
        return self._principals[node.principal_id]

    def node(self, node_id):
        return self._nodes[node_id]

    def nodes_for(self, capability, *, principal_id=None):
        result = []
        for node in self._nodes.values():
            if capability not in node.capabilities:
                continue
            if principal_id is not None and node.principal_id != principal_id:
                continue
            result.append(node)
        return result

    def quota_status(self, principal_id):
        with self._lock:
            return self._status(principal_id)

    def _status(self, principal_id):
        principal = self._principals[principal_id]
        now = self._clock()
        cutoff = now - principal.window_seconds
        entries = [(ts, u) for ts, u in self._usage[principal_id] if ts > cutoff]
        self._usage[principal_id] = entries
        used = sum(u for _, u in entries)
        return {
            "principal_id": principal_id,
            "billing_scope": principal.billing_scope,
            "used": used,
            "unit": "host_budget_units",
            "actual_cost": None,
            "scope": "registry_lifetime",
            "limit": principal.max_budget_units,
            "remaining": max(0, principal.max_budget_units - used),
            "window_seconds": principal.window_seconds,
        }

    def check_and_consume(self, node_id, cost_units=1, *, explicit_cost_approved=False):
        with self._lock:
            return self._consume(node_id, cost_units, explicit_cost_approved)

    def _consume(self, node_id, cost_units, explicit_cost_approved, start=None):
        integer(cost_units, 1, 10**6)
        principal = self.principal_of(node_id)
        if principal.billing_scope == "api_metered":
            if not (principal.allow_metered and explicit_cost_approved is True):
                raise PermissionError("metered billing requires explicit approval")
        status = self.quota_status(principal.principal_id)
        if status["used"] + cost_units > status["limit"]:
            raise QuotaExhaustedError(
                f"principal {principal.principal_id} quota exhausted ({status['used']}/{status['limit']})"
            )
        # Serialize the decision through dispatch, never across driver I/O.
        stamp = self._clock()
        if start is not None:
            ticket = start()
            if ticket is None:
                return None
        self._usage[principal.principal_id].append((stamp, cost_units))
        if start is not None:
            return ticket
        return self.quota_status(principal.principal_id)


class NodeDriver:
    """Base protocol for replaceable task_core execution drivers."""

    def __init__(self, registry, node_id):
        self.registry = registry
        self.node_id = identifier(node_id)
        self.registration = registry.node(node_id)

    def _invoke(self, ticket, session, input_bytes):
        raise NotImplementedError

    def execute_task(self, core, task, *, input_bytes, capability=None,
                     cost_units=1, explicit_cost_approved=False):
        if not isinstance(core, Core) or type(input_bytes) is not bytes:
            raise ValueError("invalid execution arguments")
        if capability is not None and capability not in self.registration.capabilities:
            raise PermissionError("node does not support capability")
        pin = self.registration.pin
        session = uuid4().hex

        def start():
            ticket = core.claim(task, self.node_id, pin, capability=capability,
                                node_capabilities=self.registration.capabilities,
                                node_limit=self.registration.max_concurrent)
            if ticket and core.dispatch(ticket, self.node_id, pin, input_bytes, session):
                return ticket
            return None

        with self.registry._lock:
            ticket = self.registry._consume(self.node_id, cost_units, explicit_cost_approved, start)
        if ticket is None:
            return None
        try:
            output = self._invoke(ticket, session, input_bytes)
            if type(output) is not bytes or not output:
                raise ValueError("driver produced invalid output bytes")
            core.completed(ticket, self.node_id, pin, session, ticket.attempt, output)
            return core.status(core.owner, task), output
        except Exception:
            core.lost(ticket)
            raise


class ACPStdioDriver(NodeDriver):
    """Replaceable ACP JSON-RPC 2.0 stdio driver with isolated subprocess environment."""

    def __init__(self, registry, node_id, argv, *, timeout=10.0):
        super().__init__(registry, node_id)
        if self.registration.protocol != "acp_stdio":
            raise ValueError("node registration protocol mismatch")
        if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(a, str) for a in argv):
            raise ValueError("invalid driver argv")
        self.argv = list(argv)
        self.timeout = float(timeout)

    @staticmethod
    def _clean_env():
        # Never copy parent secrets/tokens into external agent subprocesses.
        keep = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _invoke(self, ticket, session, input_bytes):
        with subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self._clean_env(),
        ) as proc:
            try:
                messages = [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": ACP_PROTOCOL_VERSION, "clientCapabilities": {}}},
                    {"jsonrpc": "2.0", "id": 2, "method": "session/new",
                     "params": {"sessionId": session, "taskId": ticket.task}},
                    {"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
                     "params": {"sessionId": session,
                                "prompt": [{"type": "text", "text": input_bytes.decode("utf-8")}]}},
                ]
                payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
                stdout, stderr = proc.communicate(input=payload, timeout=self.timeout)
                if proc.returncode != 0:
                    raise RuntimeError(f"ACP process exited {proc.returncode}: {stderr.strip()[:200]}")
                responses = {}
                for line in stdout.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    if "id" in obj:
                        responses[obj["id"]] = obj
                for expected_id in (1, 2, 3):
                    if expected_id not in responses or "error" in responses[expected_id]:
                        raise ValueError(f"ACP handshake/prompt failed at step {expected_id}")
                result = responses[3]["result"]
                if type(result) is not dict or result.get("stopReason") != "end_turn":
                    raise ValueError("ACP session did not complete with end_turn")
                return json.dumps({
                    "protocol": "acp",
                    "node": self.node_id,
                    "session": session,
                    "result": result,
                }, sort_keys=True, separators=(",", ":")).encode("utf-8")
            except Exception:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                raise
