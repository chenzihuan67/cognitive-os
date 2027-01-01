"""Multi-node execution foundation: NodeDriver, capability registry, principal/quota isolation, and ACP stdio adapter.

Strict boundaries:
- Principals (account/billing subjects) are isolated; quota exhaustion never auto-switches accounts.
- Metered billing scopes require explicit per-dispatch approval.
- No raw credentials are stored or copied into child process environments.
- Uncertain driver outcomes (timeout, crash, protocol error) call core.lost() and hold leases
  until explicit owner confirm_stopped.
"""
from contextlib import ExitStack
from dataclasses import dataclass
import asyncio
import json
import math
import os
from tempfile import TemporaryDirectory
import time
from threading import Event, RLock
from uuid import uuid4

from . import Core, RESOURCES, check_hash, digest, event, identifier, integer

PROTOCOLS = ("local", "acp_stdio", "codex_stdio")
BILLING_SCOPES = ("local_free", "subscription", "api_metered")
ACP_PROTOCOL_VERSION = 1


class AdmissionStop(Event):
    """Serialize a host stop with the last check and commit, never with driver I/O."""

    def __init__(self):
        super().__init__()
        self.commit_lock = RLock()

    def set(self):
        with self.commit_lock:
            super().set()


class ProgramChanged(PermissionError):
    """The host program changed before admission and the charge were committed."""


class SelectionChanged(PermissionError):
    """An original task or grant no longer matches the selected terms."""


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


def _budget_session(attempt, key, units):
    return "hb1_" + digest(f"{attempt}:{key}:{units}".encode())


def budget_entries(db):
    """Require exactly one charge adjacent to every budgeted dispatch."""
    expected = {r[0] for r in db.execute("""SELECT id FROM attempts WHERE length(session_ref)=68
        AND session_ref GLOB 'hb1_*' AND substr(session_ref,5) NOT GLOB '*[^0-9a-f]*'""")}
    rows = db.execute("""SELECT e.kind,e.at,e.receipt_ref,r.attempt,a.session_ref,e.task,r.at,a.started,a.ended,e.attempt
        FROM events e LEFT JOIN events r ON r.seq=e.seq-1 AND r.task=e.task AND r.kind='running'
        LEFT JOIN attempts a ON a.id=r.attempt AND a.task=e.task
        WHERE e.kind GLOB 'host_budget_*' ORDER BY e.seq""")
    result = []
    for key, at, receipt, attempt, session, task, dispatched, started, ended, event_attempt in rows:
        check_hash(key.removeprefix("host_budget_"))
        integer(at)
        integer(dispatched)
        integer(started)
        if ended is not None:
            integer(ended)
        if (event_attempt is not None or not started <= dispatched <= at
                or (ended is not None and at > ended)):
            raise ValueError("inconsistent budget chronology")
        data = json.loads(receipt) if type(receipt) is str else None
        if type(data) is not dict or set(data) != {"attempt", "units"}:
            raise ValueError("invalid budget receipt")
        units = data["units"]
        integer(units, 1, 10**6)
        if (attempt not in expected or data["attempt"] != attempt
                or _budget_session(attempt, key, units) != session):
            raise ValueError("unbound budget receipt")
        expected.remove(attempt)
        result.append((key, at, units, task, attempt))
    if expected:
        raise ValueError("missing budget receipt")
    return result


def budget_history(db):
    """Local workbench projection. Do not infer limits, costs, or principal identities."""
    try:
        entries = budget_entries(db)
        now = time.time_ns()
        if any(at > now for _, at, *_ in entries):
            raise ValueError("clock mismatch")
    except ValueError:
        return {"status": "unavailable", "recent": [], "total": None}
    return {"status": "recorded" if entries else "empty", "total": len(entries),
            "recent": [{"at_ns": str(at), "units": units, "task": task, "attempt": attempt}
                       for _, at, units, task, attempt in reversed(entries[-10:])]}


class NodeRegistry:
    """Host budget units only. Pass the same budget_core and principal policy on
    every participating host process to share durable charges. That mode uses
    wall-clock time across restarts. Unbound registries retain process-local usage.
    """

    def __init__(self, *, clock=time.monotonic, budget_core=None):
        if budget_core is not None and not isinstance(budget_core, Core):
            raise ValueError("budget requires a task authority")
        self._budget_core = budget_core
        self._lock = RLock()
        self._clock = clock
        self._last_stamp = None
        self._principals = {}
        self._nodes = {}
        self._usage = {}  # principal_id -> list[(timestamp, units)]

    def register_principal(self, principal):
        if not isinstance(principal, Principal):
            raise ValueError("expected Principal")
        with self._lock:
            if principal.principal_id in self._principals:
                raise ValueError("principal already registered")
            self._principals[principal.principal_id] = principal
            self._usage[principal.principal_id] = []

    def register_node(self, node):
        if not isinstance(node, NodeRegistration):
            raise ValueError("expected NodeRegistration")
        with self._lock:
            if node.principal_id not in self._principals:
                raise ValueError("unknown principal")
            if node.node_id in self._nodes:
                raise ValueError("node already registered")
            self._nodes[node.node_id] = node

    def principal_of(self, node_id):
        with self._lock:
            return self._principals[self._nodes[node_id].principal_id]

    def node(self, node_id):
        with self._lock:
            return self._nodes[node_id]

    def nodes_for(self, capability, *, principal_id=None):
        with self._lock:
            return [node for node in self._nodes.values() if capability in node.capabilities
                    and (principal_id is None or node.principal_id == principal_id)]

    def quota_status(self, principal_id):
        with self._lock:
            if self._budget_core is not None:
                with self._budget_core._transaction(False) as db:
                    return self._persistent_status(db, self._principals[principal_id])
            return self._status(principal_id, self._stamp())

    @staticmethod
    def _budget_key(principal):
        return "host_budget_" + digest(principal.principal_id.encode())

    def _persistent_status(self, db, principal, *, forecast=0, now=None):
        if now is None:
            now = time.time_ns()
        cutoff = now - principal.window_seconds * 10**9
        used = 0
        charges = []
        target = self._budget_key(principal)
        for key, at, units, _, _ in budget_entries(db):
            if at > now:
                raise PermissionError("budget clock moved backwards")
            if key == target and at > cutoff:
                used += units
                charges.append((at, units))
        # A newly reduced host limit can require several expirations before
        # even one unit becomes available. This estimate grants no work.
        integer(forecast, 0, 64)
        remaining = max(0, principal.max_budget_units - used)
        target_units = min(principal.max_budget_units, max(1, forecast))
        waits = [0] * min(remaining, target_units)
        pending = used
        for at, units in sorted(charges):
            if len(waits) == target_units:
                break
            pending -= units
            available = min(target_units, principal.max_budget_units - pending)
            if available > len(waits):
                delay = (at - cutoff + 10**9 - 1) // 10**9
                waits.extend([delay] * (available - len(waits)))
        result = dict(principal_id=principal.principal_id, billing_scope=principal.billing_scope,
                      used=used, unit="host_budget_units", actual_cost=None, scope="task_authority",
                      limit=principal.max_budget_units, remaining=remaining,
                      window_seconds=principal.window_seconds, next_unit_seconds=waits[0])
        if forecast:
            result["waits"] = waits
        return result

    def _start_persistent(self, core, task, node, capability, data, units, approved, revision, checkpoint=None,
                          stop_event=None, selected_terms=None):
        # One SQLite commit covers the attempt, resource leases, possible send and charge.
        # No driver I/O runs in this transaction. Unknown results remain charged.
        if core.path != self._budget_core.path:
            raise PermissionError("wrong budget authority")
        principal = self.principal_of(node.node_id)
        self._check_cost(principal, units, approved)
        with ExitStack() as guard, core._transaction() as db:
            if checkpoint is not None:
                from . import handoff, inspection
                if inspection.unresolved_snapshot(core.path, db):
                    raise PermissionError("unresolved work during continuation")
                if checkpoint and handoff.authority_digest(db) != checkpoint:
                    raise PermissionError("checkpoint changed before claim")
            if stop_event is not None and stop_event.is_set():
                return None
            ticket = core._claim(db, task, node.node_id, node.pin, capability=capability,
                                 node_capabilities=node.capabilities, node_limit=node.max_concurrent,
                                 expected_revision=revision)
            if ticket is None:
                return None
            if selected_terms is not None:
                # _claim already verified node, pin, revision and current validity.
                # A changed fingerprint or expiry under that revision must roll back
                # the tentative admission before dispatch or any budget event.
                grant = db.execute("SELECT fingerprint,valid_until FROM grants WHERE task=? AND revision=?",
                                   (task, revision)).fetchone()
                if not grant or tuple(grant) != selected_terms:
                    raise SelectionChanged("selected terms changed before dispatch")
            checked_at = time.time_ns()
            if self._persistent_status(db, principal, now=checked_at)["remaining"] < units:
                raise QuotaExhaustedError("host budget exhausted")
            session = _budget_session(ticket.attempt, self._budget_key(principal), units)
            if not core._dispatch(db, ticket, node.node_id, node.pin, data, session):
                return None
            # Task-level event leaves the ordered attempt receipt chain unchanged.
            event(db, task, self._budget_key(principal), receipt=json.dumps(
                dict(attempt=ticket.attempt, units=units), sort_keys=True, separators=(",", ":")))
            # Recheck the new events in this transaction. A clock step between
            # approval, dispatch and charge must not release a worker ticket.
            pair = db.execute("""SELECT a.started,m.at,r.at,b.at FROM events b
                JOIN events r ON r.seq=b.seq-1 AND r.task=b.task AND r.kind='running'
                JOIN events m ON m.seq=r.seq-1 AND m.task=r.task AND m.attempt=r.attempt AND m.kind='admitted'
                JOIN attempts a ON a.id=r.attempt AND a.task=r.task
                WHERE b.seq=(SELECT max(seq) FROM events) AND b.kind=? AND b.task=? AND a.id=?""",
                (self._budget_key(principal), task, ticket.attempt)).fetchone()
            if not pair or not pair[0] <= pair[1] <= checked_at <= pair[2] <= pair[3] <= time.time_ns():
                raise PermissionError("unstable host budget clock during dispatch")
            # Only the host's fixed difference calculator has a local code
            # measurement here. Keep the independent post-commit check too.
            from . import local
            if node.node_id == local.NODE and capability == local.CAPABILITY and local.pin() != node.pin:
                raise ProgramChanged("calculation program changed before commit")
            # Keep the host stop lock until the database context has committed.
            if isinstance(stop_event, AdmissionStop):
                guard.enter_context(stop_event.commit_lock)
            if stop_event is not None and stop_event.is_set():
                db.rollback()
                return None
            # Pin measurement and acquiring the stop lock can outlast the
            # grant. Nothing has left this transaction, so roll back the
            # entire admission, including the tentative host charge.
            row, _, _ = core._worker(db, ticket)
            core._grant(db, row, node.node_id, node.pin)
            if time.time_ns() < pair[3]:
                raise PermissionError("unstable host budget clock before commit")
            return ticket, session

    def _stamp(self):
        now = self._clock()
        if (type(now) not in (int, float) or not math.isfinite(now)
                or self._last_stamp is not None and now < self._last_stamp):
            raise PermissionError("invalid local budget clock")
        self._last_stamp = now
        return now

    def _status(self, principal_id, now):
        principal = self._principals[principal_id]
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
            if self._budget_core is not None:
                raise PermissionError("persistent charges require task dispatch")
            return self._consume(node_id, cost_units, explicit_cost_approved)

    @staticmethod
    def _check_cost(principal, cost_units, explicit_cost_approved):
        integer(cost_units, 1, 10**6)
        if principal.billing_scope == "api_metered":
            if not (principal.allow_metered and explicit_cost_approved is True):
                raise PermissionError("metered billing requires explicit approval")

    def _consume(self, node_id, cost_units, explicit_cost_approved, start=None):
        principal = self.principal_of(node_id)
        self._check_cost(principal, cost_units, explicit_cost_approved)
        stamp = self._stamp()
        status = self._status(principal.principal_id, stamp)
        if status["used"] + cost_units > status["limit"]:
            raise QuotaExhaustedError(
                f"principal {principal.principal_id} quota exhausted ({status['used']}/{status['limit']})"
            )
        # Serialize the decision through dispatch, never across driver I/O.
        if start is not None:
            # Do not count lock wait or claim work against the new window.
            # A bad clock must still abort the provisional SQL dispatch.
            def stamp_dispatch():
                nonlocal stamp
                stamp = self._stamp()

            ticket = start(stamp_dispatch)
            if ticket is None:
                return None
        self._usage[principal.principal_id].append((stamp, cost_units))
        if start is not None:
            return ticket
        return self._status(principal.principal_id, stamp)


class NodeDriver:
    """Base protocol for replaceable task_core execution drivers."""

    def __init__(self, registry, node_id):
        self.registry = registry
        self.node_id = identifier(node_id)
        self.registration = registry.node(node_id)

    def _invoke(self, ticket, session, input_bytes):
        raise NotImplementedError

    def _controlled(self, core, ticket, session, input_bytes):
        # The host transaction is already committed. Do not give the driver
        # input if the owner revoked permission while the ticket was returned.
        if not core.dispatch_current(ticket, self.node_id, self.registration.pin):
            raise PermissionError("dispatch no longer authorized")
        return self._invoke(ticket, session, input_bytes)

    def execute_task(self, core, task, *, input_bytes, capability=None,
                     cost_units=1, explicit_cost_approved=False, expected_revision=None, checkpoint=None,
                     stop_event=None, selected_terms=None):
        if not isinstance(core, Core) or type(input_bytes) is not bytes:
            raise ValueError("invalid execution arguments")
        if capability is not None and capability not in self.registration.capabilities:
            raise PermissionError("node does not support capability")
        pin = self.registration.pin
        session = uuid4().hex

        def start(stamp_dispatch):
            return core.claim_dispatch(task, self.node_id, pin, data=input_bytes, session=session,
                                       before_commit=stamp_dispatch,
                                       capability=capability, node_capabilities=self.registration.capabilities,
                                       node_limit=self.registration.max_concurrent, expected_revision=expected_revision)

        with self.registry._lock:
            if self.registry._budget_core is not None:
                started = self.registry._start_persistent(core, task, self.registration, capability,
                                                          input_bytes, cost_units, explicit_cost_approved,
                                                          expected_revision, checkpoint, stop_event, selected_terms)
                if started is None:
                    return None
                ticket, session = started
            else:
                if checkpoint is not None or stop_event is not None or selected_terms is not None:
                    raise PermissionError("continuation requires durable budget")
                ticket = self.registry._consume(self.node_id, cost_units, explicit_cost_approved, start)
        if ticket is None:
            return None
        try:
            output = self._controlled(core, ticket, session, input_bytes)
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
        if not math.isfinite(self.timeout) or not 0 < self.timeout <= 3600:
            raise ValueError("invalid timeout")

    @staticmethod
    def _clean_env():
        # Never copy parent secrets/tokens into external agent subprocesses.
        keep = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _controlled(self, core, ticket, session, input_bytes):
        def current():
            return core.dispatch_current(ticket, self.node_id, self.registration.pin)

        with TemporaryDirectory(prefix="acp-") as cwd:
            return asyncio.run(self._run(cwd, session, input_bytes.decode("utf-8"), current))

    async def _run(self, cwd, session, prompt, current):
        if not current():
            raise PermissionError("ACP launch revoked")
        proc = await asyncio.create_subprocess_exec(
            *self.argv, cwd=cwd, env=self._clean_env(), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=65536)
        try:
            return await asyncio.wait_for(self._turn(proc, cwd, session, prompt, current), self.timeout)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await asyncio.wait_for(proc.wait(), 2)

    async def _turn(self, proc, cwd, session, prompt, current):
        from .offline_receipts import decode_frame

        async def send(method, params, rid=None):
            # A cancellation notification is still needed after authority expires.
            # Recheck each outbound request, including creation of a remote session.
            if rid is not None and not current():
                raise PermissionError("ACP dispatch revoked")
            message = {"jsonrpc": "2.0", "method": method, "params": params}
            if rid is not None:
                message["id"] = rid
            proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
            await proc.stdin.drain()

        chunks = []
        peer = None
        received = 0

        cancel_started = False

        async def cancel_prompt():
            nonlocal cancel_started
            if cancel_started:
                return
            cancel_started = True

            async def notify():
                await send("session/cancel", {"sessionId": peer})
                # Allow the peer to read the notification. No response is
                # sufficient to resolve a lost attempt or release a lease.
                await proc.stdout.readline()

            try:
                await asyncio.wait_for(notify(), 0.25)
            except (OSError, asyncio.TimeoutError, ValueError):
                pass

        async def response(rid):
            nonlocal received
            while True:
                if not current():
                    if peer:
                        await cancel_prompt()
                    raise PermissionError("ACP execution no longer authorized")
                try:
                    line = await asyncio.wait_for(proc.stdout.readline(), .1)
                except asyncio.TimeoutError:
                    continue
                if not line:
                    raise RuntimeError("ACP peer disconnected")
                received += len(line)
                if received > 1024 * 1024:
                    raise ValueError("ACP turn too large")
                if not line.endswith(b"\n"):
                    raise ValueError("incomplete ACP frame")
                obj = decode_frame(line)
                if obj.get("jsonrpc") != "2.0" or "error" in obj:
                    raise ValueError("invalid ACP response")
                if "id" in obj:
                    if (type(obj["id"]) is not int or obj["id"] != rid or "method" in obj or "params" in obj
                            or type(obj.get("result")) is not dict):
                        raise ValueError("unexpected ACP response")
                    return obj["result"]
                params = obj.get("params")
                if (rid != 3 or "result" in obj or obj.get("method") != "session/update" or type(params) is not dict
                        or params.get("sessionId") != peer or type(params.get("update")) is not dict):
                    raise ValueError("unexpected ACP notification")
                update = params["update"]
                content = update.get("content")
                if (update.get("sessionUpdate") != "agent_message_chunk" or type(content) is not dict
                        or content.get("type") != "text" or type(content.get("text")) is not str):
                    raise ValueError("unsupported ACP update")
                chunks.append(content["text"])

        await send("initialize", {"protocolVersion": ACP_PROTOCOL_VERSION, "clientCapabilities": {}}, 1)
        version = (await response(1)).get("protocolVersion")
        if type(version) is not int or version != ACP_PROTOCOL_VERSION:
            raise ValueError("unsupported ACP version")
        await send("session/new", {"cwd": cwd, "mcpServers": []}, 2)
        peer = (await response(2)).get("sessionId")
        if not isinstance(peer, str) or not peer.strip() or len(peer) > 256:
            raise ValueError("invalid ACP session")
        try:
            await send("session/prompt", {"sessionId": peer, "prompt": [{"type": "text", "text": prompt}]}, 3)
            result = await response(3)
        except asyncio.CancelledError:
            # wait_for cancels the turn on timeout. Notify only this session
            # before process teardown and propagate the original timeout.
            await cancel_prompt()
            raise
        if result.get("stopReason") != "end_turn":
            raise ValueError("ACP session did not complete with end_turn")
        proc.stdin.close()
        if await proc.stdout.read(1) or await proc.wait() != 0:
            raise RuntimeError("ACP trailing data or abnormal exit")
        return json.dumps({
            "protocol": "acp", "node": self.node_id, "session": session,
            "result": result, "text": "".join(chunks),
        }, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
