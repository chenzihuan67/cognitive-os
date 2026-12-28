"""Local foreground console for a separately supplied plugin and existing core."""
import json
import sys
import tempfile


def check():
    """CLI only. Use a disposable root, never an existing Studio instance."""
    from . import host, jobs, workspace
    from cognitive_os import studio_server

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
                    plan = desk.preview(slots[0], 0, "booking3", "blue")
                    key = jobs.register(desk, slots[0], plan)
                stage = "handoff"
                result = host.handoff(handle, "1", key)
                if result["state"] != "saved":
                    return dict(ok=False, stage=stage)
                stage = "reopen"
                with workspace.reopen(handle) as (desk, slots):
                    if (desk.version(slots[0]) != (1, "booking3", "blue")
                            or desk.version(slots[1])[0] != 0 or desk.pending
                            or result["sha256"] != {k: v["after"] for k, v in plan["targets"].items()}):
                        return dict(ok=False, stage=stage)
                stage = "cleanup"
            finally:
                tempfile.tempdir = original
        return dict(ok=True, stage="complete", web_hook=hasattr(studio_server, "_local_dispatch"))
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
