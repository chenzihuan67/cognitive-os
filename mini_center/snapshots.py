"""Immutable local recipes. No filesystem extraction or project execution."""
from hashlib import sha256
from io import BytesIO
import json
import re
from zipfile import ZipFile

from cognitive_os.studio_tools import require
from .bindings import TITLES, check_page
from .templates import COLORS, TEMPLATES, TARGETS, bundle

DEFAULT = (0, "booking", "jade")
STYLE_SHA256 = {
    "jade": "df0728af6a602cbd20524844c0f8cd04768d0ed610bc98a83a69ec0404ce2095",
    "blue": "5e5c280746650a49cd6e029550248c1dcef56689b8cdf4ed790feeb9635a64eb",
}


def _config(data):
    def unique(items):
        obj = dict(items)
        require(len(obj) == len(items), "配置键重复")
        return obj

    return json.loads(data.decode("utf-8"), object_pairs_hook=unique)


def validate(data, target, template, color):
    checked_sources(data, target, template, color)
    return sha256(data).hexdigest()


def checked_sources(data, target, template, color):
    """Return only the independently checked built-in compiler inputs."""
    # Only canonical, bounded, trusted archives reach the ZIP reader.
    require(target in TARGETS and data == bundle(target, template, color), "工程与模板不一致")
    markup, style = TARGETS[target]
    with ZipFile(BytesIO(data)) as archive:
        read = archive.read
        config = _config(read("project.config.json"))
        require(config == {"projectname": "demo-" + target, "compileType": "miniprogram"}, "配置不匹配")
        app = _config(read("app.json"))
        require(template in TITLES and app == {"pages": ["pages/home/index"],
                "window": {"navigationBarTitleText": TITLES[template]}}, "页面配置或路由不符")
        page, = app["pages"]
        paths = ["app.js", "app.json", "project.config.json"]
        paths.extend(page + "." + ext for ext in ("js", "json", markup, style))
        require(sorted(paths) == sorted(archive.namelist()) and archive.testzip() is None, "工程文件不完整")
        require(_config(read(page + ".json")) == {}, "页面配置不符")
        require(read("app.js") == b"App({})\n", "应用入口不符")
        check_page(target, template, (markup, style), app["window"].get("navigationBarTitleText"),
                   read(page + "." + markup), read(page + ".js"))
        stylesheet = read(page + "." + style)
        require(sha256(stylesheet).hexdigest() == STYLE_SHA256.get(color)
                and COLORS[color] in stylesheet.decode(), "样式或配色不符")
        return {name: read(name) for name in paths}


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


class InvalidRecipe(ValueError):
    """The saved fields cannot reproduce their recorded digest."""


def read_version(db, project, revision, head_seal=None):
    row = db.execute("SELECT template,color,seal FROM mini_versions WHERE project=? AND revision=?",
                     (project, revision)).fetchone()
    if not row or row[0] not in TEMPLATES or row[1] not in COLORS:
        raise InvalidRecipe("版本损坏或不存在")
    if row[2] != seal(project, (revision, *row[:2])):
        raise InvalidRecipe("版本摘要不符")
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
    return _append(db, project, expected, template, color)


def recover(db, project, expected, revision):
    """Only repair damaged recipe fields. Never guess a missing or conflicting head."""
    require(type(expected) is int and type(revision) is int and 0 < revision < expected,
            "请选择已保存的历史版本")
    row = db.execute("""SELECT h.revision,h.seal,v.seal FROM mini_heads h
        JOIN mini_versions v ON h.project=v.project AND h.revision=v.revision
        WHERE h.project=? AND h.revision=(SELECT MAX(revision) FROM mini_versions WHERE project=?)""",
        (project, project)).fetchone()
    require(row and row[0] == expected and row[1] == row[2] and type(row[1]) is str
            and re.fullmatch("[0-9a-f]{64}", row[1]), "当前版本指针不可信，停止恢复")
    try:
        current(db, project)
    except InvalidRecipe:
        _, template, color = read_version(db, project, revision)
        return _append(db, project, expected, template, color)
    raise ValueError("当前版本可用，请使用常规恢复")


def _append(db, project, expected, template, color):
    version = (expected + 1, template, color)
    checksum = seal(project, version)
    db.execute("INSERT INTO mini_versions VALUES(?,?,?,?,?)", (project, *version, checksum))
    db.execute("INSERT OR REPLACE INTO mini_heads VALUES(?,?,?)", (project, version[0], checksum))
    return version


def compare(before, after):
    """Compare built-in recipes only, without reading or disclosing project content."""
    result = {}
    for target in TARGETS:
        old = bundle(target, *before[1:])
        new = bundle(target, *after[1:])
        old_hash = validate(old, target, *before[1:])
        new_hash = validate(new, target, *after[1:])
        with ZipFile(BytesIO(old)) as left, ZipFile(BytesIO(new)) as right:
            # validate() requires the exact seven paths for this platform.
            changed = sorted(name for name in left.namelist() if left.read(name) != right.read(name))
        result[target] = dict(changed=changed, before=old_hash, after=new_hash)
    return dict(current=before, proposed=after, targets=result)
