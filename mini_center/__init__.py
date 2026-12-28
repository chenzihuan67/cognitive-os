"""Opt-in, instance-local native mini program starter packs."""
import base64
from contextlib import closing, contextmanager
import hashlib
import secrets
import sqlite3
import threading
import time

from cognitive_os.private_state import state_database
from cognitive_os.studio_tools import require
from cognitive_os.vault_candidate import plain
from .templates import TARGETS, bundle


class Packs:
    def __init__(self, instance):
        self.path = state_database(instance, "mini-packs-v1.sqlite3")
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS packs(
                target TEXT PRIMARY KEY, version TEXT NOT NULL, enabled INTEGER NOT NULL,
                payload BLOB NOT NULL)""")

    @contextmanager
    def transaction(self):
        if self.path.exists() or self.path.is_symlink():
            plain(self.path)
            require(self.path.is_file() and self.path.stat().st_nlink == 1, "模块库不可用")
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def change(self, action, target):
        require(target in TARGETS, "不支持该平台")
        with self.transaction() as db:
            if action == "install":
                require(not self.row(db, target), "模块已安装")
                db.execute("INSERT INTO packs VALUES(?,?,1,?)",
                           (target, secrets.token_hex(16), bundle(target)))
            elif action == "uninstall":
                require(db.execute("DELETE FROM packs WHERE target=?", (target,)).rowcount, "模块未安装")
            else:
                require(action in ("enable", "disable"), "操作不可用")
                require(db.execute("UPDATE packs SET enabled=?,version=? WHERE target=?",
                                   (action == "enable", secrets.token_hex(16), target)).rowcount, "模块未安装")

    @staticmethod
    def row(db, target):
        return db.execute("SELECT version,enabled,payload FROM packs WHERE target=?", (target,)).fetchone()

    def status(self):
        with self.transaction() as db:
            result = {}
            for target in TARGETS:
                row = self.row(db, target)
                result[target] = ("absent" if not row else "invalid" if row[2] != bundle(target)
                                  else "enabled" if row[1] == 1 else "disabled")
            return result


class Desk:
    """Trusted local grants are one-use, scoped to one Studio instance and never persisted."""
    def __init__(self, app, packs):
        self.app, self.packs = app, packs
        self.pending = {}
        self.lock = threading.Lock()

    def allow(self, project, target, seconds):
        require(type(seconds) is int and 1 <= seconds <= 600 and target in TARGETS, "请核对平台和有效秒数")
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            row = self.packs.row(db, target)
            require(row and row[1] == 1 and row[2] == bundle(target), "模块不可用")
            self.pending[project, target] = (row[0], time.monotonic()+seconds, secrets.token_hex(16))

    @staticmethod
    def open_project(db, project):
        require(db.execute("SELECT 1 FROM projects WHERE id=? AND closed=0", (project,)).fetchone(),
                "请选择未结项项目")

    def revoke(self, project, target):
        with self.lock:
            self.pending.pop((project, target), None)

    def offers(self, projects):
        active = {p["id"] for p in projects if not p["closed"]}
        with self.lock, self.packs.transaction() as db:
            result = []
            for (project, target), (version, end, token) in list(self.pending.items()):
                row = self.packs.row(db, target)
                if (project in active and row and row[:2] == (version, 1)
                        and row[2] == bundle(target) and time.monotonic() < end):
                    result.append(dict(project=project, target=target, ticket=token))
                else:
                    self.pending.pop((project, target))
            return result

    def export(self, args):
        require(type(args) is dict and set(args) == {"project", "target", "ticket"}
                and all(type(v) is str for v in args.values()), "仅可下载当前邀请")
        project, target = args["project"], args["target"]
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            item = self.pending.get((project, target))
            require(item and item[2] == args["ticket"], "请重新核对本机邀请")
            self.pending.pop((project, target))
            row = self.packs.row(db, target)
            require(row and row[:2] == (item[0], 1) and row[2] == bundle(target)
                    and time.monotonic() < item[1], "模块已变更或邀请已到期")
            return dict(data=base64.b64encode(row[2]).decode(), sha256=hashlib.sha256(row[2]).hexdigest())


def attach(app, instance):
    require(app.path == state_database(instance, "studio.sqlite3"), "实例不匹配")
    require(getattr(app, "_mini_desk", None) is None, "已启用开发中心")
    app._mini_desk = Desk(app, Packs(instance))
    return app._mini_desk
