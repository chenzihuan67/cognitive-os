"""Compare snapshot construction only, excluding reads, validation and UI."""
import json

from cognitive_os.task_core import digest, inspection
from tests.probe_v4_listing import measure


def rows(kind, count):
    for i in range(count):
        task = f"{i:032x}"
        receipt = f"{i:064x}"
        if kind == "writing":
            yield dict(task=task, id=receipt, number=i+1, latest=False)
        elif kind == "sources":
            yield task, receipt, receipt
        else:
            yield task, receipt, 1700000000000000000+i


def main():
    for kind in ("writing", "sources", "study"):
        flat = kind == "study"
        prefix = ["资料 🧭"] if kind == "writing" else [None, 10] if flat else ["资料", 20]
        for n in (0, 1, 63, 64, 65, 10000):
            tail = [n] if kind == "sources" else []

            def previous():
                items = list(rows(kind, n))
                packet = prefix + (items if flat else [items]) + tail
                return digest(json.dumps(packet, sort_keys=kind == "writing").encode())

            def stream():
                stamp = inspection.PageStamp(*prefix, flat=flat)
                for row in rows(kind, n):
                    stamp.add(row)
                return stamp.finish(*tail)

            old, before = measure(previous)
            new, after = measure(stream)
            if old != new:
                raise ValueError("page digest differs")
            if n == 10000:
                print(kind, n, "old_peak_bytes", before, "stream_peak_bytes", after)


if __name__ == "__main__":
    main()
