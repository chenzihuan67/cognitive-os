"""Use the existing CPU queue to classify this public test suite, with checkpoint recovery."""

import json
from importlib.machinery import PathFinder
import os
import sys
import tempfile
from pathlib import Path

from .portable import require, path_check


GROUPS = ("test_[a-c]*.py", "test_[d-m]*.py", "test_[n-r]*.py", "test_[s-z]*.py")


# Project regression uses a reviewed list, never test names from the CLI or a receipt.
PROJECT_BATCHES = tuple(
    tuple("project_lab.test_" + name for name in row.split())
    for row in (
        "action action_audio action_audit align brackets camera changes",
        "citations coverage",
        "coverage_ranges",
        "derivative_trial display_planes ephemeral event_frames event_paths event_pcm",
        "event_review guard",
        "examples growth range_trial teaching_steps sound_windows",
        "impact impacts indexes lesson_preview",
        "links marker motion_controls motion_holdout motion_spans move",
        "origins overlap pcm peak_boundaries perception place_sequence",
        "points project public_samples pulse_origin qualification",
        "recovery reel reel_coverage regions regression",
        "rehearsal representation_check retrieval review sample_projection scene_holdout scene_patterns",
        "scene_regions scenes",
        "scratch sequence sheet source_evidence speech_context street_reference",
        # Isolate the costly owner fixtures without increasing TIME_LIMIT.
        "studio_lessons",
        "teaching_trial traces transitions video visual workbench",
        "studio_review",
        "studio_panels",
    )
)
TIME_LIMIT = 180


def node_reader(search):
    """Resolve the optional reader once. No current directory or PATHEXT lookup."""
    name = "node.exe" if os.name == "nt" else "node"
    for entry in search.split(os.pathsep):
        directory = Path(entry)
        if not directory.is_absolute() or entry.startswith(("//", chr(92) * 2)):
            continue
        candidate = directory / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate.resolve(strict=True))
    return None


def check_modules(folder, modules):
    for module in modules:
        approved = path_check(folder / (module.rsplit(".", 1)[1] + ".py"))
        spec = PathFinder.find_spec(module, [str(folder)])
        require(
            spec is not None
            and spec.submodule_search_locations is None
            and spec.origin == str(approved),
            "unexpected test module",
        )


def _selection(suite, group, project_batch):
    require(suite in ("media_lab", "project_lab"))
    require(group is None or group in GROUPS)
    if project_batch is None:
        return ("discover", "-s", suite, *(("-p", group) if group else ()))
    require(
        suite == "project_lab"
        and group is None
        and type(project_batch) is int
        and 0 <= project_batch < len(PROJECT_BATCHES),
        "unexpected project batch",
    )
    return PROJECT_BATCHES[project_batch]


def run(suite="media_lab", *, group=None, project_batch=None):
    selection = _selection(suite, group, project_batch)
    from compute_lab.independent import run as batch
    from compute_lab.iterate import assess
    from compute_lab.providers import environment, invoke

    source = Path(__file__).resolve().parents[1]
    if project_batch is not None:
        check_modules(source / "project_lab", selection)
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
                *selection,
            ],
            b"",
            source,
            env,
            TIME_LIMIT,
            lambda: False,
        )
        log = out + "\n" + err
        if state not in ("ok", "failed"):
            reason = (
                state
                if state in ("timeout", "output_limit", "cancelled")
                else "incomplete"
            )
            raise ValueError(f"test not completed ({reason})")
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
