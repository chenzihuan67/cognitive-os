"""Offline lookup benchmark. Private fresh queue, synthetic history, no model or profile."""

import json
import statistics
import tempfile
import time
import tracemalloc
from contextlib import closing
from pathlib import Path

from .jobs import Lab
from .local import require


def measure(records, samples=15):
    key = "f" * 32
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "state"
        lab = Lab(root)
        # Only history is synthetic. The measured job follows the actual submit,
        # claim, execute, seal, reopen and status code path.
        with closing(lab.queue.connect()) as db, db:
            db.executemany(
                "INSERT INTO jobs (id,project,argv,state,created_at,finished_at,exit_code) "
                "VALUES (?, 'compute', '[]', 'succeeded', '2020-01-01', '2020-01-01', 0)",
                ((f"{i:032x}",) for i in range(records)),
            )
        lab.submit(key, {"op": "difference", "data": {"values": [37, 9]}})
        expected = lab.work(key)
        require(expected["checkpoint_verified"] and expected["result"]["value"] == 28)
        lab = Lab(root)
        require(lab.status(key) == expected)
        times = []
        for _ in range(samples):
            start = time.perf_counter_ns()
            actual = lab.status(key)
            times.append((time.perf_counter_ns() - start) / 1_000_000)
            require(actual == expected)
        tracemalloc.start()
        try:
            require(lab.status(key) == expected)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    require(not root.exists())
    return {
        "history": records,
        "samples": samples,
        "median_ms": round(statistics.median(times), 4),
        "peak_python_bytes": peak,
        "all_equal": True,
        "removed": True,
    }


if __name__ == "__main__":
    print(json.dumps([measure(n) for n in (0, 64, 1024, 8192, 32768)], indent=2))
