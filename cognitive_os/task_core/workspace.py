"""Existing Studio owner session, read-only by default."""
from .inspection import MixedAuthority, jobs, workbench_summary


class CoreWorkspace:
    def __init__(self, path):
        self.path = path
        self.trusted_pdf_digests = frozenset()
        self.dialogue_engine = None  # Trusted local host only, never from HTTP.

    def snapshot(self):
        rows = jobs(self.path, details=True)
        from .cpu import enabled
        from . import projects
        writes = enabled(self.path)
        summary = workbench_summary(self.path)
        editable = any(room["enabled"] and room["id"] != "tasks" for room in summary["rooms"])
        return {"tasks": rows, "read_only": not editable, "cpu_difference": writes,
                "projects": projects.listing(self.path) if writes else [],
                "remote_configurable": False, "workbench": summary}

    def local_request(self, action, args):
        if action == "snapshot" and args == {}:
            return self.snapshot()
        if action == "cpuTask":
            from .cpu import command
            return command(self.path, args)
        if action == "taskControl":
            from .control import command
            return command(self.path, args)
        if action == "installTask":
            from .control import install_command
            return install_command(self.path, args)
        if action == "dialogueTask":
            from .dialogue import command
            return command(self.path, args, engine=self.dialogue_engine)
        if action == "sourceNote":
            from .cognition import command
            return command(self.path, args)
        if action == "documentTask":
            from .document_domain import command
            return command(self.path, args, trusted_pdfs=self.trusted_pdf_digests)
        if action == "performanceQuery":
            from .telemetry import query
            if type(args) is not dict or not set(args) <= {"limit"}:
                raise ValueError("unexpected performanceQuery args")
            return query(self.path, limit=args.get("limit", 50))
        if action == "handoffAction":
            from . import handoff
            if type(args) is not dict:
                raise ValueError("invalid handoffAction")
            op = args.get("operation")
            if (op == "build" and "revision_ref" in args
                    and set(args) <= {"operation", "revision_ref", "blockers", "next_step"}):
                return handoff.build_package(
                    self.path,
                    revision_ref=args["revision_ref"],
                    blockers=args.get("blockers", ()),
                    next_step=args.get("next_step", ""),
                )
            if (op == "verify" and "package" in args
                    and set(args) <= {"operation", "package", "expected_revision"}):
                return handoff.verify_package(self.path, args["package"],
                                              expected_revision=args.get("expected_revision"))
            raise ValueError("unsupported handoffAction")
        if action == "remoteOwner" and type(args) is dict:
            return self.remote_access.owner(**args)
        raise MixedAuthority()


class LocalOwner:
    """Only the existing authenticated loopback owner handler can reach this."""
    def __init__(self, app):
        self.app = app

    def owner(self, operation, **args):
        if operation == "personalModelQueueStatus" and not args:
            return {"read_only": True, "items": jobs(self.app.path, installs_only=True)}
        raise MixedAuthority()
