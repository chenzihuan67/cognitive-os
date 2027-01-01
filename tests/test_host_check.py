"""Fixed host diagnostic using isolated synthetic inputs only."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import host_check as check


class StudioWeb(unittest.TestCase):
    def setUp(self):
        from cognitive_os.ship_update import STUDIO_WEB
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / "cognitive_os"
        self.folder.mkdir()
        for name in STUDIO_WEB:
            (self.folder / name).write_bytes((check.ROOT / "cognitive_os" / name).read_bytes())

    def changed(self, name, old, new):
        target = self.folder / name
        original = target.read_bytes()
        self.assertIn(old, original)
        try:
            target.write_bytes(original.replace(old, new, 1))
            self.assertFalse(check.studio_web_ready(self.root))
        finally:
            target.write_bytes(original)

    def add_readers(self):
        from cognitive_os.ship_update import STUDIO_ENTRIES
        for name in check._READING_API:
            path = "cognitive_os/" + name + ".py"
            self.assertIn(path, STUDIO_ENTRIES)
            (self.root / path).write_bytes((check.ROOT / path).read_bytes())

    def test_local_reader_dependencies_without_loading_workers(self):
        self.assertTrue(check.studio_web_ready(self.root))
        self.add_readers()
        with (self.folder / "file_semantic.py").open("a", encoding="utf-8") as f:
            f.write("\nraise AssertionError('reader executed')\n")
        with patch("socket.socket", side_effect=AssertionError), \
                patch("subprocess.run", side_effect=AssertionError), \
                patch("runpy.run_path", side_effect=AssertionError):
            self.assertTrue(check.studio_web_ready(self.root))
            for name in ("ocr_worker", "independent_ocr_worker", "file_semantic", "file_stream",
                         "worker_transport", "worker_limits", "linux_worker_policy", "vault_history",
                         "file_cli", "file_retrieval", "file_workflow", "file_memory", "file_parsers",
                         "knowledge_index", "knowledge_vector", "file_ocr"):
                with self.subTest(missing=name):
                    path = self.folder / (name + ".py")
                    path.rename(self.root / "kept.py")
                    try:
                        self.assertFalse(check.studio_web_ready(self.root))
                    finally:
                        (self.root / "kept.py").rename(path)

    def test_reader_dependency_contracts_include_lazy_workers_and_reexports(self):
        self.add_readers()
        for name, old, new in (
                ("file_parsers", b"from .worker_transport import", b"from .old_transport import"),
                ("file_ocr", b"MAX_PIXELS,MAX_LINES", b"MAX_PIXELS as OTHER,MAX_LINES"),
                ("ocr_worker", b"def render_pdf(", b"def retired("),
                ("independent_ocr_worker", b"def recognize(", b"def retired("),
                ("independent_ocr_worker", b'with_name("ocr_worker.py")', b'with_name("lost.py")'),
                ("worker_limits", b"def apply_windows_job(", b"def old("),
                ("worker_transport", b"class WorkerTimeout(", b"class Retired("),
                ("file_semantic", b"def rank(", b"def missing("),
                ("file_stream", b"MAX_BATCH_BYTES =", b"RETIRED ="),
                ("knowledge_vector", b"file_semantic as semantic", b"missing as semantic"),
                ("knowledge_vector", b"file_semantic as semantic", b"file_semantic as renamed"),
                ("knowledge_hybrid", b"knowledge_vector as semantic", b"file_semantic as semantic"),
                ("knowledge_index", b"def search(", b"def renamed("),
                ("research_agent", b"def evidence(", b"def bad(!"),
                ("file_memory", b"def revoke(", b"def missing(")):
            with self.subTest(name=name, change=old):
                self.changed(name + ".py", old, new)

    def test_reduced_package_only_checks_present_readers_and_their_requirements(self):
        # A parser package can omit semantic indexing or independent OCR.
        for name in ("file_parsers", "worker_transport", "worker_limits", "linux_worker_policy",
                     "ocr_worker"):
            path = "cognitive_os/" + name + ".py"
            (self.root / path).write_bytes((check.ROOT / path).read_bytes())
        self.assertTrue(check.studio_web_ready(self.root))
        self.changed("file_parsers.py", b"def worker_extract(", b"def removed(")
        import os
        os.link(self.folder / "worker_limits.py", self.root / "extra-link.py")
        self.assertFalse(check.studio_web_ready(self.root))

    def add_butler(self, *, omit=None):
        from cognitive_os.ship_update import STUDIO_ENTRIES
        names = ("__init__", "__main__", "owner", "contract", "transport", "migration",
                 "archive_evidence", "report_evidence", "lesson_evidence")
        (self.folder / "butler").mkdir()
        for name in names:
            path = Path("butler", name + ".py")
            self.assertIn("cognitive_os/" + path.as_posix(), STUDIO_ENTRIES)
            if name != omit:
                (self.folder / path).write_bytes((check.ROOT / "cognitive_os" / path).read_bytes())
        return names

    def test_optional_butler_is_checked_without_loading_the_console(self):
        self.assertTrue(check.studio_web_ready(self.root))
        names = self.add_butler()
        # A probe must not execute even a module-level statement.
        with (self.folder / "butler" / "__init__.py").open("a", encoding="utf-8") as f:
            f.write("\nraise AssertionError('executed optional console')\n")
        loaded = {k for k in sys.modules if k.startswith("cognitive_os.butler")}
        with patch("socket.socket", side_effect=AssertionError), \
                patch("subprocess.run", side_effect=AssertionError):
            self.assertTrue(check.studio_web_ready(self.root))
            self.assertEqual(loaded, {k for k in sys.modules if k.startswith("cognitive_os.butler")})
            for name in names:
                path = self.folder / "butler" / (name + ".py")
                with self.subTest(missing=name):
                    path.rename(self.root / "kept.py")
                    try:
                        self.assertFalse(check.studio_web_ready(self.root))
                    finally:
                        (self.root / "kept.py").rename(path)

    def test_butler_requires_original_entry_and_eager_imports(self):
        self.add_butler()
        for name, old, new in (
                ("__main__", b"as inspect_lesson", b"as renamed"),
                ("__main__", b"def command(", b"def removed("),
                ("__main__", b"import argparse", b"from .obsolete import old"),
                ("owner", b"def uid(", b"def removed("),
                ("contract", b"SCHEMAS =", b"OLD_SCHEMAS ="),
                ("transport", b"def serve(", b"def retired("),
                ("report_evidence", b"def capsule(", b"def removed("),
                ("lesson_evidence", b"def inspect_owner(", b"def retired("),
                ("migration", b"def repropose(", b"def broken("),
                ("archive_evidence", b"def inspect(", b"def missing("),
                ("transport", b"import socket", b"return"),
                ("migration", b"def plan(", b"def plan(!")):
            with self.subTest(module=name, change=old):
                self.changed("butler/" + name + ".py", old, new)

    def test_butler_does_not_borrow_an_external_dependency(self):
        self.add_butler(omit="transport")
        import os
        source = self.root / "separate.py"
        source.write_bytes((check.ROOT / "cognitive_os/butler/transport.py").read_bytes())
        os.link(source, self.folder / "butler/transport.py")
        self.assertFalse(check.studio_web_ready(self.root))

    def test_reviewed_readers_and_windows_line_endings(self):
        with patch("subprocess.run", side_effect=AssertionError), \
                patch("socket.socket", side_effect=AssertionError):
            self.assertTrue(check.studio_web_ready(self.root))
            for name in (*check._STUDIO_SCRIPTS, "studio.html", "remote_tools.html", "remote_vault.html"):
                path = self.folder / name
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
            self.assertTrue(check.studio_web_ready(self.root))
            for name, feature in (("remote_recovery.js", b",observeGrants,"),
                                  ("remote_tools.js", b"remoteTasks.observeGrants("),
                                  ("studio.js", b"remoteTasks.observeGrants("),
                                  ("remote_vault.js", b"remote-csrf")):
                with self.subTest(name=name):
                    self.changed(name, feature, b"/*" + feature + b"*/")

    def test_template_controls_and_order_are_live_and_unique(self):
        for name in ("studio.html", "remote_tools.html"):
            for old, new in (
                    (b'id="reloadModels"', b'id="previousModelRefresh"'),
                    (b'<button id="reloadModels"', b'<div id="reloadModels"'),
                    (b'<main>', b'<main><button id="reloadModels"></button>'),
                    (b'<main>', b'<main><section id="recovery"></section>'),
                    (b'<main>', b'<main><meta name="remote-role" content="test">'),
                    (b'<main>', b'<div>'),
                    (b'<script ', b'<!-- <script placeholder> --><script '),
                    (b'<script ', b'<script async '),
                    (b'</script>', b''),
                    (b'<head>', b'<!-- <head> --><HEAD>')):
                with self.subTest(name=name, change=(old, new)):
                    self.changed(name, old, new)
        self.changed("studio.html", b'id="chatLink"', b'id="oldChat"')
        self.changed("studio.html", b'class="workspace"', b'class="work"')
        for kind in (b"text", b"comfy", b"video", b"report", b"load", b"unload", b"import"):
            self.changed("studio.html", b'data-kind="' + kind + b'"', b'data-kind="other"')
        self.changed("remote_tools.html", b'id="dismissQuestion"', b'id="oldDismiss"')
        for page in ("studio.html","remote_tools.html"):
            self.changed(page, b'<small class="choiceGuide" id="choiceGuide"', b'<div id="choiceGuide"')
        self.changed("studio.html", b'id="reviewChoices"', b'id="oldReviewChoices"')
        self.changed("remote_tools.html", b'<div id="memoryReview"', b'<p id="memoryReview"')
        self.changed("remote_tools.js", b'link.rel="noopener noreferrer"', b'link.rel=""')
        self.changed("remote_vault.html", b'id="status"', b'id="oldStatus"')
        self.changed("remote_vault.html", b'href="/remote.css"', b'href="/old.css"')

    def test_remote_rendering_must_keep_role_and_page_specific_scripts(self):
        from cognitive_os import remote_access
        render = remote_access._page_html
        for page, anchor in (("studio.html", b'<script src="/remote-recovery.js"></script>'),
                             ("remote_tools.html", b'name="remote-csrf"'),
                             ("remote_vault.html", b'name="remote-role"')):
            def broken(name, body, csrf, role):
                html = render(name, body, csrf, role)
                return html.replace(anchor, b"") if name == page else html

            with self.subTest(page=page), patch.object(remote_access, "_page_html", broken):
                self.assertFalse(check.studio_web_ready(self.root))


class HostCheck(unittest.TestCase):
    def test_receipt_probe_needs_history_and_current_call_shapes_without_live_work(self):
        from cognitive_os import dashboard, model_lab, queue
        current = model_lab.render_lab

        def prior(instance, status, token, jobs, *, issue=None, selected=None):
            return current(instance, status, token, jobs, issue=issue, selected=selected)

        with patch.object(dashboard, "render_lab", prior), patch.object(model_lab, "render_lab", prior):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(queue.JobQueue, "receipt_page", None):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(queue.JobQueue, "receipt_page", return_value=([], False, False)):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(queue.JobQueue, "enqueue", side_effect=AssertionError), \
                patch.object(queue.JobQueue, "claim", side_effect=AssertionError), \
                patch.object(dashboard.BrowserWorker, "submit", side_effect=AssertionError), \
                patch.object(dashboard, "make_server", side_effect=AssertionError), \
                patch.object(dashboard, "llm_status", side_effect=AssertionError):
            self.assertTrue(check.legacy_controls_ready(check.ROOT))

    def test_receipt_probe_checks_the_selected_pair_and_not_just_the_gallery(self):
        from cognitive_os import dashboard, model_lab, chat_page
        original = model_lab.render_lab
        def gallery_only(*args, **kwargs):
            kwargs.pop("selected", None)
            return original(*args, **kwargs)

        def ignore_queue(*args, **kwargs):
            kwargs.pop("queue", None)
            return original(*args, **kwargs)

        with patch.object(model_lab, "render_lab", gallery_only), patch.object(dashboard, "render_lab", gallery_only):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(model_lab, "render_lab", ignore_queue), patch.object(dashboard, "render_lab", ignore_queue):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(chat_page, "_read_answer", return_value={"response": "fixture-answer"}):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(chat_page, "_read_answer", side_effect=ValueError):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(dashboard, "_receipt_history", return_value="<p>unrelated</p>"):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))

    def test_versioned_dialogue_requires_both_reader_and_original_submit_contracts(self):
        from cognitive_os import chat_page, dashboard, dashboard_actions
        def name_only(instance, queue, model, prompt, defer_validation=False):
            raise AssertionError("health checks must never submit")
        with patch.object(dashboard, "enqueue_chat", name_only), \
             patch.object(dashboard_actions, "enqueue_chat", name_only):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(chat_page, "run_request", lambda ident: None):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        def unversioned(rows):
            return {"fixture:latest": ("fixture:latest","a"*64)}
        with patch.object(dashboard,"named_choices",unversioned),patch.object(chat_page,"named_choices",unversioned):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))

    def test_dialogue_check_rejects_old_permission_hooks_without_sending(self):
        from cognitive_os import chat_page, dashboard, dashboard_actions, model_router
        def old_enqueue(instance, queue, model, prompt, defer_validation=False, *, catalog_pin=None):
            raise AssertionError("probe must not queue")
        def old_router(prompt, hub_model=None, hub_pool=None, owner=None):
            raise AssertionError("probe must not route")
        with patch.object(dashboard, "enqueue_chat", old_enqueue), \
                patch.object(dashboard_actions, "enqueue_chat", old_enqueue):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(chat_page, "choose_text_model", old_router), \
                patch.object(model_router, "choose_text_model", old_router):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(dashboard._ModelForms, "issue", lambda self, action: "c"*32):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(dashboard._ModelForms, "check", lambda self, fields: ("c"*32, b"", None)):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))

    def test_upload_and_recovery_probe_uses_only_memory(self):
        from contextlib import ExitStack
        from cognitive_os import instance_archive, model_assets, remote_assets
        with ExitStack() as stack:
            calls = [stack.enter_context(patch.object(target, name, autospec=True,
                                                       side_effect=AssertionError))
                     for target, name in ((model_assets.Assets, "start_verified_upload"),
                                          (remote_assets.RemoteAssets, "prepare_intake"),
                                          (remote_assets.RemoteAssets, "sync"),
                                          (instance_archive, "build"), (instance_archive, "preflight"),
                                          (instance_archive, "rollback"), (instance_archive, "resume_rollback"))]
            self.assertTrue(check.legacy_controls_ready(check.ROOT))
            for call in calls:
                call.assert_not_called()
        with patch.object(instance_archive, "rollback", lambda a,b,c,d,e,damaged: None):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(remote_assets.RemoteAssets, "provenance",
                          return_value=dict(source="fixture", license="fixture-only")):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(instance_archive, "_model_counts", return_value={
                "model_assets": dict(status="matched", references=1, copies=1,
                                     in_trash=0, held_copies=0, execution_authority=False)}) as fake:
            self.assertFalse(check.legacy_controls_ready(check.ROOT))
            self.assertEqual(fake.call_count, 2)

    def test_launch_and_asset_calls_checked_without_running_them(self):
        from cognitive_os import services, studio_image_setup, studio_import, studio_launch, studio_xl
        from contextlib import ExitStack
        with ExitStack() as stack:
            # Wrap the actual signatures. A probe must never invoke these.
            calls = [stack.enter_context(patch.object(module, name, autospec=True, side_effect=AssertionError))
                     for module, name in ((studio_image_setup,"install"),(studio_import,"choose"),
                                          (services.ServiceManager,"start"),(services.ServiceManager,"stop"),
                                          (studio_launch,"prepare"),(studio_xl,"deploy"))]
            self.assertTrue(check.legacy_controls_ready(check.ROOT))
            for call in calls:
                call.assert_not_called()
            with patch.object(studio_image_setup, "__file__", studio_launch.__file__):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
            with patch.object(studio_image_setup, "port_open", lambda port: False):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
            with patch.object(studio_import, "install", lambda spec, authorized: None):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
            from cognitive_os import studio_install
            with patch.object(studio_import, "install_task", lambda access, spec, authorized: None):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
            with patch.object(studio_install, "verify_files", lambda root, name, raw, items: None):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))

    def test_legacy_check_uses_only_synthetic_catalog_and_own_bindings(self):
        from cognitive_os import dashboard, hub_review, ollama_adapter, demand_runtime
        with patch.object(dashboard, "llm_status", side_effect=AssertionError), \
                patch.object(demand_runtime, "status", side_effect=AssertionError), \
                patch.object(demand_runtime, "offline_models", side_effect=AssertionError), \
                patch.object(ollama_adapter, "request_json", side_effect=AssertionError), \
                patch.object(dashboard, "make_server", side_effect=AssertionError), \
                patch.object(dashboard, "discover", side_effect=AssertionError):
            self.assertTrue(check.legacy_controls_ready(check.ROOT))
            self.assertFalse(check.legacy_controls_ready(check.ROOT.parent))
            with patch.object(hub_review, "__file__", dashboard.__file__):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
            with patch.object(hub_review, "ranked_hubs", lambda *_: []):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
            with patch.object(hub_review, "read_policy", lambda *_: None):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
            with patch.object(hub_review, "generate_text", lambda *_: {}):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))

    def test_lazy_review_handlers_must_match_before_worker_probes(self):
        from cognitive_os import cli, hub_review, knowledge
        original = cli._review_handler
        self.assertIs(original("hub-review"), hub_review.draft_review)
        self.assertIs(original("knowledge"), knowledge.knowledge)
        for target in ("hub-review", "knowledge"):
            def substitute(action):
                return (lambda *args: None) if action == target else original(action)
            with self.subTest(action=target), patch.object(cli, "_review_handler", substitute), \
                    patch.object(check, "_worker_imports", side_effect=AssertionError):
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
        with patch.object(hub_review, "draft_review", lambda instance: None):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))

    def test_legacy_worker_check_rejects_failure_noise_or_timeout(self):
        for code, out, err in ((1, b"WORKER_IMPORTS_OK\n", b""), (0, b"", b""),
                               (0, b"WORKER_IMPORTS_OK\n", b"error")):
            result = subprocess.CompletedProcess([], code, out, err)
            with patch.object(check.subprocess, "run", return_value=result) as run:
                self.assertFalse(check.legacy_controls_ready(check.ROOT))
                self.assertEqual(run.call_args.args[0][1:6], ["-I", "-S", "-B", "-X", "utf8"])
                self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())
        with patch.object(check.subprocess, "run", side_effect=subprocess.TimeoutExpired("child", 5)):
            self.assertFalse(check.legacy_controls_ready(check.ROOT))

    def test_no_discovery(self):
        with tempfile.TemporaryDirectory() as root, patch.object(check, "ROOT", Path(root)), \
                patch.object(check.subprocess, "run") as run:
            self.assertEqual(check.diagnose()["state"], "not_installed")
            (Path(root) / "mini_center").mkdir()
            self.assertEqual(check.diagnose()["state"], "incomplete")
            run.assert_not_called()

    def test_timeout_or_no_runtime(self):
        for error, state in [(subprocess.TimeoutExpired("hidden", 1), "timeout"),
                             (OSError("hidden"), "unavailable")]:
            with patch.object(check.subprocess, "run", side_effect=error) as run:
                result = check.diagnose()
                run.assert_called_once()
                self.assertEqual(result, dict(scope="local_synthetic", connection="not_checked",
                                              state=state))

    def test_strict_receipt(self):
        good = b'{"ok": true, "stage": "complete", "web_hook": false}'
        self.assertFalse(check._decode(0, good + b"\r\n")["web_hook"])
        for code, raw in [(1, good), (0, good + good), (0, good.replace(b"false", b"0")),
                          (0, good[:-1] + b', "job":"hidden"}'), (0, b"hidden"), (0, b"x"*129)]:
            self.assertEqual(check._decode(code, raw), dict(
                state="unverified", scope="local_synthetic", connection="not_checked"))
        self.assertEqual(check._decode(1, b'{"ok": false, "stage": "register"}')["stage"], "register")

    def test_both_owner_paths(self):
        for argv in (["-m", "compute_lab", "host-check"], ["studio_kit/start.py", "--host-check"]):
            result = subprocess.run([sys.executable, "-B", "-S", *argv], cwd=check.ROOT,
                                    capture_output=True, timeout=60, check=True)
            self.assertEqual(json.loads(result.stdout), dict(
                scope="local_synthetic", connection="not_checked", state="verified", web_hook=True))
            self.assertEqual(result.stderr, b"")

    def test_missing_template_before_dispatch(self):
        import shutil
        with tempfile.TemporaryDirectory() as root:
            plugin = Path(root) / "mini_center"
            plugin.mkdir()
            for name in ("__init__", "owner", "host", "jobs", "workspace", "snapshots", "bindings", "resume"):
                shutil.copyfile(check.ROOT / "mini_center" / (name + ".py"), plugin / (name + ".py"))
            with patch.object(check, "ROOT", Path(root)), patch.object(check.subprocess, "run") as run:
                self.assertEqual(check.diagnose()["state"], "incomplete")
                run.assert_not_called()

    def test_not_a_relay_action(self):
        from compute_lab import relay
        with self.assertRaises(ValueError):
            relay.request(dict(catalog=relay.VERSION, seq=1, job="host-check",
                               expires=2000000000, state="pending"))

    def test_candidate_stops_before_services(self):
        from cognitive_os import ship
        with patch.object(check, "diagnose", return_value={"state": "timeout"}), \
                patch.object(ship, "workspaces") as services:
            self.assertEqual(ship.main(["--health-probe"]), 1)
            services.assert_not_called()
