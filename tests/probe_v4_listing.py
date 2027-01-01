"""Measure Python allocations on two equivalent isolated listing paths, with no RSS claim."""
import gc
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tracemalloc

from cognitive_os.task_core import Core, Request, digest, inspection
from init_instance import initialize


def measure(fn):
    gc.collect()
    tracemalloc.start()
    try:
        rows = fn()
        return rows, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def main():
    with TemporaryDirectory() as folder:
        core = Core(initialize(Path(folder)/"lab"), "owner")
        core.workflow("owner", "fixture", "project", "queue")
        until = int(time.time()) + 1200
        for i in range(512):
            key = f"item{i}"
            core.submit("owner", key, Request("fixture", "cpu.digest.v1", key, digest(key.encode()), until))

        def full():
            return inspection.jobs(core.path, details=True)

        def first():
            return inspection.jobs_page(core.path, installs_only=False, limit=10)

        full()
        first()
        rows, before = measure(full)
        (page, count, last), after = measure(first)
        if page != rows[:10] or count != len(rows) or last != rows[-1]["id"]:
            raise ValueError("unequal projections")
        print(f"tasks={count} page={len(page)} full_peak_bytes={before} page_peak_bytes={after}")


if __name__ == "__main__":
    main()
