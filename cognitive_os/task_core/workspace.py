"""Existing Studio owner session, read-only by default."""
from .inspection import MixedAuthority, jobs, workspace_snapshot


class CoreWorkspace:
    def __init__(self, path):
        self.path = path
        self.owner_session = None
        self.trusted_png = None
        self.trusted_pdf_digests = frozenset()
        self.trusted_xlsx_digests = frozenset()
        self.trusted_docx_digests = frozenset()
        self.dialogue_engine = None  # Trusted local host only, never from HTTP.
        self._pull_selection = None

    def bind_pull_selection(self, selected):
        """Trusted local host only. Drop the previous view even when replacement fails."""
        from .inspection import readonly
        from .ollama_bridge import pull_selection_snapshot
        self._pull_selection = None
        if selected is None:
            return
        if type(selected) is not list or not 1 <= len(selected) <= 5 or any(type(i) is not dict for i in selected):
            raise ValueError("invalid host pull selection")
        frozen = [item.copy() for item in selected]
        with readonly(self.path) as db:
            pull_selection_snapshot(db, frozen)
        self._pull_selection = frozen

    def snapshot(self):
        data = workspace_snapshot(self.path, pull_selection=self._pull_selection)
        if self.owner_session is not None:
            from .session_panel import command
            data["owner_session"] = command(self.owner_session, self.path, {"operation": "status"})
        return data

    def local_request(self, action, args):
        if action == "snapshot" and args == {}:
            return self.snapshot()
        if action == "ownerSession":
            from .session_panel import command
            return command(self.owner_session, self.path, args)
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
            return command(self.path, args, trusted_pdfs=self.trusted_pdf_digests, trusted_png=self.trusted_png,
                           trusted_docx=self.trusted_docx_digests, trusted_xlsx=self.trusted_xlsx_digests)
        if action == "performanceQuery":
            from .telemetry import request
            return request(self.path, args)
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
