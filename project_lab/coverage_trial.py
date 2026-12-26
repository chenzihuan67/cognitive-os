"""Use the prior public 30-scene material as a batch. This does not score answers."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile

from media_lab.portable import digest, read, require
from .coverage import session
from .project import Project, create, head


def run(suite, model):
    from cognitive_os.linux_worker_policy import apply_linux_policy

    require(apply_linux_policy()["filter_loaded"])
    pins = json.loads(
        read(Path(__file__).resolve().parents[1] / "media_lab" / "FROZEN.json")
    )
    require(digest(read(suite / "manifest.json")) == pins["video_inputs"])
    files = pins["frozen_files"]
    require(
        files
        == {p.relative_to(suite).as_posix(): digest(read(p)) for p in suite.glob("*/*")}
    )
    names = sorted({str(Path(n).parent) for n in files})
    require(len(names) == 30)
    groups = {k: [] for k in sorted(set(key[0] for key in names))}
    for name in names:
        folder = suite / name
        inputs = {p.name: p for p in folder.iterdir()}
        if "clip.mp4" in inputs:
            paths = [inputs.pop("clip.mp4")]
            if "words.srt" in inputs:
                paths.append(inputs.pop("words.srt"))
            groups[name[0]].append((name, paths))
        for filename in sorted(inputs):
            groups[name[0]].append((name, [inputs[filename]]))
    missing = []
    with tempfile.TemporaryDirectory() as tmp, session() as jobs:
        root = Path(tmp).resolve()
        projects = {}
        for group, inputs in groups.items():
            folder = root / group
            create(folder)
            for scene, paths in inputs:
                args = (
                    dict(speech=model, speech_model_id="tiny")
                    if paths[0].suffix == ".wav"
                    else {}
                )
                try:
                    Project(folder, head(folder)).add(paths, scope=scene, **args)
                except ValueError as ex:
                    if args and str(ex) == "no evidence or over budget":
                        missing.append(scene + "/sound.wav")
                    else:
                        raise
            p = Project(folder, head(folder))
            with p._view.transaction() as (_, doc):
                if doc["items"]:
                    projects[group] = p
            print(
                group,
                "sources",
                len(inputs),
                "rejected",
                len(missing),
                file=sys.stderr,
                flush=True,
            )
        # Preprocess independent sources in parallel. Studio still serializes
        # dispatch on its CPU lane inside this one isolated instance.
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = dict(
                zip(projects, pool.map(jobs.submit, projects.values()), strict=True)
            )
        require(len(tasks) == len(set(tasks.values())))
        for group, p in projects.items():
            require(jobs.submit(p) == tasks[group])
            require(jobs.run(p, tasks[group]) == "review")
        jobs.reopen()
        reports = {}
        for group, p in projects.items():
            task = tasks[group]
            jobs.accept(p, task)
            reports[group] = jobs.result(p, task)
        state = jobs._app.snapshot()
        require(
            len(state["tasks"]) == len(projects)
            and all(x["state"] == "accepted" for x in state["tasks"])
        )
        require(len({x["title"] for x in state["projects"]}) == 1)
        scratch = jobs._config.parent
    require(not root.exists() and not scratch.exists())
    return dict(
        scenes=len(names),
        input_files=len(files),
        transcript_rejections=missing,
        groups=reports,
        tasks=len(tasks),
        unique_titles=1,
        temporary_removed=True,
        aggregation_model_calls=0,
        grading_run=False,
    )


if __name__ == "__main__":
    require(len(sys.argv) == 3)
    print(
        json.dumps(
            run(Path(sys.argv[1]).absolute(), Path(sys.argv[2]).absolute()), indent=2
        )
    )
