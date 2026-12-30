"""Two disposable, synthetic-only Windows AppContainers on hosted CI."""

import json
import os
import select
import shutil
import socket
import sys
import tempfile
import uuid
from pathlib import Path

from .contained_vision import compare, qualify
from .portable import require
from .real_vision import NAME, verify

# The existing token, process-limit, read, write and network probe runs first.
# Only a pinned synthetic fixture in the selected directory may be decoded.
MEDIA = r"""
stage="load"
try:
    sys.path.insert(0,str(Path(__file__).parent))
    from media_lab.contained_vision import qualify,MAX_CLIP,exercise
    from media_lab.real_vision import NAME,SIZE
    stage="input"
    def limited(path,n):
        with path.open("rb") as f:
            return f.read(n+1)
    selected=Path(allowed).with_name("scene.mp4")
    data=limited(selected, MAX_CLIP)
    weights=limited(Path(__file__).with_name(NAME), SIZE)
    stage="inference"
    reply=qualify(data,weights)
    stage="catalog"
    caption=selected.with_name("words.srt")
    reply["review"]=exercise(data,limited(caption,65536))
    stage="teaching"
    from project_lab.ephemeral import exercise as teach, Mobile
    convention=selected.with_name("convention")
    reply["lesson"]=teach(limited(convention,16),Mobile(weights))
    stage="transition"
    from project_lab.ephemeral import SequenceMobile
    from project_lab.transition_trial import exercise as changes
    reply["transition"]=changes(limited(convention,16),SequenceMobile(weights))
    stage="references"
    from project_lab.scratch import exercise as notes
    reply["notes"]=notes(limited(convention,16))
    stage="postcheck"
    try:
        with Path(forbidden).with_name("convention").open("rb"):
            pass
    except PermissionError:
        reply["lesson_denied"]=True
    try:
        with convention.open("r+b"):
            pass
    except PermissionError:
        reply["lesson_read_only"]=True
    try:
        with Path(forbidden).with_name("words.srt").open("rb"):
            pass
    except PermissionError:
        reply["other_subtitles_denied"]=True
    try:
        with caption.open("r+b"):
            pass
    except PermissionError:
        reply["subtitles_read_only"]=True
    try:
        with Path(forbidden).open("rb"):
            pass
    except PermissionError:
        reply["post_inference_denied"]=True
    try:
        with selected.open("r+b"):
            pass
    except PermissionError:
        reply["source_read_only"]=True
    print(json.dumps(reply),flush=True)
except Exception:
    print(json.dumps({"stage":stage}),flush=True)
    sys.exit(1)
"""


def _run_one(root, exe, runtime, work, chosen, other, expected, env):
    from cognitive_os.worker_transport import run_worker
    from docs.research.experiments.windows_oss_worker_probe import cleanup_profile

    profile = "CognitiveOS.Media." + uuid.uuid4().hex
    grants = root / (profile + ".txt")
    report = root / (profile + ".report")
    grants.write_text(
        f"deny\t{other}\nread\t{runtime}\nread\t{work}\nread\t{chosen}\n",
        encoding="utf-8",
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
                    str(chosen / "public.txt"),
                    str(other / "scene.mp4"),
                    str(address[1]),
                ],
                input=b"",
                cwd=work,
                env=env,
                timeout=60,
                stdout_limit=16384,
            )
            require(
                report.exists() and report.read_text().splitlines()[0] == "caged=1",
                "missing pre-resume containment",
            )
            require(
                not select.select([listener], [], [], 0)[0], "child loopback connection"
            )
            require(not grants.exists(), "stale grants")
            if result.returncode:
                # Never relay a child's arbitrary stdout or traceback into public logs.
                for stage in (
                    "load",
                    "input",
                    "inference",
                    "catalog",
                    "teaching",
                    "transition",
                    "references",
                    "postcheck",
                ):
                    if result.stdout.rstrip().endswith(
                        json.dumps({"stage": stage}).encode()
                    ):
                        raise ValueError("synthetic qualification failed at " + stage)
                raise ValueError("native isolation or process checks incomplete")
            return compare(result.stdout, expected)
        finally:
            cleanup_profile(profile)


def run():
    require(
        sys.platform == "win32"
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and __debug__
    )
    require(os.environ.get("GITHUB_REPOSITORY") == "chenzihuan67/cognitive-os")
    from docs.research.experiments.windows_oss_worker_probe import PROBE, stage_runtime
    from .pilot_fixtures import movie, scene, srt
    from .decode import video
    from .portable import digest, encoded

    repo = Path(__file__).resolve().parents[1]
    exe = repo / "convira_sbx_launch.exe"
    weights = verify(Path(os.environ["RUNNER_TEMP"]) / "verified-vision" / NAME)
    with tempfile.TemporaryDirectory(prefix="public-media-") as td:
        root = Path(td)
        runtime = root / "runtime"
        work = root / "app"
        work.mkdir()
        stage_runtime(Path(sys.base_prefix), runtime)
        package = work / "media_lab"
        package.mkdir()
        for f in (
            "__init__.py",
            "portable.py",
            "library.py",
            "decode.py",
            "models.json",
            "device.py",
            "real_vision.py",
            "contained_vision.py",
            "transient.py",
            "marker.py",
            "transfer.py",
            "locate.py",
            "evidence.py",
            "vision.py",
            "lessons.py",
            "sequence.py",
            "glyphs.py",
            "motion.py",
            "queries.py",
        ):
            shutil.copyfile(repo / "media_lab" / f, package / f)
        study = work / "project_lab"
        study.mkdir()
        for f in (
            "__init__.py",
            "visual.py",
            "ephemeral.py",
            "citations.py",
            "review.py",
            "scratch.py",
            "transitions.py",
            "transition_trial.py",
        ):
            shutil.copyfile(repo / "project_lab" / f, study / f)
        shutil.copyfile(
            repo / "cognitive_os" / "worker_limits.py", work / "worker_limits.py"
        )
        (work / "probe.py").write_text(PROBE + "\n" + MEDIA, encoding="utf-8")
        (work / NAME).write_bytes(weights)
        a, b = root / "first", root / "second"
        for folder in (a, b):
            folder.mkdir()
            (folder / "convention").write_bytes(folder.name.encode("ascii"))
            (folder / "public.txt").write_bytes(b"public synthetic probe")
        for folder, tag, text in ((a, "T01", "黄灯片段"), (b, "T02", "绿灯片段")):
            movie(
                folder / "scene.mp4",
                [scene(tag, t, 0, 6000, None) for t in range(0, 6000, 125)],
            )
            srt(folder / "words.srt", 1000, 2000, text)
        subtitles = [(f / "words.srt").read_bytes() for f in (a, b)]
        # The host reference is for these two generated public fixtures only.
        # There is no caller-supplied path and no fallback after a sandbox failure.
        fixtures = [(f / "scene.mp4").read_bytes() for f in (a, b)]
        from project_lab.scratch import expected as notes_result
        from project_lab.ephemeral import expected as lesson_result

        from project_lab.transition_trial import expected as transition_result

        reference = [qualify(data, weights) for data in fixtures]
        for idx, (data, proof) in enumerate(zip(fixtures, reference, strict=True)):
            proof.update(
                lesson=lesson_result(idx == 0),
                notes=notes_result(idx == 0),
                transition=transition_result(idx == 0),
                lesson_denied=True,
                lesson_read_only=True,
            )
            proof["review"] = dict(
                first_yellow=idx == 0,
                continuous=48,
                checked=True,
                corrected=True,
                withdrawn=True,
            )
            require(proof["clock"] == digest(encoded([s for s, _ in video(data)])))
        require(reference[0]["output"] != reference[1]["output"])
        env = {k: os.environ[k] for k in ("LOCALAPPDATA", "SystemRoot", "WINDIR")}
        env.update(
            PATH=str(Path(env["SystemRoot"]) / "System32"),
            TEMP=str(work),
            TMP=str(work),
            HOME=str(work),
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
        )
        proofs = []
        for chosen, other, expected in ((a, b, reference[0]), (b, a, reference[1])):
            proofs.append(
                _run_one(root, exe, runtime, work, chosen, other, expected, env)
            )
        require(
            all(
                (folder / "scene.mp4").read_bytes() == data
                and (folder / "words.srt").read_bytes() == sub
                and (folder / "convention").read_bytes() == folder.name.encode("ascii")
                for folder, data, sub in zip((a, b), fixtures, subtitles, strict=True)
            )
        )
    require(not root.exists())
    print(
        json.dumps(
            dict(
                sessions=proofs,
                matched=sum(p["matched"] for p in proofs),
                distinct=True,
                temporary_removed=True,
                private_approved=False,
            )
        )
    )


if __name__ == "__main__":
    run()
