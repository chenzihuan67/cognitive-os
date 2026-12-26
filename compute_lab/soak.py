"""Exercise an idle stdio session and a reopened local queue. No live model calls."""

import argparse
import asyncio
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from .clients import spec
from .dispatch import permitted
from .jobs import Lab
from .local import require

# Deliberately straddle the five-minute owner authorization lifetime. The
# later gaps exercise idle sessions and storage over long breaks.
SCHEDULE = (0, 240, 310, 600, 900, 1500, 2100, 2700, 3600, 4200, 4800, 5400)


def sample(index):
    if index == 0:
        return "difference", {"values": [37, 9]}, 28
    if index in (1, 4, 8, 11):
        rows = {1: 11, 4: 110, 8: 550, 11: 1100}[index]
        return (
            "layout_report",
            {"rows": rows},
            {
                "total": rows,
                "truncated": False,
                "counts": {
                    "test_file_layout": rows * 4 // 11,
                    "test_merged_layout": rows * 7 // 11,
                },
            },
        )
    if index in (2, 7):
        size = 4096 if index == 7 else 1
        return (
            "batch",
            {"values": list(range(size))},
            {"count": size, "total": size * (size - 1) // 2, "min": 0, "max": size - 1},
        )
    if index == 3:
        return (
            "triage",
            {"text": "Ran 11 tests in 1.0s\r\nOK (skipped=2)\r\n"},
            {
                "format": "unittest",
                "total": 11,
                "passed": 9,
                "failed": 0,
                "skipped": 2,
                "expected_or_todo": 0,
            },
        )
    if index == 5:
        return "sum", {"values": [10**15, -(10**15), 32]}, 32
    if index == 6:
        return (
            "triage",
            {
                "text": "# tests 7\n# pass 4\n# fail 1\n# skipped 1\n# todo 1\n# cancelled 0\n"
            },
            {
                "format": "tap",
                "total": 7,
                "passed": 4,
                "failed": 1,
                "skipped": 1,
                "expected_or_todo": 1,
            },
        )
    if index == 9:
        return (
            "filter",
            {"query": "error", "text": "alpha\nERROR beta\n"},
            {"count": 1, "hits": [["input", 2, "ERROR beta"]], "truncated": False},
        )
    require(index == 10)
    return "sum", {"values": [-1] * 4096}, -4096


def interrupt_after_save(lab, key):
    """Leave a real sealed result before the final database transition."""
    with patch.object(lab.queue, "finish", side_effect=InterruptedError):
        try:
            lab.work(key)
        except InterruptedError:
            require(lab.status(key)["checkpoint_verified"])
            return
    raise AssertionError("expected interruption")


async def exercise(client, folder, long_run):
    await client.initialize()
    require([tool.name for tool in (await client.list_tools()).tools] == ["cpu"])
    root = folder / "queue"
    lab = Lab(root)
    # Synthetic assertions are only inspected by the pure eligibility check,
    # never passed to a worker. The entire exercise has no inference route.
    probe = {
        "id": "f" * 32,
        "provider": "antigravity",
        "digest": "e" * 64,
        "profile": str(folder),
        "reliable": True,
        "paid_fallback_disabled": True,
        "personal_subscription_only": True,
        "remaining": 9,
        "expires": int(time.time()) + 300,
    }
    start = time.monotonic()
    ids = []
    for index, target in enumerate(SCHEDULE):
        if long_run:
            await asyncio.sleep(max(0, start + target - time.monotonic()))
        eligible = permitted(probe, probe["id"], probe["provider"], probe["digest"])
        require(eligible == (target < 300 if long_run else True))
        op, data, want = sample(index)
        ts = time.monotonic()
        answer = await asyncio.wait_for(
            client.call_tool("cpu", {"op": op, "data": data}), timeout=20
        )
        require(not answer.isError and answer.structuredContent == {"result": want})
        mcp_ms = round((time.monotonic() - ts) * 1000, 2)
        lab = Lab(root)
        if index == 7:
            batch = lab.drain(1)
            require(len(batch["jobs"]) == 1 and batch["jobs"][0]["recovered"] is True)
        for k, value in ids:
            job = lab.status(k)
            require(
                job["checkpoint_verified"]
                and job["state"] == "succeeded"
                and job["result"]["value"] == value
            )
        key = f"{index + 1:032x}"
        req = {"op": op, "data": data}
        meta = lab.submit(key, req)
        require(meta["route"] == "cpu" and Lab(root).submit(key, req) == meta)
        if index == 6:
            interrupt_after_save(lab, key)
        else:
            result = lab.work(key)
            require(
                result["state"] == "succeeded" and result["result"]["value"] == want
            )
        ids.append((key, want))
        if index == 4:
            cancel = "d" * 32
            lab.submit(cancel, req)
            require(lab.cancel(cancel)["state"] == "cancelled")
        if index == 9:
            require(Lab(root).status("d" * 32)["state"] == "cancelled")
        print(
            json.dumps(
                {
                    "step": index + 1,
                    "elapsed_s": round(time.monotonic() - start, 2),
                    "mcp_ms": mcp_ms,
                    "op": op,
                    "authorization_current": eligible,
                    "checkpoints": len(ids),
                }
            ),
            flush=True,
        )
    require(Lab(root).drain() == {"stop": "empty", "jobs": []})
    require(len(lab.queue.jobs()) == len(ids) + 1)
    return round(time.monotonic() - start, 2)


async def run(long_run=False):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    with (
        tempfile.TemporaryDirectory() as tmp,
        patch("compute_lab.jobs.external", side_effect=AssertionError) as external,
        patch("compute_lab.jobs.infer", side_effect=AssertionError) as infer,
    ):
        root = Path(tmp)
        async with (
            stdio_client(StdioServerParameters(**spec(), cwd=root)) as io,
            ClientSession(*io) as session,
        ):
            elapsed = await exercise(session, root, long_run)
        external.assert_not_called()
        infer.assert_not_called()
    require(not root.exists())
    return {
        "seconds": elapsed,
        "steps": len(SCHEDULE),
        "mode": "90min" if long_run else "fast",
        "model_calls": 0,
        "state_removed": True,
        "recovered": 1,
        "cancelled": 1,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--90min", action="store_true", dest="long_run")
    print(json.dumps(asyncio.run(run(parser.parse_args().long_run))))
