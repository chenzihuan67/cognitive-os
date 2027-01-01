"""Common command-line entry point for local applications."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import vault_cli


def _review_handler(action):
    """Resolve the same local callable for dispatch and the offline host check."""
    if action == "hub-review":
        from .hub_review import draft_review
        return draft_review
    if action == "knowledge":
        from .knowledge import knowledge
        return knowledge
    raise ValueError("Unknown review command")


def _task_request():
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate task request field")
        return obj

    raw = sys.stdin.buffer.read(4097)
    if len(raw) > 4096:
        raise ValueError("Task core request too large")
    return json.loads(raw, object_pairs_hook=unique)


def _unified_dashboard(args):
    from .task_core.inspection import existing
    config = args.instance.absolute()
    if (args.root is not None or args.disk or args.port is not None or args.vault_research_copy
            or config.name != "instance.toml" or config.resolve() != config or existing(config) is None):
        raise ValueError("请指定已有统一内核实例的 instance.toml，不支持旧控制台参数。")
    if not args.open and not sys.stdout.isatty():
        raise ValueError("请在本机交互终端启动或指定 --open，避免会话地址进入日志。")
    from . import ship
    with ship.workspaces(config.parent, observe_performance=False, require_core=True) as (server, url, control, _):
        if control is not None or server.server_address[0] != "127.0.0.1":
            raise ValueError("仅允许本机统一工作台。")
        if args.open:
            import webbrowser
            if not webbrowser.open(url):
                raise ValueError("未能打开浏览器，请在本机交互终端去掉 --open 后重试。")
        else:
            print("本机会话地址，请勿分享", url, flush=True)
        print("统一工作台已启动，请等待操作完成后按 Ctrl+C 关闭。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cognitive-os")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "plan", "run"):
        command = commands.add_parser(action)
        command.add_argument("instance", type=Path)
        if action != "check":
            command.add_argument("project")
        if action == "run":
            command.add_argument("argv", nargs=argparse.REMAINDER)
    cpu = commands.add_parser("cpu-task", help="isolated owner difference operation, JSON on stdin")
    cpu.add_argument("instance", type=Path)
    ctrl = commands.add_parser("task-control", help="isolated owner task lifecycle control, JSON on stdin")
    ctrl.add_argument("instance", type=Path)
    inst = commands.add_parser("install-task", help="isolated owner synthetic install control, JSON on stdin")
    inst.add_argument("instance", type=Path)
    review = commands.add_parser("hub-review", help="draft a source assessment with a local hub")
    review.add_argument("instance", type=Path)
    review.add_argument("source_id", type=int)
    model_info = commands.add_parser("model-info", help="inspect installed model provenance")
    model_info.add_argument("model")
    audit = commands.add_parser("task-review", help="record or inspect a task outcome")
    audit.add_argument("instance", type=Path)
    audit.add_argument("job_id")
    audit.add_argument("--unified", action="store_true", help="read verified task-core decisions only")
    audit.add_argument("input", type=Path, nargs="?", help="UTF-8 JSON review; omit to read history")
    records = commands.add_parser("knowledge", help="review evidence in a private instance")
    records.add_argument("instance", type=Path)
    records.add_argument("operation", choices=("source", "sources", "review", "history", "restore"))
    records.add_argument("input", type=Path, nargs="?", help="UTF-8 JSON object")
    inventory = commands.add_parser("inventory", help="inspect local resources without writing files")
    inventory.add_argument("--root", type=Path)
    inventory.add_argument("--disk", type=Path, action="append", default=[])
    for action in ("enqueue", "jobs", "work-once", "cancel", "mark-interrupted"):
        command = commands.add_parser(action)
        command.add_argument("instance", type=Path)
        if action in ("enqueue", "work-once"):
            command.add_argument("--unified", action="store_true",
                                 help=("fixed local difference only, use before INSTANCE. Read JSON on stdin with " +
                                       ("request, values, deadline. PROJECT is cpu_lab or a project ID. No argv."
                                        if action == "enqueue" else
                                        "task, revision, fingerprint and optional project. Requires prior authorization.")))
        if action == "enqueue":
            command.add_argument("project")
            command.add_argument("argv", nargs=argparse.REMAINDER)
        if action in ("cancel", "mark-interrupted"):
            command.add_argument("job_id")
            command.add_argument("--unified", action="store_true",
                                 help="target an existing task-core task only" +
                                 ("; read attempt, session, evidence_hash and verified_stopped as JSON on stdin"
                                  if action == "mark-interrupted" else "; request cancellation, never attest a stop"))
        if action == "mark-interrupted":
            command.add_argument("--confirm-worker-stopped", action="store_true", required=True)
    dashboard = commands.add_parser("dashboard", help="show local browser console")
    dashboard.add_argument("instance", type=Path)
    dashboard.add_argument("--root", type=Path)
    dashboard.add_argument("--disk", type=Path, action="append", default=[])
    dashboard.add_argument("--port", type=int, help="legacy port (default 8765)")
    dashboard.add_argument("--unified", action="store_true",
                           help="open existing local task-core workbench on a dynamic loopback port")
    dashboard.add_argument("--open", action="store_true")
    dashboard.add_argument("--vault-research-copy", action="store_true", help="Enable copy-only vault page")
    vault_cli.configure(commands.add_parser("vault", help="copy-only storage candidate"))
    args = parser.parse_args(argv)
    try:
        if args.action in ("cpu-task", "task-control", "install-task"):
            from .task_core.inspection import existing
            if args.action == "cpu-task":
                from .task_core.cpu import command as run_op
            elif args.action == "task-control":
                from .task_core.control import command as run_op
            else:
                from .task_core.control import install_command as run_op
            print(json.dumps(run_op(existing(args.instance), _task_request())))
            return 0
        if args.action in ("enqueue", "work-once") and args.unified:
            from .task_core import cpu as difference
            from .task_core.inspection import existing
            path = existing(args.instance)
            if path is None or getattr(args, "argv", None):
                raise ValueError("统一内核差值任务只接受已启用的实例和标准输入 JSON，不接受命令行载荷")
            request = _task_request()
            if type(request) is not dict or "operation" in request:
                raise ValueError("需要指定差值任务参数，操作由入口决定")
            if args.action == "enqueue":
                if "project" in request:
                    raise ValueError("项目只从命令行选择")
                if args.project != difference.PROJECT:
                    request["project"] = args.project
                request["operation"] = "submit"
            else:
                request["operation"] = "execute"
            print(json.dumps(difference.command(path, request)))
            return 0
        if args.action in ("cancel", "mark-interrupted") and args.unified:
            from .task_core.inspection import existing
            from .task_core.control import command
            path = existing(args.instance)
            if path is None:
                raise ValueError("未找到统一内核账本，未执行旧任务操作")
            request = dict(operation="cancel", task=args.job_id, confirmed=True)
            if args.action == "mark-interrupted":
                proof = _task_request()
                if type(proof) is not dict or set(proof) != {"attempt", "session", "evidence_hash", "verified_stopped"}:
                    raise ValueError("需要本次尝试、会话、证据摘要及明确停机核实")
                request = dict(operation="confirm_stopped", task=args.job_id,
                               confirmed=args.confirm_worker_stopped, **proof)
            print(json.dumps(command(path, request)))
            return 0
        if args.action == "task-review" and args.unified:
            from .task_core.inspection import existing
            from .task_core.control import command
            if args.input is not None:
                raise ValueError("统一内核复核历史只读，请使用对应领域的独立验收入口")
            history = command(existing(args.instance), dict(operation="review_history", task=args.job_id))
            print(json.dumps(history, ensure_ascii=True, indent=2))
            return 0
        if args.action == "dashboard" and args.unified:
            return _unified_dashboard(args)
        if args.action in ("jobs", "enqueue", "work-once", "cancel", "mark-interrupted",
                            "run", "task-review", "dashboard", "hub-review"):
            from .task_core.inspection import existing, jobs, MixedAuthority
            path = existing(args.instance)
            if path is not None:
                if args.action != "jobs":
                    raise MixedAuthority()
                print(json.dumps(jobs(path), ensure_ascii=True, indent=2))
                return 0
        if args.action == "vault":
            print(json.dumps(vault_cli.run(args), ensure_ascii=True, indent=2))
            return 0
        if args.action == "hub-review":
            draft_review = _review_handler(args.action)
            print(json.dumps(draft_review(args.instance, args.source_id), ensure_ascii=True, indent=2))
            return 0
        if args.action == "task-review":
            from .queue import JobQueue
            queue = JobQueue(args.instance)
            data = json.loads(args.input.read_text(encoding="utf-8-sig")) if args.input else None
            print(json.dumps(queue.review(args.job_id, data), ensure_ascii=True, indent=2))
            return 0
        if args.action == "model-info":
            from . import ollama_adapter
            from .model_provider import TextProvider
            provider: TextProvider = ollama_adapter
            print(json.dumps(provider.describe(args.model), ensure_ascii=True, indent=2))
            return 0
        if args.action == "knowledge":
            data = json.loads(args.input.read_text(encoding="utf-8-sig")) if args.input else {}
            knowledge = _review_handler(args.action)
            print(json.dumps(knowledge(args.instance, args.operation, data), ensure_ascii=True, indent=2))
            return 0
        if args.action == "dashboard":
            from .dashboard import serve
            serve(args.instance, args.root, args.disk, 8765 if args.port is None else args.port,
                  args.open, args.vault_research_copy)
            return 0
        if args.action == "inventory":
            from .inventory import discover
            print(json.dumps(discover(args.root, args.disk), ensure_ascii=True, indent=2))
            return 0
        if args.action in ("enqueue", "jobs", "work-once", "cancel", "mark-interrupted"):
            from .queue import JobQueue
            queue = JobQueue(args.instance)
            if args.action == "enqueue":
                command = args.argv
                if command and command[0] == "--":
                    command = command[1:]
                print(queue.enqueue(args.project, command))
            elif args.action == "jobs":
                print(json.dumps(queue.jobs(), ensure_ascii=True, indent=2))
            elif args.action == "work-once":
                job = queue.work_once()
                print(json.dumps(job, ensure_ascii=True, indent=2))
                return 1 if job and job["state"] == "failed" else 0
            elif args.action == "cancel":
                queue.cancel(args.job_id)
            else:
                queue.confirm_stopped(args.job_id)
            return 0
        if args.action == "check":
            from check_instance import check_instance
            check_instance(args.instance)
            print("Instance OK")
            return 0
        from .registry import plan_project
        plan = plan_project(args.instance, args.project)
        if args.action == "plan":
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        command = args.argv
        if command and command[0] == "--":
            command = command[1:]
        from .adapters import ADAPTERS
        adapter = ADAPTERS.get(plan["runtime"])
        if adapter is None:
            raise ValueError("no adapter for this runtime")
        return adapter(plan, command)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
