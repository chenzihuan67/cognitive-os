"""Read-only local owner projection, served by the original Studio session."""
from .inspection import MixedAuthority, jobs


class CoreWorkspace:
    def __init__(self, path):
        self.path = path

    def snapshot(self):
        rows = jobs(self.path, details=True)
        return {"tasks": rows, "read_only": True, "remote_configurable": False}

    def local_request(self, action, args):
        if action == "snapshot" and args == {}:
            return self.snapshot()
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
