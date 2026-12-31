"""Existing Studio owner session, read-only by default."""
from .inspection import MixedAuthority, jobs, workbench_summary


class CoreWorkspace:
    def __init__(self, path):
        self.path = path

    def snapshot(self):
        rows = jobs(self.path, details=True)
        from .cpu import enabled
        writes = enabled(self.path)
        return {"tasks": rows, "read_only": not writes, "cpu_difference": writes,
                "remote_configurable": False, "workbench": workbench_summary(self.path)}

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
            return command(self.path, args)
        if action == "documentTask":
            from .document_domain import command
            return command(self.path, args)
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
