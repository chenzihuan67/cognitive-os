"""Offline synthetic owner checks for DENSE-PLAN.md. No external project inputs."""

from contextlib import contextmanager
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic_ns, time
from unittest.mock import patch

from media_lab import decode, library
from media_lab.portable import receipt, require
from . import event_frames, project
from .test_changes import film
from .xclip import confine


class _Original(project._View):
    """ddef777 read path, including validation of the empty merge."""

    @contextmanager
    def _snapshot(self):
        with self._store.transaction() as (db, doc):
            require(self.expected == receipt(doc), "wrong project or stale revision")
            gate = project._gate(db)
            project._check(db, doc, gate)
            yield db, doc, gate


@contextmanager
def _fixture(n, dense=True):
    with TemporaryDirectory() as tmp:
        path = Path(tmp).resolve() / "example.mp4"
        root = path.parent / "project"
        film(path, range(n), [10, 240] * (n // 2) if dense else [10] * (n - 1) + [240])
        key = project.Project(root, project.create(root)).add([path], "public")
        version = project.head(root)
        views = dict(
            old=_Original(project._Store(root), version),
            new=project._View(project._Store(root), version),
        )
        yield views, key


def _read(view, key):
    with view.transaction() as (_, doc):
        return len(doc["items"][key]["units"])


def paired(n, dense):
    with _fixture(n, dense) as (views, key):
        units = _read(views["old"], key)
        require(_read(views["new"], key) == units)
        pairs = []
        for i in range(10):
            row = {}
            for name in ("old", "new") if i % 2 == 0 else ("new", "old"):
                start = monotonic_ns()
                for _ in range(6):
                    require(_read(views[name], key) == units)
                row[name] = round((monotonic_ns() - start) / 6000)
            pairs.append([row["old"], row["new"]])

        def summary(rows):
            old, new = map(median, zip(*rows))
            return dict(old=old, new=new, faster=sum(a > b for a, b in rows))

        return dict(
            frames=n,
            dense=dense,
            units=units,
            block_us=pairs,
            old_first=summary(pairs[::2]),
            new_first=summary(pairs[1::2]),
            overall=summary(pairs),
        )


def events():
    with _fixture(320) as (views, key):
        reference = None
        times = []
        for name in ("old", "new", "new", "old"):
            with patch.object(
                library, "_read_version", wraps=library._read_version
            ) as read:
                end = int(time()) + 30
                start = monotonic_ns()
                result = event_frames.check(
                    views[name],
                    "public",
                    key,
                    [(0, 1, 1)],
                    expires=end,
                    allow_full_decode=True,
                )
                elapsed = round((monotonic_ns() - start) / 1e6)
            result.pop("binding")  # Includes the independent deadline.
            if reference is None:
                reference = result
            require(
                result == reference
                and result["decoded"] == 320
                and read.call_count == 323
            )
            times.append(dict(arm=name, ms=elapsed, reads=read.call_count))
        return times


def cutoff():
    with _fixture(1280) as (views, key):
        count = 0
        original = decode.video

        def frames(*args, **kwargs):
            nonlocal count
            for frame in original(*args, **kwargs):
                count += 1
                yield frame

        with patch.object(decode, "video", frames):
            end = int(time()) + 4
            start = time()
            try:
                event_frames.check(
                    views["new"],
                    "public",
                    key,
                    [(0, 1, 1)],
                    expires=end,
                    allow_full_decode=True,
                )
            except ValueError as error:
                if "expired" not in str(error):
                    raise
            else:
                raise AssertionError("short grant did not interrupt this run")
        require(0 < count < 1280)
        return dict(
            frames=1280,
            read=count,
            available_ms=round((end - start) * 1000),
            elapsed_ms=round((time() - start) * 1000),
            expired=True,
        )


if __name__ == "__main__":
    confine()
    for n, dense in ((640, True), (1280, True), (1280, False)):
        print(json.dumps(paired(n, dense)), flush=True)
    print(json.dumps(events()), flush=True)
    print(json.dumps(cutoff()))
