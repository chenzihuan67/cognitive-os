"""Bounded synchronous CPU driver. No service startup, paths or commands in input."""
import json
from pathlib import Path
from uuid import uuid4

from compute_lab import local

from . import digest

NODE = "local-difference"
CAPABILITY = "cpu.difference.v1"


def pin():
    return digest(Path(local.__file__).read_bytes())


def encode(values):
    local.validate("difference", {"values": values})
    return json.dumps(values, separators=(",", ":")).encode()


def calculate(data):
    answer = local.compute("difference", {"values": json.loads(data)})
    return str(answer).encode("ascii")


def execute(core, task, values, store, *, expected_revision=None):
    """The trusted domain store persists bytes at an immutable opaque reference."""
    data = encode(values)
    measured = pin()
    session = uuid4().hex
    ticket = core.claim_dispatch(task, NODE, measured, data=data, session=session, capability=CAPABILITY,
                                 expected_revision=expected_revision, remeasure_pin=pin)
    if ticket is None:
        return None
    try:
        output = calculate(data)
        store(ticket.attempt, output)
        return core.completed(ticket, NODE, measured, session, ticket.attempt, output)
    except Exception:
        core.lost(ticket)
        raise
