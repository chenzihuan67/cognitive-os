"""Compare Python allocation peaks for identical isolated browser summaries and search results."""
from unittest.mock import patch

from cognitive_os.task_core import document_domain as docs
from tests.probe_v4_listing import measure
from tests.test_v4_sources import Sources


def main():
    env = Sources()
    try:
        env.setUp()
        for i in range(12):
            lines = [f"hit {i}-{j} " + "z"*1024 for j in range(128)]
            env.accepted("txt", "\n".join(lines), f"{i:x}", len(lines), "long_term")
        records = docs._records
        for name, read in (("summary", lambda: env.post("list", summary=True)),
                           ("search", lambda: docs.search_page(env.path, "hit"))):
            read()
            with patch.object(docs, "_records", lambda path: iter(list(records(path)))):
                full, before = measure(read)
            streaming, after = measure(read)
            if full != streaming:
                raise ValueError("unequal document projections")
            print(f"{name} documents=12 units=1536 materialized_peak_bytes={before} streaming_peak_bytes={after}")
    finally:
        env.doCleanups()


if __name__ == "__main__":
    main()
