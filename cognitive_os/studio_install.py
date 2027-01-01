"""Explicit local-owner setup of one fixed text model, using the managed engine.

Only accept a previously absent tag and absent model weights. A leftover trial,
a lost transfer acknowledgement or a changed registry never grants a role pin.
"""
from contextlib import closing, contextmanager
from contextvars import ContextVar
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection
import json
import os
import re
import shutil
import time

from . import ollama_adapter, studio_tools
from .official_model_setup import supported
from .studio_profiles import LOCAL_TEXT
from .vault_candidate import plain


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _manifest_files(base, name):
    """Resolve one official manifest plus Ollama's verified 0.40 downgrade anchor.

    On Windows Ollama writes a regular v2 copy, the content-addressed manifest
    blob and a legacy anchor whose last layer references the exact v2 blob.
    An unrelated duplicate, symlink, or divergent anchor still fails closed.
    """
    found = []
    for layout in (("manifests-v2", "ollama.com"), ("manifests", "registry.ollama.ai"),
                   ("manifests", "ollama.com")):
        path = base
        try:
            for part in (*layout, "library", *name.split(":")):
                path = plain(path / part)
        except FileNotFoundError:
            continue
        require(path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= 1 << 20,
                "清单有异常，未批准。")
        found.append((layout, path))
    if not found:
        return None, ()
    if len(found) == 1:
        return found[0][1], ()
    require(len(found) == 2 and found[0][0] == ("manifests-v2", "ollama.com")
            and found[1][0] == ("manifests", "registry.ollama.ai"),
            "同一型号存在不兼容的清单，未批准。")
    primary, anchor = found[0][1], found[1][1]
    raw = primary.read_bytes()
    descriptors(raw, LOCAL_TEXT[name])
    blob = plain(base / "blobs" / ("sha256-" + sha256(raw).hexdigest()))
    require(blob.is_file() and blob.stat().st_nlink == 1 and blob.stat().st_size == len(raw)
            and blob.read_bytes() == raw, "兼容清单未指向已固定的官方摘要。")
    original = ollama_adapter.decode_object(raw)
    legacy = ollama_adapter.decode_object(anchor.read_bytes())
    # Ollama WriteLegacyAnchor copies the original single manifest and appends
    # precisely one descriptor. JSON serialization order may differ.
    reference = dict(mediaType="application/vnd.docker.distribution.manifest.v2+json",
                     digest="sha256:" + sha256(raw).hexdigest(), size=len(raw))
    expected = dict(original, layers=[*original["layers"], reference])
    require(legacy == expected, "旧版兼容清单与官方清单不一致。")
    return primary, (anchor, blob)


def manifest_path(base, name):
    return _manifest_files(base, name)[0]


def registry(name):
    family, tag = name.split(":")
    with closing(HTTPSConnection("registry.ollama.ai", timeout=25)) as conn:
        conn.request("GET", f"/v2/library/{family}/manifests/{tag}",
                     headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
        result = conn.getresponse()
        require(result.status == 200, "无法核对官方清单。")
        raw = result.read(65537)
        ollama_adapter.require_complete(result)
        return raw


def descriptors(raw, preset):
    require(len(raw) <= 65536 and sha256(raw).hexdigest() == preset.digest, "版本已变化，未请求下载。")
    data = ollama_adapter.decode_object(raw)
    items = [data["config"], *data["layers"]]
    require(1 < len(items) <= 64 and all(re.fullmatch("sha256:[0-9a-f]{64}", d["digest"]) and
            type(d["size"]) is int and d["size"] > 0 for d in items) and
            sum(d["size"] for d in items) <= preset.size + (1 << 20) and
            any(d.get("mediaType") == "application/vnd.ollama.image.model" for d in items),
            "清单内容与预计大小不符。")
    return items


# Reporting never changes the installation's authority, manifest checks or outcome.
_reporter = ContextVar("personal_model_reporter", default=None)
_sizes = ContextVar("personal_model_layers", default=None)


@contextmanager
def reporting(callback):
    t = _reporter.set(callback)
    try:
        yield
    finally:
        _reporter.reset(t)


def report(phase, completed=None, total=None):
    callback = _reporter.get()
    if callback:
        try:
            callback(phase, completed, total)
        except Exception:
            # A monitoring failure must not interrupt or replay an installation.
            pass


def pull(name):
    # No URL, endpoint, filename or arbitrary tag can come from a browser.
    require(name in LOCAL_TEXT, "型号未列入许可。")
    with closing(HTTPConnection(ollama_adapter.HOST, ollama_adapter.PORT, timeout=120)) as conn:
        conn.request("POST", "/api/pull", json.dumps({"model": name, "stream": True}),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        deadline = time.monotonic() + 7200
        sizes = _sizes.get() or {}
        counts = {}
        success = False
        while response.status == 200 and time.monotonic() < deadline:
            line = response.readline(65537)
            if not line:
                ollama_adapter.require_complete(response)
                if success:
                    return
                break
            if len(line) > 65536 or not line.endswith(b"\n"):
                break
            if not line.strip():
                continue
            row = ollama_adapter.decode_object(line)
            if success or "error" in row:
                break
            if row.get("status") == "success":
                success = True
                continue
            digest, total, completed = row.get("digest"), row.get("total"), row.get("completed")
            if (ollama_adapter.pulling_layer(row.get("status"), digest)
                    and isinstance(digest,str) and digest in sizes and type(total) is int
                    and total == sizes[digest] and type(completed) is int
                    and 0 <= completed <= total):
                counts[digest] = max(completed,counts.get(digest,0))
                report("downloading",sum(counts.values()),sum(sizes.values()))
            elif row.get("status") in ("verifying sha256 digest","writing manifest","removing any unused layers","removing unused layers"):
                report("engine_verifying")
        raise ValueError("下载情况未确认，未重发。")


def _stamp(path, expected):
    stat = plain(path).stat()
    require(path.is_file() and stat.st_ino and stat.st_nlink == 1 and stat.st_size == expected,
            "文件身份或长度不符。")
    return [os.path.normcase(str(path)),stat.st_dev,stat.st_ino,stat.st_size,
            stat.st_ctime_ns,stat.st_mtime_ns]


def _identity(base, name, raw, items):
    manifest, companions = _manifest_files(base, name)
    require(manifest, "没有唯一的本机清单。")
    stamps = [_stamp(manifest, len(raw))]
    # Preserve old single-manifest fingerprints; bind new compatibility evidence.
    for path in companions:
        stamps.append(_stamp(path, path.stat().st_size))
    for item in items:
        stamps.append(_stamp(base / "blobs" / item["digest"].replace(":", "-"), item["size"]))
    # Store just the combined fingerprint. No paths or file IDs go to the page.
    return sha256(json.dumps(stamps, separators=(",", ":")).encode()).hexdigest()


def verify_files(base, name, raw, items, original=None, *, checkpoint=None):
    report("manifest_check")
    identity = _identity(base, name, raw, items)
    require(original is None or identity == original, "文件身份已变化，不接管替换件。")
    manifest = manifest_path(base, name)
    require(manifest and manifest.read_bytes() == raw, "本机清单未通过核验。")
    total = sum(item["size"] for item in items)
    verified = 0
    report("verifying",0,total)
    for item in items:
        path = plain(base / "blobs" / item["digest"].replace(":", "-"))
        require(path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size == item["size"],
                "文件类型或长度未通过核验。")
        digest = sha256()
        with path.open("rb") as src:
            require(os.path.samestat(os.fstat(src.fileno()), plain(path).stat()), "文件身份已变化。")
            remaining = item["size"]
            while remaining:
                if checkpoint and (item["size"] - remaining) % (128 << 20) == 0:
                    checkpoint()
                chunk = src.read(min(1 << 20, remaining))
                require(chunk, "文件内容不足。")
                digest.update(chunk)
                remaining -= len(chunk)
                # Avoid a database write per chunk; queue reporter coalesces updates.
                if remaining == 0 or (item["size"] - remaining) % (16 << 20) == 0:
                    report("verifying",verified + item["size"] - remaining,total)
            require(not src.read(1), "文件长度已变化。")
        require("sha256:" + digest.hexdigest() == item["digest"], "文件内容未通过核验。")
        verified += item["size"]
    require(_identity(base, name, raw, items) == identity, "核验过程中文件已变化。")
    return identity


def _check_available(db, name):
    # A lost history row does not erase a receipt or grant. Check before
    # asking for a manifest and again in the reservation transaction.
    for table in ("personal_model_receipts", "personal_model_grants"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            require(not db.execute(f"SELECT 1 FROM {table} WHERE name=?", (name,)).fetchone(),
                    "已有安装回执或许可记录，未重复下载。")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_model_install'").fetchone():
        return
    require(not db.execute("SELECT 1 FROM personal_model_install WHERE state NOT IN "
                           "('verified','closed_unapproved') OR state IS NULL").fetchone(),
            "已有安装结果待核对，未开始新的下载。")
    require(not db.execute("SELECT 1 FROM personal_model_install WHERE name=?", (name,)).fetchone(),
            "已有下载记录，未重复提交。")


def _managed_engine(access, name):
    control = access.control
    require(control and supported(control.services.root), "需要原 Windows 托管工作台。")
    service = control.services
    process = service.process
    status = service.status()
    pid = status.get("pid")
    require(status["owned"] is True and type(pid) is int and pid > 0, "没有确认工作室托管的本机引擎。")
    root = plain(service.root / "Resources" / "Models" / "Ollama")
    require(plain(root / "blobs").is_dir(), "模型目录尚未就绪。")
    owner = access.app.policy("text", name)

    def same_owner():
        # A listening port never proves ownership. This also runs just
        # before commit, without consulting the engine or another database.
        now = service.status(probe_port=False)
        require(access.control is control and control.services is service and service.process is process
                and now["owned"] is True and type(now["pid"]) is int and now["pid"] == pid
                and service.root / "Resources" / "Models" / "Ollama" == root
                and access.app.policy("text", name) == owner,
                "引擎或执行许可已变化。")

    def authority():
        same_owner()
        pins = access.pins("personal")
        require(name not in pins and len(pins) < 32, "原模型许可已变化。")
        require(not access.app.gpu_busy(), "工作室尚有运行中或结果未确认的任务。")

    def check(*, recheck_owner=False):
        authority()
        require(not studio_tools.resident(), "当前仍有模型驻留，未抢占。")
        if recheck_owner:
            # The residency response may arrive after a manager restart.
            authority()

    def confirm_grant(identity, *, committing=False):
        try:
            if committing:
                check_current_files(access, name, identity)
                same_owner()
            else:
                check(recheck_owner=True)
        except Exception:
            raise studio_tools.GrantNotIssued(
                "未能核实原引擎、执行许可或文件。本次未授权，请核对原安装记录，勿重复下载。") from None

    return root, check, confirm_grant


def _verified_install(name, root, raw, items, check, original=None):
    identity = verify_files(root, name, raw, items, original)
    check()
    report("model_check")
    info = studio_tools.describe("text", name)
    check()
    require(info["name"] == name and info["digest"].removeprefix("sha256:") == LOCAL_TEXT[name].digest,
            "型号或摘要不匹配。")
    require(_identity(root, name, raw, items) == identity, "核验过程中文件已变化。")
    return info["digest"], identity


def _local_manifest(root, name):
    path = manifest_path(root, name)
    require(path, "未找到原安装清单。")
    with path.open("rb") as src:
        raw = src.read(65537)
    return raw, descriptors(raw, LOCAL_TEXT[name])


def check_current_files(access, name, original):
    """Bounded check at commit and use. Full weight hashing is for explicit setup only."""
    try:
        service = access.control.services
        require(supported(service.root) and service.status(probe_port=False)["owned"], "未确认原受管引擎。")
        root = plain(service.root / "Resources" / "Models" / "Ollama")
        raw,items = _local_manifest(root, name)
        require(_identity(root, name, raw, items) == original, "文件身份变化。")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("不能确认原引擎或模型文件。请核对原安装记录。") from None


def recheck_install(access, name, original, for_grant=False):
    """Verify an original, completed install. No pull, activation or external request."""
    root, check, confirm_grant = _managed_engine(access, name)
    check()
    raw,items = _local_manifest(root, name)
    result = _verified_install(name, root, raw, items, check, original)
    return (*result, confirm_grant) if for_grant else result


def recover_install(access, name):
    """Owner-confirmed original queue reservation only; no new pull or inference.

    The caller must validate the exact durable queue and installation records.
    This independently checks all pinned bytes and returns the same commit guard
    as a fresh install. An unrecorded existing model remains ineligible.
    """
    root, check, confirm_grant = _managed_engine(access, name)
    check()
    report("manifest_check")
    raw, items = _local_manifest(root, name)
    result = _verified_install(name, root, raw, items, check)
    report("authorizing")
    return (*result, confirm_grant)


def _require_empty_target(root, name, items):
    """Check the exact requested destinations, never enumerate or read other files."""
    require(manifest_path(plain(root), name) is None, "存在同名模型，本次不接管、不覆盖。")
    blobs = plain(root / "blobs")
    require(blobs.is_dir(), "模型目录尚未就绪。")
    weights = {item["digest"].replace(":", "-") for item in items
               if item.get("mediaType") == "application/vnd.ollama.image.model"}
    for digest in weights:
        try:(blobs / digest).lstat()
        except FileNotFoundError:continue
        raise ValueError("本机仍有相同权重，不接管试装文件。")
    # A fresh admission is not permission to resume unknown trial fragments.
    # Enumerate only names; config/template layers can legitimately be shared.
    prefixes=tuple(digest+"-partial" for digest in weights)
    with os.scandir(blobs) as entries:
        require(not any(entry.name==prefix or entry.name.startswith(prefix+"-")
                        for entry in entries for prefix in prefixes),
                "本机仍有该型号的下载残留，未开始新的下载。")


def clean_retry_target(access,name,pin):
    """Read-only proof for an explicitly closed, externally cleaned attempt.

    No file deletion, model adoption, grant, new pull, or fallback to a shared
    path. Return a recheck callable for the same exact root and pinned manifest.
    """
    preset=LOCAL_TEXT.get(name)
    require(preset is not None and pin==preset.digest and access.control is not None and
            supported(access.control.services.root),"需要原 Windows 托管工作台和固定版本。")
    services=access.control.services
    root=plain(services.root/"Resources"/"Models"/"Ollama")
    engine=access._install_engine_state();initial=services.status();process=services.process
    require(engine in ('stopped','managed'),"原引擎状态未核实。")
    raw=registry(name);items=descriptors(raw,preset)
    def verify(*, probe_engine=True):
        require(access.control is not None and access.control.services is services and
                plain(services.root/"Resources"/"Models"/"Ollama")==root,"原模型目录已变化。")
        def same_engine():
            current=services.status(probe_port=probe_engine)
            require(services.process is process,"原引擎状态已变化。")
            if engine=='stopped':
                require(current.get('owned') is False and current.get('pid') is None and
                        (not probe_engine or current.get('port_busy') is False),"原引擎状态已变化。")
            else:
                require(current.get('owned') is True and type(current.get('pid')) is int and current['pid']>0 and
                        current['pid']==initial.get('pid'),"原引擎状态已变化。")
        same_engine()
        if probe_engine and engine=='managed':
            require(not studio_tools.resident() and ollama_adapter.install_check(ollama_adapter.request_json('/api/tags'),name,pin)=='absent',
                    "原型号目录或驻留状态未核实。")
            same_engine()
        # The caller holds the local action lock. No socket probe while
        # holding the install ledger write transaction.
        _require_empty_target(root,name,items)
        # v0.40 keeps the raw manifest as a content-addressed object as well.
        # An orphan from the exact failed attempt is not proof of a clean reset.
        try:(root/"blobs"/("sha256-"+pin)).lstat()
        except FileNotFoundError:pass
        else:raise ValueError("原清单摘要文件仍存在，未重新排队。")
    verify()
    return verify


def fresh_install(access, name, for_grant=False):
    preset = LOCAL_TEXT[name]
    with access.db() as db:
        db.execute("BEGIN")
        _check_available(db, name)
    root, check, confirm_grant = _managed_engine(access, name)

    def absent():
        data = ollama_adapter.request_json("/api/tags")
        verdict = ollama_adapter.install_check(data, name, preset.digest)
        require(verdict in ("absent", "name", "alias"), "模型目录不完整，暂缓下载。")
        require(verdict != "name" and manifest_path(root, name) is None,
                "存在同名模型，本次不接管、不覆盖。")
        require(verdict == "absent", "目录中已有同一版本的其他名称，不重复下载或接管。")

    def space():
        require(shutil.disk_usage(root).free >= preset.size + (3 << 30), "模型盘空间不足。")

    check()
    absent()
    space()
    raw = registry(name)
    items = descriptors(raw, preset)
    _require_empty_target(root, name, items)
    check()
    absent()
    check()
    with access.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS personal_model_install(name TEXT PRIMARY KEY, state TEXT NOT NULL)")
        _check_available(db, name)
        # An engine can materialize weights without publishing a tag. Repeat
        # the bounded local check after the last probe and database wait.
        # This transaction serializes Studio reservations, not external writers.
        _require_empty_target(root, name, items)
        db.execute("INSERT INTO personal_model_install VALUES(?, 'unconfirmed')", (name,))
    # Even the reservation commit may have waited for a concurrent reader.
    # Do not rebind to a replacement process. No SQL lock spans an engine
    # probe. Only this pre-pull block can certify that no pull was requested.
    engine = reason = "无法确认原引擎、执行许可或空闲状态"
    try:
        from .remote_access import installation_records, installation_states
        check()
        reason = "无法确认本机目录中没有同名或同版本模型"
        absent()
        reason = "无法确认模型盘剩余空间充足"
        space()
        reason = "安装登记或许可记录已变化"
        with access.db() as db:
            db.execute("BEGIN")
            states = installation_states(db, installation_records(db))
            pending = {key: state for key, state in states.items() if state in ("unconfirmed", "incomplete_pending")}
            require(pending == {name: "unconfirmed"}, reason)
        reason = engine
        require(access.control.runtime.shared_hold() == "model_install_pending", reason)
        check(recheck_owner=True)
        reason = "无法核实安装位置"
        _require_empty_target(root, name, items)
    except Exception:
        raise studio_tools.InstallNotStarted("登记后" + reason + "。本次未请求下载，未授权。请核对安装记录。") from None
    try:
        sizes = {item["digest"]:item["size"] for item in items}
        report("downloading",0,sum(sizes.values()))
        token = _sizes.set(sizes)
        try:
            pull(name)
            report("download_complete",sum(sizes.values()),sum(sizes.values()))
        finally:
            _sizes.reset(token)
        check()
        result = _verified_install(name, root, raw, items, check)
        report("authorizing")
        return (*result, confirm_grant) if for_grant else result
    except Exception:
        raise ValueError("下载或核对结果未确认。未批准、未重发，已保留下载记录。") from None
