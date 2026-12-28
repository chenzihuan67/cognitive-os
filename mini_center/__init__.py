"""Opt-in, instance-local native mini program starter packs."""
import base64
from contextlib import closing, contextmanager
import secrets
import sqlite3
import threading
import time

from cognitive_os.private_state import state_database
from cognitive_os.studio_tools import require
from cognitive_os.vault_candidate import plain
from .templates import TARGETS, bundle
from . import snapshots


class Packs:
    def __init__(self, instance):
        self.path = state_database(instance, "mini-packs-v1.sqlite3")
        with self.transaction() as db:
            snapshots.create(db)
            db.execute("""CREATE TABLE IF NOT EXISTS packs(
                target TEXT PRIMARY KEY, version TEXT NOT NULL, enabled INTEGER NOT NULL,
                payload BLOB NOT NULL)""")

            # Absence has an identity too. Preserve it across reopen and
            # rotate it atomically when a module is removed.
            db.execute("""CREATE TABLE IF NOT EXISTS mini_absence(
                target TEXT PRIMARY KEY, generation TEXT NOT NULL)""")
            for target in TARGETS:
                db.execute("INSERT OR IGNORE INTO mini_absence VALUES(?,?)",
                           (target, secrets.token_hex(16)))

    @contextmanager
    def transaction(self):
        if self.path.exists() or self.path.is_symlink():
            plain(self.path)
            require(self.path.is_file() and self.path.stat().st_nlink == 1, "模块库不可用")
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def preview_change(self, action, target):
        require(target in TARGETS, "不支持该平台")
        with self.transaction() as db:
            row = self.row(db, target)
            status = self._status(target, row)
            allowed = {"absent": ("install",), "invalid": ("uninstall",),
                       "disabled": ("enable", "uninstall"), "enabled": ("disable", "uninstall")}
            require(action in allowed[status], "请核对模块状态")
            return action, target, row

    def change(self, action, target, *, reviewed=None):
        require(target in TARGETS, "不支持该平台")
        with self.transaction() as db:
            if reviewed is not None:
                require(reviewed == (action, target, self.row(db, target)), "模块状态已变化")
            if action == "install":
                require(not self.row(db, target), "模块已安装")
                data = bundle(target)
                snapshots.validate(data, target, "booking", "jade")
                db.execute("INSERT INTO packs VALUES(?,?,1,?)",
                           (target, secrets.token_hex(16), data))
            elif action == "uninstall":
                require(db.execute("DELETE FROM packs WHERE target=?", (target,)).rowcount, "模块未安装")
                require(db.execute("UPDATE mini_absence SET generation=? WHERE target=?",
                                   (secrets.token_hex(16), target)).rowcount, "模块记录缺失")
            else:
                require(action in ("enable", "disable"), "操作不可用")
                if action == "enable":
                    require(self._status(target, self.row(db, target)) in ("enabled", "disabled"),
                            "模块不可用")
                require(db.execute("UPDATE packs SET enabled=?,version=? WHERE target=?",
                                   (action == "enable", secrets.token_hex(16), target)).rowcount, "模块未安装")

    @staticmethod
    def row(db, target):
        return db.execute("SELECT version,enabled,payload FROM packs WHERE target=?", (target,)).fetchone()

    @staticmethod
    def _status(target, row):
        if not row:
            return "absent"
        if row[1] not in (0, 1):
            return "invalid"
        try:
            snapshots.validate(row[2], target, "booking", "jade")
        except ValueError:
            return "invalid"
        return "enabled" if row[1] else "disabled"

    def status(self):
        with self.transaction() as db:
            return {t: self._status(t, self.row(db, t)) for t in TARGETS}


class Desk:
    """Trusted local grants are one-use, scoped to one Studio instance and never persisted."""
    def __init__(self, app, packs):
        self.app, self.packs = app, packs
        self.pending = {}
        self.staging = {}
        self.lock = threading.Lock()

    def version(self, project):
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            return snapshots.current(db, project)

    def history(self, project):
        """Last twenty saved recipes only. A grant is never returned or restored."""
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            head = snapshots.current(db, project)[0]
            history = []
            for number in range(head, max(head - 20, 0), -1):
                try:
                    history.append(snapshots.read_version(db, project, number))
                except snapshots.InvalidRecipe:
                    history.append((number, None, None))
            return history

    def preview(self, project, expected, template=None, color=None, *, revision=None):
        """Host-only preview. No package installation, permission or revision changes."""
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            current = snapshots.current(db, project)
            require(type(expected) is int and expected == current[0], "项目版本已变化")
            if revision is not None:
                require(template is None and color is None and type(revision) is int
                        and 0 < revision < expected, "请选择历史版本")
                _, template, color = snapshots.read_version(db, project, revision)
            from .proposal import preview
            return preview(current, template, color)

    @staticmethod
    def _check_review(db, project, expected, template, color, reviewed):
        if reviewed is not None:
            current = snapshots.current(db, project)
            require(current[0] == expected and reviewed == snapshots.compare(
                current, (expected + 1, template, color)), "预览已变化")

    def save(self, project, expected, template, color, *, reviewed=None):
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            self._check_review(db, project, expected, template, color, reviewed)
            return snapshots.save(db, project, expected, template, color)

    def recover(self, project, expected, revision):
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            return snapshots.recover(db, project, expected, revision)

    def restore(self, project, expected, revision, *, reviewed=None):
        require(type(revision) is int and type(expected) is int and 0 < revision < expected, "请选择历史版本")
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            _, template, color = snapshots.read_version(db, project, revision)
            self._check_review(db, project, expected, template, color, reviewed)
            return snapshots.save(db, project, expected, template, color)

    def grant_preview(self, project, target):
        """Capture what a trusted local prompt will display. Not a grant."""
        require(target in TARGETS, "不支持该平台")
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            row = self.packs.row(db, target)
            require(self.packs._status(target, row) == "enabled", "模块不可用")
            version = snapshots.current(db, project)
            return project, target, row[0], version

    def allow(self, project, target, seconds, *, expected=0, preview=None):
        require(type(seconds) is int and 1 <= seconds <= 600 and target in TARGETS, "请核对平台和有效秒数")
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            row = self.packs.row(db, target)
            require(self.packs._status(target, row) == "enabled", "模块不可用")
            version = snapshots.current(db, project)
            require(type(expected) is int and expected == version[0], "请重新核对项目版本")
            require(preview is None or preview == (project, target, row[0], version), "下载范围已变更")
            invitation = self.offer(project, target, secrets.token_hex(16), version)
            self.staging.pop((project, target), None)
            self.pending[project, target] = (row[0], time.monotonic()+seconds, invitation, version)

    @staticmethod
    def offer(project, target, token, version):
        revision, template, color = version
        return dict(project=project, target=target, ticket=token, revision=str(revision),
                    template=template, color=color,
                    sha256=snapshots.validate(bundle(target, template, color), target, template, color))

    @staticmethod
    def open_project(db, project):
        require(db.execute("SELECT 1 FROM projects WHERE id=? AND closed=0", (project,)).fetchone(),
                "请选择未结项项目")

    def revoke(self, project, target):
        with self.lock:
            self.pending.pop((project, target), None)
            self.staging.pop((project, target), None)

    def offers(self, projects):
        active = {p["id"] for p in projects if not p["closed"]}
        with self.lock, self.packs.transaction() as db:
            result = []
            for (project, target), (generation, end, invitation, version) in list(self.pending.items()):
                row = self.packs.row(db, target)
                try:
                    valid = version == snapshots.current(db, project)
                except ValueError:
                    valid = False
                if (valid and project in active and row and row[:2] == (generation, 1)
                        and row[2] == bundle(target) and time.monotonic() < end):
                    result.append(invitation.copy())
                else:
                    self.pending.pop((project, target))
            return result

    def export(self, args):
        return self._consume(args)

    @contextmanager
    def stage_local(self, args):
        """Reserve once. Only the trusted console may finish a local publication."""
        key = args["project"], args["target"]
        marker = object()
        try:
            result = self._consume(args, marker)

            def publish(link):
                project, target = key
                with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
                    active = self.staging.get(key)
                    require(active and active[0] is marker, "交付已失效")
                    _, item = self.staging.pop(key)
                    self.open_project(studio, project)
                    row = self.packs.row(db, target)
                    require(row and row[:2] == (item[0], 1) and row[2] == bundle(target)
                            and snapshots.current(db, project) == item[3]
                            and time.monotonic() < item[1], "交付范围已变化或已到期")
                    link()

            yield result, publish
        finally:
            with self.lock:
                active = self.staging.get(key)
                if active and active[0] is marker:
                    self.staging.pop(key)

    def _consume(self, args, marker=None):
        require(type(args) is dict and set(args) == {"project", "target", "ticket", "revision", "template", "color", "sha256"}
                and all(type(v) is str for v in args.values()), "仅可下载当前邀请")
        project, target = args["project"], args["target"]
        with self.lock, self.app.transaction() as studio, self.packs.transaction() as db:
            self.open_project(studio, project)
            item = self.pending.get((project, target))
            # Match the issued fields before regenerating any code. Once a matching
            # attempt starts, a generator failure must not revive the invitation.
            require(item and args == item[2], "请重新核对本机邀请")
            self.pending.pop((project, target))
            row = self.packs.row(db, target)
            require(row and row[:2] == (item[0], 1) and row[2] == bundle(target)
                    and time.monotonic() < item[1], "模块已变更或邀请已到期")
            version = snapshots.current(db, project)
            require(version == item[3], "项目版本已变更")
            data = bundle(target, *version[1:])
            digest = snapshots.validate(data, target, *version[1:])
            require(digest == item[2]["sha256"], "交付内容与授权不符")
            result = dict(data=base64.b64encode(data).decode(), sha256=digest)
            require(time.monotonic() < item[1], "邀请已到期")
            if marker is not None:
                self.staging[project, target] = (marker, item)
            return result


def attach(app, instance):
    require(app.path == state_database(instance, "studio.sqlite3"), "实例不匹配")
    require(getattr(app, "_mini_desk", None) is None, "已启用开发中心")
    app._mini_desk = Desk(app, Packs(instance))
    return app._mini_desk
