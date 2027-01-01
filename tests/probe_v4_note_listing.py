"""Measure the cost of keeping full note histories resident during literal search."""
from unittest.mock import patch

from cognitive_os.task_core import cognition
from tests.probe_v4_listing import measure
from tests.test_v4_notes import OwnerNotes


def main():
    fixture = OwnerNotes()
    try:
        fixture.setUp()
        source = fixture.prepare()
        for i in range(48):
            note = fixture.post(dict(source, content=f"old {i} " + "x"*4096))
            for j in range(6):
                note = fixture.post(dict(operation="revise", id=note["id"], expected=note["entry_digest"],
                                         content=f"match {i}-{j} " + "x"*4096, reason="synthetic", confirmed=True))

        def search():
            return fixture.post(dict(operation="find_notes", query="match"))

        search()
        stream = cognition.iter_entries
        with patch.object(cognition, "iter_entries", lambda *a, **kw: iter(list(stream(*a, **kw)))):
            full, before = measure(search)
        projected, after = measure(search)
        if full != projected or projected["total"] != 48 or len(projected["items"]) != 20:
            raise ValueError("inconsistent note projections")
        print(f"notes=48 revisions=288 materialized_peak_bytes={before} streaming_peak_bytes={after}")
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
