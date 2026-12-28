"""Immutable local recipes. No filesystem extraction or project execution."""
from hashlib import sha256
from io import BytesIO
import json
import re
from zipfile import ZipFile

from cognitive_os.studio_tools import require
from .templates import COLORS, TEMPLATES, TARGETS, bundle

DEFAULT = (0, "booking", "jade")


def validate(data, target, template, color):
    # Only canonical, bounded, trusted archives reach the ZIP reader.
    require(target in TARGETS and data == bundle(target, template, color), "工程与模板不一致")
    markup, style = TARGETS[target]
    with ZipFile(BytesIO(data)) as archive:
        read = archive.read
        config = json.loads(read("project.config.json"))
        require(config == {"projectname": "demo-" + target, "compileType": "miniprogram"}, "配置不匹配")
        page, = json.loads(read("app.json"))["pages"]
        require(page == "pages/home/index", "页面路由不符")
        paths = ["app.js", "app.json", "project.config.json"]
        paths.extend(page + "." + ext for ext in ("js", "json", markup, style))
        require(sorted(paths) == sorted(archive.namelist()) and archive.testzip() is None, "工程文件不完整")
        require(json.loads(read(page + ".json")) == {}, "页面配置不符")
        handlers = re.findall(r'bindtap="(\w+)"', read(page + "." + markup).decode())
        script = read(page + ".js").decode()
        require(handlers and all(name + "()" in script for name in handlers), "事件未绑定")
        require(COLORS[color] in read(page + "." + style).decode(), "配色不符")
    return sha256(data).hexdigest()


def create(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mini_versions(
        project TEXT NOT NULL, revision INTEGER NOT NULL, template TEXT NOT NULL,
        color TEXT NOT NULL, seal TEXT NOT NULL, PRIMARY KEY(project,revision))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mini_heads(
        project TEXT PRIMARY KEY, revision INTEGER NOT NULL, seal TEXT NOT NULL)""")


def seal(project, version):
    revision, template, color = version
    require(type(revision) is int and revision > 0 and template in TEMPLATES and color in COLORS,
            "版本字段不符")
    hashes = [validate(bundle(platform, template, color), platform, template, color) for platform in TARGETS]
    return sha256(json.dumps([project, version, hashes]).encode()).hexdigest()


def read_version(db, project, revision, head_seal=None):
    row = db.execute("SELECT template,color,seal FROM mini_versions WHERE project=? AND revision=?",
                     (project, revision)).fetchone()
    require(row and row[2] == seal(project, (revision, *row[:2])), "版本损坏或不存在")
    if head_seal is not None:
        require(row[2] == head_seal, "当前版本不符")
    return revision, *row[:2]


def current(db, project):
    head = db.execute("SELECT revision,seal FROM mini_heads WHERE project=?", (project,)).fetchone()
    latest = db.execute("SELECT MAX(revision) FROM mini_versions WHERE project=?", (project,)).fetchone()[0]
    if not head and latest is None:
        return DEFAULT
    require(head and head[0] == latest, "版本记录不完整")
    return read_version(db, project, latest, head[1])


def save(db, project, expected, template, color):
    require(type(expected) is int and expected == current(db, project)[0], "项目版本已变化")
    version = (expected + 1, template, color)
    checksum = seal(project, version)
    db.execute("INSERT INTO mini_versions VALUES(?,?,?,?,?)", (project, *version, checksum))
    db.execute("INSERT OR REPLACE INTO mini_heads VALUES(?,?,?)", (project, version[0], checksum))
    return version
