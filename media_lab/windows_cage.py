"""Hosted synthetic Windows CI only. Never grants access to a real library."""

import json
import os
import select
import shutil
import socket
import sys
import tempfile
import uuid
from pathlib import Path

from .portable import require

MEDIA = r"""
stage="load"
try:
    sys.path.insert(0,str(Path(__file__).parent))
    from media_lab.decode import video
    stage="decode"
    frames=[span for span,_ in video(sys.stdin.buffer.read(1<<20))]
    print(json.dumps({"frames":frames}),flush=True)
except Exception as exc:
    print(json.dumps({"stage":stage,"error":type(exc).__name__,"winerror":getattr(exc,"winerror",None)}),flush=True)
    sys.exit(1)
"""


def run():
    require(
        sys.platform == "win32"
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and __debug__
    )
    require(os.environ.get("GITHUB_REPOSITORY") == "chenzihuan67/cognitive-os")
    from cognitive_os.worker_transport import run_worker
    from docs.research.experiments.windows_oss_worker_probe import (
        PROBE,
        cleanup_profile,
        stage_runtime,
    )

    from .decode import video
    from .test_media import video_fixture

    repo = Path(__file__).resolve().parents[1]
    exe = repo / "convira_sbx_launch.exe"
    with tempfile.TemporaryDirectory(prefix="public-media-") as td:
        root = Path(td)
        work = root / "allow"
        denied = root / "deny"
        runtime = root / "runtime"
        work.mkdir()
        denied.mkdir()
        stage_runtime(Path(sys.base_prefix), runtime)
        package = work / "media_lab"
        package.mkdir()
        for f in [
            "__init__.py",
            "portable.py",
            "library.py",
            "decode.py",
            "models.json",
        ]:
            shutil.copyfile(repo / "media_lab" / f, package / f)
        shutil.copyfile(
            repo / "cognitive_os" / "worker_limits.py", work / "worker_limits.py"
        )
        (work / "probe.py").write_text(PROBE + "\n" + MEDIA, encoding="utf-8")
        public = work / "public.txt"
        other = denied / "unrelated.txt"
        public.write_bytes(b"public synthetic probe")
        other.write_bytes(b"other public synthetic library")
        clip = root / "probe.mp4"
        video_fixture(clip)
        blob = clip.read_bytes()
        direct = [span for span, _ in video(blob)]
        require(len(direct) >= 6 and other.read_bytes())
        profile = "CognitiveOS.Media." + uuid.uuid4().hex
        grants = root / "grants.txt"
        report = root / "launch.txt"
        grants.write_text(
            f"deny\t{denied}\nread\t{runtime}\nread\t{work}\n", encoding="utf-8"
        )
        env = {k: os.environ[k] for k in ("LOCALAPPDATA", "SystemRoot", "WINDIR")}
        env.update(
            PATH=str(Path(env["SystemRoot"]) / "System32"),
            TEMP=str(work),
            TMP=str(work),
            HOME=str(work),
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
        )
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(2)
            address = listener.getsockname()
            with socket.create_connection(address, timeout=3):
                peer, _ = listener.accept()
                peer.close()
            try:
                result = run_worker(
                    [
                        str(exe),
                        profile,
                        str(grants),
                        "--probe-report",
                        str(report),
                        "--",
                        str(runtime / "python.exe"),
                        "-I",
                        "-B",
                        str(work / "probe.py"),
                        str(public),
                        str(other),
                        str(address[1]),
                    ],
                    input=blob,
                    cwd=work,
                    env=env,
                    timeout=65,
                    stdout_limit=16384,
                )
                require(
                    report.exists() and report.read_text().splitlines()[0] == "caged=1",
                    "missing pre-resume containment",
                )
                require(
                    not select.select([listener], [], [], 0)[0],
                    "child loopback connection",
                )
                require(not grants.exists(), "stale grants")
                rows = [json.loads(s) for s in result.stdout.splitlines()]
                if result.returncode or len(rows) != 2:
                    print(json.dumps({"exit": result.returncode, "diagnostics": rows}))
                    raise ValueError("public media isolation incomplete")
                require(all(rows[0]["checks"].values()) and rows[1]["frames"] == direct)
            finally:
                cleanup_profile(profile)
    print(
        json.dumps(
            dict(
                checks=rows[0]["checks"],
                loopback=rows[0]["network_outcome"],
                matched=len(direct),
                temporary_removed=not root.exists(),
                private_approved=False,
            )
        )
    )


if __name__ == "__main__":
    run()
