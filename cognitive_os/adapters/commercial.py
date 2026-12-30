"""Opt-in TextProvider. The trusted host owns transport, credentials and cost policy.

No network client, credential discovery, retry, fallback or browser entry here.
Only a host-supplied one-use permit for a confirmed zero marginal cost can send.
"""
from dataclasses import dataclass
import re
from threading import Lock
from time import monotonic
from typing import Callable


def valid(value):
    if not value:
        raise ValueError("invalid or incomplete provider exchange")


@dataclass(frozen=True)
class Route:
    provider: str
    protocol: str
    model: str
    limit: int = 512

    def __post_init__(self):
        valid(all(type(s) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", s)
                  for s in (self.provider, self.protocol, self.model)))
        valid(type(self.limit) is int and 1 <= self.limit <= 4096)


class Chat:
    def encode(self, route, prompt):
        return dict(model=route.model, max_tokens=route.limit,
                    messages=[dict(role="user", content=prompt)])

    def decode(self, route, reply):
        valid(reply["model"] == route.model and type(reply["choices"]) is list
              and len(reply["choices"]) == 1)
        choice = reply["choices"][0]
        message = choice["message"]
        valid(choice["finish_reason"] == "stop" and message["role"] == "assistant"
              and message.get("tool_calls") in (None, [])
              and message.get("function_call") is None and message.get("refusal") is None)
        return message["content"]


class Messages(Chat):
    def decode(self, route, reply):
        valid(reply["model"] == route.model and reply["type"] == "message"
              and reply["stop_reason"] == "end_turn" and reply["role"] == "assistant")
        blocks = reply["content"]
        valid(type(blocks) is list and all(b["type"] == "text" for b in blocks))
        return "".join(b["text"] for b in blocks)


class Responses:
    """Plain text only. Never interpret tool items or partial generations."""
    def encode(self, route, prompt):
        return dict(model=route.model, input=prompt, max_output_tokens=route.limit, store=False)

    def decode(self, route, reply):
        valid(reply["model"] == route.model and reply["status"] == "completed"
              and reply.get("incomplete_details") is None and reply.get("error") is None)
        items = reply["output"]
        valid(type(items) is list and len(items) == 1)
        item = items[0]
        valid(item["type"] == "message" and item["role"] == "assistant"
              and item["status"] == "completed")
        parts = item["content"]
        valid(type(parts) is list and all(p["type"] == "output_text" for p in parts))
        return "".join(p["text"] for p in parts)


_BUILTINS = {"chat": Chat, "messages": Messages, "responses": Responses}


@dataclass(frozen=True)
class Codec:
    """Explicit host-supplied conversion functions, never loaded from task data."""
    protocol: str
    capability: str
    encode: Callable
    decode: Callable

    def __post_init__(self):
        valid(type(self.protocol) is str and self.protocol not in _BUILTINS
              and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", self.protocol)
              and type(self.capability) is str and self.capability == "completion"
              and callable(self.encode) and callable(self.decode))


def _check_binding(route, codec):
    """A provider name cannot authorize replacing a built-in wire format."""
    valid(type(route) is Route)
    if route.protocol in _BUILTINS:
        valid(codec is None)
    else:
        valid(type(codec) is Codec and codec.protocol == route.protocol
              and codec.capability == "completion")


class _Expired(PermissionError):
    """The allowance expired before the transport was entered."""


class Text:
    """One model per route. No routing decisions from untrusted task content."""
    def __init__(self, route, *, exchange=None, permit=None, codec=None, clock=monotonic):
        _check_binding(route, codec)
        self._route = route
        self._codec = _BUILTINS[route.protocol]() if codec is None else codec
        self._exchange, self._permit, self._clock = exchange, permit, clock
        self._lock = Lock()

    def describe(self, model):
        valid(model == self._route.model)
        return dict(provider=self._route.provider, name=model, version=None,
                    source=None, license=None, capabilities=["completion"])

    def generate_text(self, model, prompt):
        route = self._route
        self.describe(model)
        valid(type(prompt) is str and prompt.strip() and len(prompt.encode()) <= 32768)
        with self._lock:
            if self._exchange is None or self._permit is None:
                raise PermissionError("external route disabled")
            permit, self._permit = self._permit, None
        try:
            request = self._codec.encode(route, prompt)
            # Permit is an internal callback, never a price/flag from a task or subscription.
            deadline, maximum_cost = permit(route, prompt)
        except Exception:
            raise PermissionError("no confirmed allowance") from None
        if not (type(maximum_cost) is int and maximum_cost == 0
                and type(deadline) in (float, int)):
            raise PermissionError("no confirmed allowance")
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise _Expired("approval expired")
        if not 0 < remaining <= 600:
            raise PermissionError("no confirmed allowance")
        try:
            reply = self._exchange(route, request, deadline)
        except Exception:
            raise RuntimeError("outcome unknown; no automatic retry") from None
        try:
            valid(type(reply) is dict and reply.get("error") is None)
            answer = self._codec.decode(route, reply)
            valid(type(answer) is str and answer.strip() and len(answer.encode()) <= 65536)
            valid(self._clock() < deadline)
        except Exception:
            raise ValueError("response withheld") from None
        return dict(provider=route.provider, model=model, response=answer, done_reason="stop")


class Approval:
    """Owner-created, process-local allowance shared across client attempts.

    The host verifies API-specific terms out of band. A subscription, CLI quota,
    or an estimate cannot establish the required zero maximum extra charge.
    """
    def __init__(self, route, prompt, *, exchange, deadline, cost_source=None,
                 max_extra=None, clock=monotonic, codec=None):
        valid(type(route) is Route and type(prompt) is str and prompt.strip()
              and len(prompt.encode()) <= 32768 and callable(exchange))
        if not (type(cost_source) is str and cost_source == "api"
                and type(max_extra) is int and max_extra == 0
                and type(deadline) in (float, int) and 0 < deadline - clock() <= 600):
            raise PermissionError("no confirmed API allowance")
        _check_binding(route, codec)
        self._codec = codec
        self._route, self._prompt = route, prompt
        self._clock, self._deadline = clock, deadline
        self._exchange = exchange
        self._lock = Lock()
        self._state = "ready"
        self._dispatched = False

    @property
    def state(self):
        return self.receipt()["state"]

    def receipt(self):
        """No prompt, transport data, account, model output or monetary estimate."""
        with self._lock:
            if self._state == "ready" and not self._clock() < self._deadline:
                self._state = "expired"
            return dict(state=self._state, dispatched=self._dispatched, capability="completion")

    def revoke(self):
        with self._lock:
            if self._state in ("ready", "in_progress"):
                self._state = "revoked"

    def _send(self, route, body, deadline):
        with self._lock:
            if self._state != "in_progress" or self._dispatched:
                raise PermissionError()
            if not self._clock() < deadline:
                self._state = "expired"
                raise PermissionError()
            self._dispatched = True
        return self._exchange(route, body, deadline)

    def complete(self, route, prompt):
        # Claim once, before constructing a fresh protocol client. A rejected
        # concurrent caller must never finalize the first caller's receipt.
        with self._lock:
            if (self._state != "ready" or type(route) is not Route or route != self._route
                    or type(prompt) is not str or prompt != self._prompt):
                raise PermissionError("no matching approval")
            if not self._clock() < self._deadline:
                self._state = "expired"
                raise PermissionError("approval expired")
            self._state = "in_progress"
        outcome = "unknown"
        try:
            client = Text(route, exchange=self._send, permit=lambda *_: (self._deadline, 0),
                          clock=self._clock, codec=self._codec)
            answer = client.generate_text(route.model, prompt)
            with self._lock:
                if self._state != "in_progress" or not self._clock() < self._deadline:
                    raise ValueError("response withheld")
                self._state = "delivered"
            return answer
        except _Expired:
            outcome = "expired"
            raise
        except RuntimeError:
            # Text cannot tell an internal last-moment refusal from a failure
            # in a transport. Only this approval knows whether it dispatched.
            with self._lock:
                if not self._dispatched:
                    outcome = "withheld"
                    if self._state in ("expired", "revoked"):
                        raise PermissionError("approval " + self._state) from None
                    raise PermissionError("request not sent") from None
            raise
        except (ValueError, PermissionError, KeyError):
            outcome = "withheld"
            raise
        finally:
            with self._lock:
                if self._state == "in_progress":
                    self._state = "withheld" if outcome == "unknown" and not self._dispatched else outcome
