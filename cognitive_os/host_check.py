"""Owner-only, fixed local diagnostic. No mailbox, device or instance lookup."""
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FAILURES = ("load", "workspace", "register", "handoff", "reopen", "cleanup")


# These scripts are reviewed together with the pages below. A prior
# recovery script can export most of the same API yet lack a grant check.
# Each candidate carries its own list. Refresh after browser verification,
# using LF line endings so a Windows checkout works too. This checks pairing,
# never authenticity (the signed release still covers the original bytes).
_STUDIO_SCRIPTS = {
    "performance.js": "795f704c593459d5b8a8f57e92fa33ce3453e6c06bd5fdaba220e1e842609276",
    "remote_recovery.js": "278f66b339f4607383651487c4e47d4d2b3a1d4535c95e375af56fcd1e785146",
    "remote_tools.js": "30f8db3f3a99b79d48063a3a25efdad96a3a2cc81884ceeeaf7114629a980f7f",
    "studio.js": "b6cd8026306f86efdec58af8321821e2dd93a41b8942c5fbd311a9989e985582",
    "remote_vault.js": "18a0f43e02d767602172e1a01baa3ca58557fefd279bbe41a086f288e12b2880",
}


def _page_ready(markup, scripts, metadata, controls, required):
    from html.parser import HTMLParser

    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.controls = {}
            self.scripts = []
            self.closed_scripts = 0
            self.metadata = []
            self.layout = []
            self.kinds = {}
            self.workspaces = 0
            self.styles = []

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if len(values) != len(attrs) or tag in ("template", "base", "noscript"):
                raise ValueError("ambiguous page")
            if tag in ("head", "main"):
                self.layout.append(tag)
            if tag == "link" and values.get("rel") == "stylesheet":
                self.styles.append(values.get("href"))
            if "workspace" in (values.get("class") or "").split():
                self.workspaces += 1
            if "data-kind" in values:
                kind = values["data-kind"]
                if kind in self.kinds or self.scripts:
                    raise ValueError("ambiguous or late tool")
                self.kinds[kind] = tag
            if tag == "meta" and values.get("name") in ("remote-role", "remote-csrf"):
                if self.layout != ["head"]:
                    raise ValueError("misplaced session metadata")
                self.metadata.append((values["name"], values.get("content")))
            if tag == "script":
                if self.layout != ["head", "/head", "main", "/main"]:
                    raise ValueError("script before page")
                self.scripts.append(attrs)
            if "id" in values:
                key = values["id"]
                if not key or key in self.controls or self.scripts or key in ("miniCenter", "recovery"):
                    raise ValueError("ambiguous or late control")
                self.controls[key] = tag

        def handle_endtag(self, tag):
            if tag in ("head", "main"):
                self.layout.append("/" + tag)
            if tag == "script":
                self.closed_scripts += 1

        def handle_startendtag(self, tag, attrs):
            if tag in ("head", "main", "script"):
                raise ValueError("missing closing tag")
            super().handle_startendtag(tag, attrs)

    page = Page()
    page.feed(markup)
    page.close()
    if scripts[-1] == "/studio.js":
        kinds = ("text", "comfy", "video", "report", "load", "unload", "import")
        if page.workspaces != 1 or any(page.kinds.get(k) != "button" for k in kinds):
            return False
        styles = ["/studio.css"]
    else:
        styles = ["/studio.css", "/remote.css"]
    return (page.layout == ["head", "/head", "main", "/main"] and
            page.styles == styles and
            page.scripts == [[("src", path)] for path in scripts] and page.closed_scripts == len(scripts) and
            page.metadata == metadata and required <= page.controls.keys() and
            all(page.controls.get(k) == tag for k, tag in controls.items()))


def _source_text(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            getattr(info, "st_file_attributes", 0) & 0x400 or
            not 0 < info.st_size <= 8 << 20 or path.resolve(strict=True) != path):
        raise ValueError("invalid packaged component")
    raw = path.read_bytes().decode("utf-8")
    if not raw.strip():
        raise ValueError("empty packaged component")
    return raw


def _butler_entry_ready(folder):
    """Check the optional foreground console without importing or starting it."""
    import ast

    package = folder / "butler"
    try:
        info = package.lstat()
    except FileNotFoundError:
        # Standalone builds need not include Butler. A signed predecessor
        # which has it is protected separately by the supervisor.
        return True
    if (not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or package.resolve(strict=True) != package):
        return False

    # Only unconditional local imports belong here. Optional qualification
    # commands, their SDKs and their adapters stay outside the health probe.
    required = {
        "__init__": set(),
        "__main__": {"main", "command", "smoke"},
        "owner": {"create", "session", "uid"},
        "contract": {"valid"},
        "transport": {"serve", "exchange", "unique"},
        "report_evidence": {"write", "inspect"},
        "archive_evidence": {"inspect"},
        "lesson_evidence": {"inspect_owner"},
        "migration": {"plan", "repropose"},
    }
    exports = {}
    imports = {}
    for module, functions in required.items():
        path = package / (module + ".py")
        tree = ast.parse(_source_text(path), filename=path.name)
        # Parsing alone accepts invalid module-level constructs such as
        # a stray return. Compile for this interpreter but never execute.
        compile(tree, path.name, "exec", dont_inherit=True)
        names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        if not functions <= names:
            return False
        for node in tree.body:
            if isinstance(node, ast.Assign):
                names.update(t.id for t in node.targets if isinstance(t, ast.Name))
            elif isinstance(node, ast.ImportFrom):
                names.update(alias.asname or alias.name for alias in node.names)
                if node.level == 1:
                    imports.setdefault(node.module, set()).update(alias.name for alias in node.names)
        exports[module] = names
    # A removed import or lost alias can leave a submenu broken even when
    # the supplying file and its original functions are still present.
    commands = {"create", "session", "uid", "require", "serve", "exchange", "write_report",
                "inspect_report", "inspect_archive", "inspect_lesson", "migration_plan", "repropose"}
    return (commands <= exports["__main__"] and
            all(module in exports and names <= exports[module] for module, names in imports.items()))


# Fixed first-party files only. A reduced kit can omit an entire feature.
# Follow its actual local imports (including lazy ones) if it is present.
# Never import a reader, probe the model cache or run a parser during preflight.
_READING_API = {
    "file_cli": {"ingest", "search", "ocr", "withdraw"},
    "file_memory": {"preview", "remember", "revoke", "recall"},
    "file_parsers": {"extract", "worker_extract", "main"},
    "file_workflow": {"review_evidence", "advance", "decide"},
    "file_retrieval": {"snapshot", "resolve", "checked_bytes", "matches"},
    "file_stream": {"search"},
    "file_ocr": {"worker_extract", "read"},
    "independent_ocr": {"worker_extract", "compare", "read"},
    "file_semantic": {"rank"},
    "knowledge_hybrid": {"search"},
    "knowledge_index": {"initialize", "add", "search", "signature", "prune"},
    "knowledge_vector": {"initialize", "add", "rank", "prune"},
    "research_agent": {"create", "advance", "evidence", "decide", "cancel"},
    "ocr_worker": {"render_pdf", "_appcontainer_readonly", "run", "main"},
    "independent_ocr_worker": {"region_ok", "recognize", "main"},
    "worker_transport": {"run_worker"},
    "worker_limits": {"apply_windows_job", "apply_worker_limits"},
    "linux_worker_policy": {"apply_linux_policy"},
    "vault_history": {"verify"},
}

# These adjacent scripts are launched by path or loaded with run_path.
# They do not necessarily appear in Python import declarations.
_READING_SCRIPTS = {
    "file_parsers": {"worker_limits.py", "ocr_worker.py"},
    "file_ocr": {"ocr_worker.py"},
    "independent_ocr": {"independent_ocr_worker.py"},
    "independent_ocr_worker": {"ocr_worker.py", "worker_limits.py"},
    "ocr_worker": {"worker_limits.py"},
    "worker_limits": {"linux_worker_policy.py"},
}


def _reading_entries_ready(folder):
    import ast

    exports = {}
    imports = []
    # Shared web dependencies have their own runtime checks. Only inspect
    # their public declarations here, not their transitive dependencies.
    shared = {"knowledge", "vault_candidate"}
    for module in _READING_API.keys() | shared:
        path = folder / (module + ".py")
        try:
            source = _source_text(path)
        except FileNotFoundError:
            if module in shared or path.is_symlink():
                return False
            continue
        tree = ast.parse(source, filename=path.name)
        compile(tree, path.name, "exec", dont_inherit=True)
        functions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        if not _READING_API.get(module, set()) <= functions:
            return False
        names = functions | {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                names.update(t.id for t in node.targets if isinstance(t, ast.Name))
            elif isinstance(node, ast.ImportFrom) and node.level == 1:
                # independent_ocr uses the limits re-exported by file_ocr.
                names.update(item.asname or item.name for item in node.names)
        exports[module] = names
        if module in shared:
            continue
        scripts = set()
        aliases = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                if node.level != 1:
                    return False
                for item in node.names:
                    if node.module:
                        imports.append((node.module, item.name))
                    else:
                        aliases[item.asname or item.name] = item.name
                        imports.append((item.name, None))
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "with_name" and len(node.args) == 1
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str) and node.args[0].value.endswith(".py")):
                scripts.add(node.args[0].value)
        if scripts != _READING_SCRIPTS.get(module, set()):
            return False
        imports.extend((name[:-3], None) for name in scripts)
        # Both layers use the name 'semantic', but one needs the embedding
        # implementation and the other the vector index. Keep both distinct
        # from exact search even if a renamed import leaves its file present.
        if module in ("knowledge_hybrid", "knowledge_vector"):
            semantic = "knowledge_vector" if module == "knowledge_hybrid" else "file_semantic"
            if aliases.get("lexical") != "knowledge_index" or aliases.get("semantic") != semantic:
                return False
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id in aliases):
                imports.append((aliases[node.value.id], node.attr))
    return all(target in exports and (symbol is None or symbol in exports[target])
               for target, symbol in imports)


def studio_web_ready(core):
    """Check this generation's packaged entries without a model, account or listener."""
    from hashlib import sha256
    import re
    from .ship_update import STUDIO_WEB

    pages = {
        "studio.html": ("/studio.js", dict(
            personalModels="button", model="select", input="textarea", submit="button",
            managePersonal="button", reloadModels="button", modelAbilities="small",
            choiceGuide="small", reviewChoices="button",
            source="input", license="input", chatLink="a", vaultLink="a", labLink="a", controlLink="a",
            localRecovery="section", returnGate="section", returnCheck="button", returnState="p",
            assetSource="input", assetLicense="input", assetCommit="button",
            assetRows="div", assetHistory="details", remoteAssetFile="input",
            remoteAssetSha="input", remoteAssetSource="input", remoteAssetLicense="input",
            remoteAssetStart="button", remoteAssetRefresh="button", remoteAssetPending="div")),
        "remote_tools.html": ("/remote-tools.js", dict(
            model="select", prompt="textarea", text="button", turns="div", memoryReview="div", choiceGuide="small",
            reloadModels="button", checkModel="button", modelAbilities="small",
            source="input", license="input", checkReply="button", recoverQuestion="button",
            checkRelease="button", stage="button", releaseTarget="input",
            contextNotice="p", follow="input", forget="button",
            historyQuery="input", historyNewer="button", historyOlder="button", historyCount="small")),
        "remote_vault.html": ("/remote-vault.js", dict(upload="input", search="button")),
        "performance.html": ("/performance.js", dict(performanceRange="select", performanceStatus="p", performanceEnergy="div",
            performanceCurrent="div", performanceCharts="div", performanceTasks="div", performanceActive="div")),
    }
    try:
        from .remote_access import _page_html
        folder = core / "cognitive_os"
        if (folder.resolve(strict=True) != folder or not _butler_entry_ready(folder)
                or not _reading_entries_ready(folder)):
            return False
        assets = {}
        for name in STUDIO_WEB:
            raw = _source_text(folder / name)
            if name in pages or name in _STUDIO_SCRIPTS:
                assets[name] = raw
        for name, digest in _STUDIO_SCRIPTS.items():
            if sha256(assets[name].replace("\r\n", "\n").encode()).hexdigest() != digest:
                return False
        metadata = [("remote-csrf", "probe"), ("remote-role", "personal")]
        for name, (script, controls) in pages.items():
            raw = assets[name]
            code = assets[name.replace(".html", ".js")]
            # All three scripts use $(id). The mini center creates its own
            # section dynamically. Check literal lookups before any filtering.
            required = set(re.findall(r"""\$\(["']([\w-]+)["']\)""", code))
            if name == "studio.html":
                required.discard("miniCenter")
            if (raw.count("<head>") != 1 or "<script " not in raw or
                    not _page_ready(raw, [script], [], controls, required)):
                return False
            scripts = [script] if name in ("remote_vault.html", "performance.html") else ["/remote-recovery.js", script]
            remote = _page_html(name, raw.encode(), "probe", "personal").decode()
            if not _page_ready(remote, scripts, metadata, controls, required):
                return False
        return True
    except (ImportError, KeyError, OSError, RuntimeError, SyntaxError, TypeError, ValueError):
        return False


def _model_form(html, action, options):
    """Read the actual controls, not text or snippets inside a script."""
    from html.parser import HTMLParser

    class Form(HTMLParser):
        def __init__(self):
            super().__init__()
            self.inside = False
            self.forms = []
            self.fields = []
            self.select = None
            self.choices = {}

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            name = values.get("name")
            if tag == "form":
                self.inside = True
                self.forms.append((values.get("method"), values.get("action")))
            elif self.inside and "disabled" not in values:
                if tag == "select":
                    self.select = name
                    if name in self.choices:
                        raise ValueError("duplicate model control")
                    self.choices[name] = []
                elif tag == "option" and self.select:
                    self.choices[self.select].append(values.get("value"))
                elif tag in ("input", "button", "textarea"):
                    self.fields.append((tag, name, values.get("value")))

        def handle_endtag(self, tag):
            if tag == "select":
                self.select = None
            elif tag == "form":
                self.inside = False

    page = Form()
    page.feed(html)
    page.close()
    return (not page.inside and page.forms == [("post", "/actions")] and
            page.choices == options and ("input", "token", "probe") in page.fields and
            [f for f in page.fields if f[1] == "submission"] == [("input", "submission", "c"*32)] and
            ("button", "action", action) in page.fields and
            (action != "chat_run" or ("textarea", "prompt", None) in page.fields))


def _worker_imports(folder, tmp):
    # The historical queue starts these files as scripts. Exercise the flat
    # imports without entering either __main__ or executing a queued job.
    code = """import sys
sys.path.insert(0, sys.argv[1])
import chat_page, ollama_adapter, model_router, studio_profiles
if (not callable(chat_page.run_request) or not callable(ollama_adapter.run_model_test)
        or chat_page.choose_text_model is not model_router.choose_text_model
        or chat_page.generate_text is not ollama_adapter.generate_text
        or model_router.legacy_models is not studio_profiles.legacy_models
        or ollama_adapter.legacy_models is not studio_profiles.legacy_models):
    sys.exit(1)
print('WORKER_IMPORTS_OK')
"""
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), tmp))
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", code, str(folder)],
                          cwd=tmp, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    return (proc.returncode == 0 and not proc.stderr and
            proc.stdout in (b"WORKER_IMPORTS_OK\n", b"WORKER_IMPORTS_OK\r\n"))


def _asset_contract(archive, uploads):
    """Exercise receipt identity and the cold index only, without opening any files."""
    from contextlib import closing

    ident, digest = "a" * 32, "b" * 64
    terms = dict(source="fixture", license="fixture-only")
    row = dict(role="personal", id=ident, source=f"remote-personal:{ident} · fixture",
               license=terms["license"])
    if (uploads.provenance(row) != terms or uploads.provenance(dict(row, role="test")) != {}
            or uploads.provenance(dict(row, license=" ")) != {}):
        return False

    with closing(sqlite3.connect(":memory:")) as assets, closing(sqlite3.connect(":memory:")) as studio:
        try:
            assets.execute("CREATE TABLE assets(id,sha,size,trash,name,source,license,format,note,created)")
            assets.execute("INSERT INTO assets VALUES(?,?,3,0,'sample',?,?,'GGUF','Ollama','fixture')",
                           (ident, digest, row["source"], row["license"]))
            studio.execute("CREATE TABLE tasks(state,spec)")
            studio.execute("INSERT INTO tasks VALUES('queued',?)",
                           (json.dumps(dict(kind="import", asset=ident, pin=digest)),))
            key = archive.MODEL_DIR + "/" + digest
            counts = archive._model_counts(assets, {key: [3, digest]}, studio)
            if counts.get("model_assets") != dict(status="matched", references=1, copies=1,
                                                   in_trash=0, held_copies=0, execution_authority=False):
                return False
            for asset, actual, reason in ((ident, "c"*64, "model_copy_mismatch"),
                                          ("d"*32, digest, "model_reference_changed")):
                studio.execute("UPDATE tasks SET spec=?",
                               (json.dumps(dict(kind="import", asset=asset, pin=digest)),))
                try:
                    archive._model_counts(assets, {key: [3, actual]}, studio)
                except archive.StudioUnavailable as exc:
                    if exc.reason != reason:
                        return False
                else:
                    return False
            return True
        except sqlite3.Error:
            return False


def _receipt_contract(config, dashboard, adapter):
    """Exercise completed, synthetic receipts only inside the probe's own temp directory."""
    from contextlib import closing
    from html.parser import HTMLParser

    class Links(HTMLParser):
        def __init__(self, html):
            super().__init__()
            self.targets = []
            self.selected = []
            self.focused = False
            self.content = []
            self.in_record = False
            self.has_form = False
            self.feed(html)
            self.close()

        def handle_starttag(self, tag, attrs):
            if tag in ("pre", "code"):
                self.in_record = True
            if tag == "li":
                self.focused = dict(attrs).get("id") == "selected"
            if tag == "a":
                self.targets.append(dict(attrs).get("href"))
                if self.focused:
                    self.selected.append(self.targets[-1])
            if tag == "form":
                self.has_form = True

        def handle_endtag(self, tag):
            if tag == "li":
                self.focused = False
            if tag in ("pre", "code"):
                self.in_record = False

        def handle_data(self, data):
            if self.in_record:
                self.content.append(data)

    def put(path, data):
        with path.open("x", encoding="utf-8") as out:
            json.dump(data, out)

    # Do not submit work, initialize a live instance or consult an engine.
    with config.open("x", encoding="utf-8") as out:
        out.write("schema_version = 1\n")
    queue = dashboard.JobQueue(config)
    chat, lab, other_chat, other_lab = (c * 32 for c in "abcd")
    damaged_lab = "e" * 32
    model, pin = "fixture:old", "f" * 64
    def argv(key):
        return json.dumps(["fixture", "fixture", model, "text", "--catalog=" + pin, "--job=" + key])

    with closing(queue.connect()) as db, db:
        db.executemany("INSERT INTO jobs(id, project, argv, created_at, state, exit_code) "
                       "VALUES(?,?,?,'same','succeeded',0)",
                       [(chat, "llm_chat", "[]"), (lab, "llm_sample", argv(lab)),
                        (other_chat, "llm_chat", "[]"), (other_lab, "llm_sample", argv(other_lab)),
                        (damaged_lab, "llm_sample", argv(damaged_lab))])
    jobs = queue.jobs()
    for path, cursor, wrong_cursor, key, link in (
            ("/chat", other_chat, other_lab, chat, "/chat/" + chat),
            ("/model-lab", other_lab, other_chat, lab, "/model-lab?job=" + lab + "#selected")):
        page = Links(dashboard._receipt_history(config, queue, path, "older=" + cursor))
        newer = Links(dashboard._receipt_history(config, queue, path, "newer=" + key))
        if (page.has_form or newer.has_form or link not in page.targets
                or path + "?newer=" + key not in page.targets
                or link.replace(key, cursor) not in newer.targets or link in newer.targets):
            return False
        try:
            dashboard._receipt_history(config, queue, path, "older=" + wrong_cursor)
        except ValueError:
            pass
        else:
            return False

    # A historic dialogue has no engine attestation. A current lab report
    # must match the complete job, including the version in its arguments.
    chat_dir = config.parent / "projects/llm_chat"
    lab_dir = config.parent / "projects/llm_sample"
    if dashboard.workspace(config) != chat_dir or dashboard.result_folder(config) != lab_dir:
        return False
    chat_dir.mkdir(parents=True)
    lab_dir.mkdir(parents=True)
    prompt, answer = "fixture-question", "fixture-answer"
    for key in (chat, other_chat):
        put(chat_dir / f"request-{key}.json", dict(model=model, prompt=prompt))
        put(chat_dir / f"answer-{key}.json", dict(model=model, response=answer,
                                                 prompt=prompt if key == chat else "different"))
    # Frozen with the preceding writer, including Unicode and a line break.
    # Having a candidate generate all its own fixtures masks format drift.
    report = dict(model=model, reported_model=model, lab_job=lab, catalog_digest=pin, kind="text",
                  prompt=prompt, response="合成回答\n第二行", settings=dict(prompt=prompt, model=model),
                  report_sha256="ed1987b00903be8a0e8d8dcf05d10f3b10c1b6183cbf9f9e1ad7f27b5cdfa11d")
    good, wrong = (f"sample-{key}.json" for key in (lab, other_lab))
    put(lab_dir / good, report)
    # Internally consistent, including its own ID, but from a different
    # catalogue version. A reader that skips the queue check would accept it.
    mismatch = dict(report, lab_job=other_lab, catalog_digest="e" * 64)
    mismatch["report_sha256"] = adapter.report_digest(mismatch)
    put(lab_dir / wrong, mismatch)
    # This ID and catalogue match the queue. Only the answer has changed
    # since its original digest was recorded for this particular job.
    damaged = f"sample-{damaged_lab}.json"
    put(lab_dir / damaged, dict(report, lab_job=damaged_lab, response="合成回答\n改动",
                                report_sha256="e3d5f6996e10148cc69fc920906cf1641f894ac020467a05fcab0558b33356fc"))
    offline = dict(api="unavailable", installed=[])
    menu = dict(api="ready", installed=[dict(name="fixture:latest", digest=pin)])
    past = Links(dashboard.render_chat(config, offline, "probe", jobs, chat))
    held = Links(dashboard.render_chat(config, menu, "probe", jobs, other_chat))
    if (answer not in past.content or prompt not in past.content or prompt in held.content
            or answer in held.content or other_chat not in held.content or held.has_form):
        return False
    current = Links(dashboard.render_lab(config, offline, "probe", jobs, selected=lab, queue=queue))
    if ("/model-results/" + good not in current.selected
            or json.loads(dashboard.read_result(config, good, queue)) != report):
        return False
    for key, name in ((other_lab, wrong), (damaged_lab, damaged)):
        held = Links(dashboard.render_lab(config, menu, "probe", jobs, selected=key, queue=queue))
        if (held.has_form or "/model-results/" + name in held.targets
                or any(url and url.startswith("/model-results/") for url in held.selected)):
            return False
        try:
            dashboard.read_result(config, name, queue)
        except ValueError:
            continue
        return False
    return queue.jobs() == jobs


def legacy_controls_ready(core, *, propagate_timeout=False):
    """Run inside the candidate only, with a disposable, model-free catalog."""
    try:
        if core != ROOT:
            return False
        from inspect import signature
        import check_instance
        from . import (chat_page, cli, dashboard, dashboard_actions, demand_runtime, hub_review,
                       existing_ship, remote_tunnel, ship_handoff, ship_update, signed_feed,
                       instance_archive, knowledge, model_assets, model_cleanup, model_lab, model_router,
                       ollama_adapter, owner_control, queue, remote_access, remote_assets,
                       services, studio, studio_comfy, studio_image_setup, studio_import, studio_install,
                       studio_launch, studio_profiles, studio_server, studio_tools, studio_xl)
        folder = core / "cognitive_os"
        for module in (check_instance, chat_page, cli, dashboard, dashboard_actions, demand_runtime,
                       existing_ship, remote_tunnel, ship_handoff, ship_update, signed_feed,
                       hub_review, instance_archive, knowledge, model_cleanup, model_lab, model_router,
                       ollama_adapter, queue, remote_access, remote_assets,
                       owner_control, studio_profiles, services, studio, studio_launch, studio_server,
                       studio_tools, studio_import, studio_install, model_assets, studio_image_setup, studio_comfy, studio_xl):
            expected = core.joinpath(*module.__name__.split(".")).with_suffix(".py")
            if Path(module.__file__).resolve(strict=True) != expected:
                return False
        for binding, original in (
                (ship_handoff.ReleaseStore, ship_update.ReleaseStore),
                (ship_handoff._supervise, ship_update._supervise),
                (ship_handoff.supervisor_lease, ship_update.supervisor_lease),
                (dashboard.JobQueue, queue.JobQueue),
                (dashboard.result_folder, model_lab.result_folder),
                (dashboard.workspace, chat_page.workspace),
                (dashboard.ServiceManager, services.ServiceManager),
                (demand_runtime.port_open, services.port_open),
                (studio_launch.services.port_open, services.port_open),
                (studio_server.Assets, model_assets.Assets),
                (remote_assets.stamp, model_assets.stamp),
                (instance_archive.check_instance, check_instance.check_instance),
                (studio.studio_import.install, studio_import.install),
                (studio.studio_import.install_task, studio_import.install_task),
                (studio_image_setup.port_open, services.port_open),
                (studio_image_setup.comfy.verify, studio_comfy.verify),
                (studio_tools.comfy.generate, studio_comfy.generate),
                (studio_server.xl.release, studio_xl.release),
                (model_assets.xl.deploy, studio_xl.deploy),
                (model_assets.xl.detach, studio_xl.detach),
                (dashboard.check_instance, check_instance.check_instance),
                (dashboard.render_chat, chat_page.render_chat), (dashboard.render_lab, model_lab.render_lab),
                (dashboard.named_choices, chat_page.named_choices),
                (model_lab.named_choices, chat_page.named_choices),
                (dashboard.read_result, model_lab.read_result),
                (chat_page.legacy_models, studio_profiles.legacy_models),
                (dashboard.enqueue_chat, dashboard_actions.enqueue_chat),
                (dashboard_actions.read_policy, owner_control.read_policy),
                (chat_page.read_policy, owner_control.read_policy),
                (chat_page.current_policy, owner_control.current_policy),
                (chat_page.generate_text, ollama_adapter.generate_text),
                (dashboard.enqueue_model_test, dashboard_actions.enqueue_model_test),
                (cli._review_handler("hub-review"), hub_review.draft_review),
                (cli._review_handler("knowledge"), knowledge.knowledge),
                (hub_review.knowledge, knowledge.knowledge), (hub_review.ranked_hubs, owner_control.ranked_hubs),
                (hub_review.generate_text, ollama_adapter.generate_text),
                (hub_review.model_details, ollama_adapter.model_details),
                (hub_review.read_policy, owner_control.read_policy),
                (chat_page.choose_text_model, model_router.choose_text_model),
                (model_router.legacy_models, studio_profiles.legacy_models),
                (hub_review.legacy_models, studio_profiles.legacy_models)):
            if binding is not original or not callable(binding):
                return False
        # Some original entry points are only reached after a local click
        # or via a Windows launcher. Check their call shapes without calling
        # setup, starting a service, picking a file or contacting a model.
        for entry, count in (
                (hub_review.draft_review, 2), (knowledge.knowledge, 3),
                (existing_ship.inspect_instance, 1), (ship_handoff.selection_metadata, 1),
                (ship_handoff.inspect, 1), (remote_tunnel.verify_trial_transport, 1),
                (signed_feed.SignedFeed.poll, 2), (ship_update.ReleaseStore.status, 1),
                (studio_server.main, 0), (studio_launch.prepare, 1),
                (services.ServiceManager.status, 1), (services.ServiceManager.start, 1),
                (services.ServiceManager.stop, 1), (studio_image_setup.main, 0),
                (studio_image_setup.install, 1), (studio_import.choose, 0),
                (studio_import.install, 2), (studio_import.install, 3),
                (studio_import.install_task, 4), (studio_import.checked_weight, 3),
                (studio_import.check_current, 4), (studio.Studio.import_receipt, 3),
                (studio.Studio.review_imports, 3), (studio.Studio._check_import_receipt, 2),
                (remote_access.RemoteAccess.import_grant, 3), (remote_access.RemoteAccess.check_import_grant, 2),
                (remote_access.import_permission, 4), (remote_access.import_versions, 1),
                (studio._chat_receipts, 1), (studio._check_chat, 2),
                (studio_install.manifest_path, 2), (studio_install._identity, 4),
                (remote_assets.RemoteAssets.dispatch, 4), (remote_assets.RemoteAssets.sync, 3),
                (remote_assets.RemoteAssets.prepare_intake, 4), (remote_assets.RemoteAssets.registered_copy, 3),
                (instance_archive.compare_studio, 3), (model_assets.Assets.gguf_hold, 3),
                (model_assets.Assets.gguf, 3), (studio_xl.profile, 3),
                (studio_xl.release, 1), (studio_comfy.generate, 3)):
            signature(entry).bind(*([None] * count))
        signature(ship_handoff.run).bind(None, launch=True, open_owner=False)
        signature(ship_handoff.check_tools).bind(None, delivery=True)
        signature(ship_update.managed_launch).bind(None, None, None, follow_signed_releases=True)
        # The original owner console calls these shared interfaces. Check
        # compatibility without opening a Butler session or approving a job.
        if (folder / "butler").is_dir():
            signature(studio.Studio).bind(None)
            signature(model_assets.Assets).bind(None, None)
            signature(studio.Studio.submit).bind(None, None, None, "report", b"")
            signature(studio.Studio.run).bind(None, None)
            signature(studio.Studio.decide).bind(None, None, "accept", None, guard=None)
            signature(studio.fetch).bind(None, None)
            signature(studio.check).bind(None)
        signature(model_assets.Assets.start_verified_upload).bind(*([None]*7), prepare=None)
        signature(dashboard.enqueue_chat).bind(None, None, "auto", "", defer_validation=True)
        signature(dashboard.enqueue_chat).bind(None, None, "fixture", "", defer_validation=True,
                                               catalog_pin="a"*64)
        signature(dashboard.enqueue_chat).bind(None, None, "auto", "", defer_validation=True,
                                               catalog_pin=None, page_revision="")
        signature(chat_page.choose_text_model).bind("", owner=None, before_send=lambda: None)
        signature(dashboard._ModelForms.issue).bind(None, "chat_run", owner_revision="a"*64)
        signature(chat_page.run_request).bind("b"*32)
        signature(chat_page.run_request).bind("b"*32, "--catalog=" + "a"*64)
        signature(ollama_adapter.generate_text).bind("fixture", "", catalog_pin="a"*64)
        signature(hub_review.generate_text).bind("fixture", "", catalog_pin="a"*64, before_send=lambda: None)
        signature(studio_install.verify_files).bind(None, None, None, None, checkpoint=lambda: None)
        signature(dashboard.enqueue_model_test).bind(None, None, "fixture", "text", defer_validation=True,
                                                     catalog_pin="a"*64)
        signature(ollama_adapter.run_model_test).bind("fixture", "embedding", catalog_pin="a"*64, job="b"*32)
        signature(dashboard.read_result).bind(None, "sample-" + "b"*32 + ".json", None)
        signature(instance_archive.preflight).bind(None, None, require_studio=True, review_changes=False)
        signature(instance_archive.build).bind(*([None]*4), require_studio=True)
        signature(instance_archive.rollback).bind(*([None]*5), damaged=True, require_studio=True)
        signature(instance_archive.resume_rollback).bind(*([None]*5), damaged=True, copy_previous=True)
        if not _asset_contract(instance_archive, remote_assets.RemoteAssets):
            return False
        name = "fixture:latest"
        safe = dict(name=name, digest="a"*64, bytes=3)
        trial = "gemma4:31b-it-q4_K_M"
        alias = dict(name="alias:latest", digest="sha256:" + studio_profiles.LOCAL_TEXT[trial].digest)
        live = dict(api="ready", installed=[safe, dict(name=trial), alias])
        menu = dashboard.DemandRuntime(None, None, None).report(live)
        if menu["installed"] != [safe] or menu["studio_only"] is not True:
            return False
        # Check the exact pair independently of the browser's encoder. A
        # name-only option must not pass if the version is lost in transit.
        choice = json.dumps([name, safe["digest"]], separators=(",", ":"))
        if dashboard.named_choices(live["installed"]) != {choice: (name, safe["digest"])}:
            return False
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp).resolve() / "instance.toml"
            def issue_chat(action, *, owner_revision):
                if action != "chat_run" or owner_revision != "":
                    return ""
                forms = dashboard._ModelForms()
                key = forms.issue(action, owner_revision=owner_revision)
                fields = dict(action=[action], model=["auto"], prompt=["fixture"], submission=[key])
                current, _, previous, revision = forms.check(fields)
                return "c"*32 if current == key and previous is None and revision == owner_revision else ""

            return (_model_form(dashboard.render_chat(config, menu, "probe", [], issue=issue_chat),
                                "chat_run", dict(model=["auto", choice])) and
                    _model_form(dashboard.render_lab(config, menu, "probe", [],
                                                      issue=lambda a: "c"*32 if a == "model_run" else ""),
                                "model_run", dict(model=[choice], kind=["text", "embedding"])) and
                    _receipt_contract(config, dashboard, ollama_adapter) and
                    _worker_imports(folder, tmp))
    except subprocess.TimeoutExpired:
        if propagate_timeout:
            raise
        return False
    except (ImportError, SyntaxError, AttributeError, KeyError, OSError, RuntimeError,
            TypeError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        return False


def _result(state, **fields):
    return dict(scope="local_synthetic", connection="not_checked", state=state, **fields)


def _decode(code, raw):
    # Only two exact owner formats may cross the process boundary.
    if len(raw) <= 128:
        for web in (True, False):
            if code == 0 and raw.strip() == json.dumps(
                    dict(ok=True, stage="complete", web_hook=web)).encode():
                return _result("verified", web_hook=web)
        for stage in FAILURES:
            if code == 1 and raw.strip() == json.dumps(dict(ok=False, stage=stage)).encode():
                return _result("failed", stage=stage)
    return _result("unverified")


def diagnose():
    """Check the co-installed plugin only. Never import a user/site fallback."""
    return _check_core(ROOT)


def _check_delivery(core):
    """Exercise one integrated tree, never the launcher's copy of its plugin.

    Called on this candidate during its existing health probe, or on a
    verified signed selection after the local owner's explicit confirmation.
    """
    try:
        bundled = False
        for name in ("studio_kit", "project_lab", "media_lab"):
            part = core / name
            try:
                info = part.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                    or part.resolve() != part):
                return _result("incomplete")
            bundled = True
        if not bundled:
            # Standalone Ship bundles do not claim the Studio kit.
            return _result("not_installed")
        entry = core / "studio_kit/start.py"
        for item in (entry, core / "project_lab/teaching.py", core / "media_lab/library.py",
                     core / "mini_center/__init__.py", core / "mini_center/workspace.py",
                     core / "cognitive_os/__init__.py"):
            try:
                info = item.lstat()
            except FileNotFoundError:
                return _result("incomplete")
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    getattr(info, "st_file_attributes", 0) & 0x400 or item.resolve() != item):
                return _result("incomplete")
        # The integrated entry and its private workspace both require Windows
        # support for mkdir(mode=0o700). Never create a weaker fallback.
        from .ship_update import needs_newer_windows_python
        if needs_newer_windows_python():
            return _result("windows_python_313_required")
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
        with tempfile.TemporaryDirectory() as tmp:
            env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), tmp))
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(entry), "--delivery-check"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                # Windows may spend over 10s creating and verifying the cold
                # copies. The launcher's independent 60s ceiling still applies.
                cwd=tmp, env=env, timeout=25 if os.name == "nt" else 10, check=False)
        if (proc.returncode == 1 and proc.stderr == b"" and
                proc.stdout in (b"STUDIO_DELIVERY_V1_TIMEOUT\n", b"STUDIO_DELIVERY_V1_TIMEOUT\r\n")):
            return _result("timeout")
        if (proc.returncode == 0 and not proc.stderr and
                proc.stdout in (b"STUDIO_DELIVERY_V1_OK\n", b"STUDIO_DELIVERY_V1_OK\r\n")):
            return _result("verified", check="studio_delivery_v1")
        return _result("unverified")
    except subprocess.TimeoutExpired:
        return _result("timeout")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return _result("unavailable")


def _check_core(core):
    """Called only for this kit or a verified owner-selected release."""

    try:
        plugin = ROOT / "mini_center"
        if plugin.is_symlink() or plugin.resolve() != plugin:
            return _result("incomplete")
        try:
            plugin.stat()
        except FileNotFoundError:
            return _result("not_installed")
        for name in ("__init__", "owner", "host", "jobs", "workspace", "snapshots",
                     "bindings", "templates", "resume"):
            file = plugin / (name + ".py")
            if file.resolve() != file or not file.is_file():
                return _result("incomplete")
        for name in ("cognitive_os/__init__.py", "init_instance.py", "check_instance.py"):
            file = core / name
            if file.resolve() != file or not file.is_file():
                return _result("incomplete")
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
        with tempfile.TemporaryDirectory() as tmp:
            env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), tmp))
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c",
                 "import sys;sys.path.insert(0,sys.argv.pop(1));"
                 "import cognitive_os,init_instance,check_instance;"
                 "sys.path.insert(0,sys.argv.pop(1));"
                 "from mini_center.owner import main;sys.exit(main())", str(core), str(ROOT), "--check"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=tmp, env=env, timeout=45, check=False)
        return _decode(proc.returncode, proc.stdout)
    except subprocess.TimeoutExpired:
        return _result("timeout")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return _result("unavailable")


def cli():
    result = diagnose()
    print(json.dumps(result))
    return 0 if result["state"] == "verified" else 1
