"""Shared synthetic framework comparison; no optional SDK or model dependencies."""
import asyncio
import json
from pathlib import Path
import tempfile
from time import perf_counter

from .owner import create, require, session, uid
from .qualification import client, run
from .transport import serve


async def multistep(mode, run_flow):
    """Same multi-step test across frameworks; owner actions outside the framework."""
    with tempfile.TemporaryDirectory() as tmp:
        root = create(Path(tmp) / "butler-lab-framework")
        request_id = uid()
        with session(root) as owner, serve(owner) as (port, token):
            async with client(mode, port, token) as invoke:
                def plan(observed):
                    n = len(observed)
                    if n == 0:
                        return "system_status", {}
                    project = observed[0]["data"]["project_id"]
                    proposal = dict(request_id=request_id, project_id=project, kind="report",
                                    typed_payload={"sample": "missing"})
                    if n in (1, 2):
                        return "task_propose", proposal
                    if n == 3:
                        return "task_propose", dict(proposal, request_id=uid(),
                            project_id=("1" if project == "0" * 32 else "0") * 32)
                    if n == 4:
                        return "task_list", {"offset": 0}
                    require(n == 5 and observed[1] == observed[2] and
                            observed[3]["outcome"] == "denied" and observed[4]["data"] == [],
                            "model-visible broker receipts diverged")
                    return None

                receipts = await run_flow(invoke, plan)
                require(owner.calls == 5 and len(receipts) == 5 and
                        not owner.read("task_list", {"offset": 0}),
                        "framework performed an unapproved action")
                row, = owner.pending()
                require(row["id"] == request_id and json.loads(row["args"]) == receipts[1][1],
                        "unexpected owner proposal")
                key = owner.decide(row["id"], row["binding"], True)["task_id"]
                revision = owner.read("task_get", {"task_id": key})["revision"]
                checksum = owner.dispatch(key, revision)
                require(owner.verify(key) == checksum, "independent report verification failed")
                owner.accept(key, checksum)
                owner.stop()
            require(owner.read("task_get", {"task_id": key})["state"] == "accepted", "owner acceptance")
        with session(root) as owner:
            require(owner.stopped and not owner.pending() and
                    owner.read("task_get", {"task_id": key})["state"] == "accepted",
                    "restart mismatch")
    return dict(passed=True, framework_requests=6, broker_calls=5, replay_same=True,
                scope_denied=True, owner_review_separate=True, restart_checked=True)


async def differential(mode, client_factory, flow):
    require(mode in ("loopback", "mcp", "both"), "invalid transport")
    comparisons = []
    for transport in ("loopback", "mcp") if mode == "both" else (mode,):
        start = perf_counter()
        original = await run(transport)
        direct_ms = round((perf_counter() - start) * 1000)
        start = perf_counter()
        candidate = await run(transport, client_factory=client_factory)
        candidate_ms = round((perf_counter() - start) * 1000)
        require(original == candidate, "differential contract mismatch")
        scenario = await asyncio.wait_for(multistep(transport, flow), timeout=45)
        comparisons.append(dict(transport=transport, matched=True,
            direct_ms=direct_ms, candidate_ms=candidate_ms,
            cases=len(original["cases"]), broker_calls=sum(c["calls"] for c in original["cases"]),
            tool_count=original["tool_count"], multistep=scenario))
    return comparisons
