"""Local foreground console for a separately supplied plugin and existing core."""
import json
import sys
import tempfile


def _saved(receipt, key, hashes):
    # True compares equal to 1 in Python. Check both fields' types as well.
    return (type(receipt) is dict and type(receipt.get("revision")) is int
            and receipt.get("current") is True
            and receipt == dict(job=key, state="saved", revision=1,
                                current=True, sha256=hashes))


def check():
    """CLI only. Use a disposable root, never an existing Studio instance."""
    from . import host, jobs, workspace
    from .resume import web_ready

    stage = "workspace"
    original = tempfile.tempdir
    try:
        workspace._private_root()
        with tempfile.TemporaryDirectory() as root:
            try:
                tempfile.tempdir = root
                handle = workspace.create()
                stage = "register"
                with workspace.reopen(handle) as (desk, slots):
                    project = slots[0]
                    plan = desk.preview(slots[0], 0, "booking3", "blue")
                    hashes = {k: v["after"] for k, v in plan["targets"].items()}
                    key = jobs.register(desk, slots[0], plan)
                stage = "handoff"
                result = host.handoff(handle, "1", key)
                if not _saved(result, key, hashes):
                    return dict(ok=False, stage=stage)
                stage = "reopen"
                with workspace.reopen(handle) as (desk, slots):
                    web = web_ready(desk.app)
                    # Verify the persisted job, not just a matching recipe. Stay
                    # inside the existing lease and never submit another run.
                    if (slots[0] != project
                            or desk.version(project) != (1, "booking3", "blue")
                            or desk.version(slots[1])[0] != 0 or desk.pending
                            or not _saved(jobs.process(desk, project, key, "status"), key, hashes)):
                        return dict(ok=False, stage=stage)
                    # Exercise recovery as if the original receipt and job ID
                    # never reached the terminal. Do not dispatch a second time.
                    from . import job_review
                    desk.app.selection = ("1", project)
                    current, rows, more = job_review.read(desk, project, "1")
                    if (current != plan["proposed"] or more or len(rows) != 1
                            or rows[0].get("job") != key or rows[0].get("state") != "saved"
                            or rows[0].get("plan") != plan):
                        return dict(ok=False, stage=stage)
                stage = "cleanup"
            finally:
                tempfile.tempdir = original
        return dict(ok=True, stage="complete", web_hook=web)
    except Exception:
        return dict(ok=False, stage=stage)


def main():
    if sys.argv[1:] == ["--check"]:
        try:
            result = check()
        except Exception:
            result = dict(ok=False, stage="load")
        print(json.dumps(result))
        return 0 if result["ok"] else 1
    if sys.argv[1:]:
        return 2
    try:
        from .resume import console
        console()
    except (EOFError, KeyboardInterrupt):
        print("已中断。未确认的任务请重开核对，不自动重发。")
        return 130
    except Exception:
        print("未能确认完成。请保留原工作区，核对宿主、版本和任务状态。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
