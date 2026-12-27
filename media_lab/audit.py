"""Use the existing CPU queue to classify this public test suite, with checkpoint recovery."""

import json
import sys
import tempfile
from pathlib import Path

from .portable import require


GROUPS = ("test_[a-c]*.py", "test_[d-m]*.py", "test_[n-r]*.py", "test_[s-z]*.py")


def run(suite="media_lab", *, group=None):
    require(suite in ("media_lab", "project_lab"))
    require(group is None or group in GROUPS)
    from compute_lab.independent import run as batch
    from compute_lab.iterate import assess
    from compute_lab.providers import environment, invoke

    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        env = environment(p)
        env["PYTHONUTF8"] = "1"
        state, out, err = invoke(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                "-c",
                "import sys,unittest;sys.path.insert(0,'.');unittest.main(module=None,verbosity=2)",
                "discover",
                "-s",
                suite,
                *(["-p", group] if group else []),
            ],
            b"",
            source,
            env,
            180,
            lambda: False,
        )
        log = out + "\n" + err
        require(state in ("ok", "failed"), "test not completed")
        score = assess("plugin", state, log, p / "summary")
        requests = [
            {"op": "triage", "data": {"text": log}},
            {"op": "classify", "data": {"text": log}},
        ]
        first = batch(p / "batch", "7" * 32, requests, limit=1)
        resumed = batch(p / "batch", "7" * 32)
        require(
            first["stop"] == "limit"
            and resumed["stop"] == "complete"
            and resumed["model_calls"] == 0
            and batch(p / "batch", "7" * 32) == resumed,
            "CPU queue failed",
        )
        require(
            resumed["results"][0]["value"] == score.get("counts"), "inconsistent counts"
        )
        report = {
            "suite": score,
            "completed": resumed["done"],
            "reopened": True,
            "model_calls": resumed["model_calls"],
        }
    report["temporary_removed"] = not p.exists()
    return report


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--suite", choices=("media_lab", "project_lab"), default="media_lab")
    info = run(p.parse_args().suite)
    print(json.dumps(info, indent=2))
    if info["suite"]["status"] != "ok" or info["suite"]["counts"]["skipped"]:
        raise SystemExit(2)
