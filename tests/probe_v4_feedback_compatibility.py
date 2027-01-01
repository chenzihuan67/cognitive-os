"""Test a fixed older reader against two synthetic, anchored copies. No activation."""
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from cognitive_os import instance_archive
from tests.probe_v4_cold_replay import rehearse
from tests.probe_v4_continuity import check
from tests.test_v4_retrieval import Retrieval

BASE = "449e0cc167686928749ee27711afe80eab890c56"
READ = """
import sys
from pathlib import Path
sys.path.insert(0, '.')
from tests.probe_v4_cold_replay import rehearse
try:
    result = rehearse(Path(sys.argv[1]), sys.argv[2])
except ValueError as exc:
    if str(exc) != 'invalid note history':
        raise
    print('unsupported')
else:
    print(result['counts']['growth']['feedback']['active_labels'])
"""


def main():
    fixture = Retrieval()
    try:
        fixture.setUp()
        note = fixture.filled_note()
        for i, text in enumerate(("ranking query", "ranking retrieval", "红外信号", "红外光谱")):
            fixture.accept(f"doc{i}", "IR " + text)
        ref = dict(id=note["id"], expected=note["entry_digest"])
        sample = fixture.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in sample["additional"]]
        saved = fixture.post(operation="start_sample", labels=labels, reason="试算", confirmed=True, **ref)
        with TemporaryDirectory() as old:
            raw = subprocess.check_output(["git", "archive", "--format=tar", BASE])
            with tarfile.open(fileobj=BytesIO(raw)) as packed:
                packed.extractall(old, filter="data")
            for count, expected in ((32, "4"), (33, "unsupported")):
                if count == 33:
                    fixture.post(operation="stop_feedback", id=note["id"], expected=saved["entry_digest"],
                                 reason="停止", confirmed=True)
                package = fixture.root / f"cold-{count}"
                anchor = instance_archive.build(fixture.config.parent, package)
                before = instance_archive.checked(package, anchor)
                result = subprocess.check_output([sys.executable, "-I", "-B", "-X", "utf8", "-c",
                                                  READ, str(package), anchor], cwd=old, timeout=90)
                check(result.strip() == expected.encode(), "unexpected old reader result")
                check(instance_archive.checked(package, anchor) == before, "old reader changed the archive")
                growth = rehearse(package, anchor)["counts"]["growth"]
                check(growth["edits"] == count and growth["reserved_exits"] == count - 32, "history changed")
                check(growth["feedback"]["active_labels"] == (4 if count == 32 else 0), "feedback changed")
    finally:
        fixture.doCleanups()
    print("FEEDBACK_COMPATIBILITY_OK previous=449e0cc edits32=readable edits33=unsupported current=both")


if __name__ == "__main__":
    main()
