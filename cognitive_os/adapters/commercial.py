"""Opt-in TextProvider. The trusted host owns transport, credentials and cost policy.

No network client, credential discovery, retry, fallback or browser entry here.
Only a host-supplied one-use permit for a confirmed zero marginal cost can send.
"""
from dataclasses import dataclass
import re
from threading import Lock
from time import monotonic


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
        valid(reply["model"] == route.model and len(reply["choices"]) == 1)
        choice = reply["choices"][0]
        message = choice["message"]
        valid(choice["finish_reason"] == "stop" and message["role"] == "assistant"
              and not any(message.get(k) for k in ("tool_calls", "function_call", "refusal")))
        return message["content"]


class Messages(Chat):
    def decode(self, route, reply):
        valid(reply["model"] == route.model and reply["type"] == "message"
              and reply["stop_reason"] == "end_turn" and reply["role"] == "assistant")
        blocks = reply["content"]
        valid(type(blocks) is list and all(b["type"] == "text" for b in blocks))
        return "".join(b["text"] for b in blocks)


class Text:
    """One model per route. No routing decisions from untrusted task content."""
    def __init__(self, route, *, exchange=None, permit=None, codec=None, clock=monotonic):
        self._route = route
        self._codec = codec if codec is not None else {"chat": Chat(), "messages": Messages()}[route.protocol]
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
                and type(deadline) in (float, int) and 0 < deadline - self._clock() <= 600):
            raise PermissionError("no confirmed allowance")
        try:
            reply = self._exchange(route, request, deadline)
        except Exception:
            raise RuntimeError("outcome unknown; no automatic retry") from None
        try:
            valid(type(reply) is dict and not reply.get("error"))
            answer = self._codec.decode(route, reply)
            valid(type(answer) is str and answer.strip() and len(answer.encode()) <= 65536)
            valid(self._clock() < deadline)
        except Exception:
            raise ValueError("response withheld") from None
        return dict(provider=route.provider, model=model, response=answer, done_reason="stop")
