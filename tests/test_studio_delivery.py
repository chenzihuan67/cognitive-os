"""Synthetic, fixed entry checks. No use of a live workspace or signing identity."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from cognitive_os import host_check, ship, ship_handoff
from studio_kit import start


class Candidate(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_real_bundle_and_separate_teaching_entry(self):
        self.assertEqual(host_check._check_delivery(host_check.ROOT), {
            "state": "verified", "scope": "local_synthetic", "connection": "not_checked",
            "check": "studio_delivery_v1",
        })

    def test_legacy_failure_blocks_both_delivery_and_ship_before_opening_instance(self):
        # Isolate each caller. A failed nested delivery check must return
        # before the parent's control check. The real bundle runs above.
        for state in ("verified", "not_installed"):
            with self.subTest(upstream=state), \
                    patch.object(host_check, "studio_web_ready", return_value=True), \
                    patch.object(host_check, "_check_delivery", return_value={"state": state}) as upstream, \
                    patch.object(host_check, "legacy_controls_ready", return_value=False) as check, \
                    patch.object(host_check, "diagnose", side_effect=AssertionError), \
                    patch.object(ship, "workspaces", side_effect=AssertionError), \
                    redirect_stdout(StringIO()) as output:
                self.assertEqual(ship.main(["--health-probe"]), 1)
                upstream.assert_called_once_with(host_check.ROOT)
                check.assert_called_once_with(host_check.ROOT, propagate_timeout=True)
                self.assertEqual(output.getvalue(), "")
        with patch.object(host_check, "studio_web_ready", return_value=True), \
                patch.object(host_check, "legacy_controls_ready", return_value=False) as check, \
                patch.object(sys, "argv", ["start.py", "--delivery-check"]), \
                redirect_stdout(StringIO()) as output:
            with self.assertRaisesRegex(ValueError, "原控制台"):
                start.main()
            check.assert_called_once_with(host_check.ROOT, propagate_timeout=True)
            self.assertEqual(output.getvalue(), "")

    def test_no_inference_from_successful_import_or_empty_prompt(self):
        dummy = self.root / "start.py"
        dummy.write_text('print("2 份素材")\n', encoding="utf8")
        with patch.object(start, "__file__", str(dummy)), self.assertRaises(ValueError):
            start.check_lessons(self.root)

    def test_menu_probe_requires_actual_learn_route_without_creating_a_workspace(self):
        with patch("project_lab.study_console._new", side_effect=AssertionError), \
                patch("project_lab.study_console._open", side_effect=AssertionError), \
                patch("mini_center.workspace.create", side_effect=AssertionError):
            start.check_study_entry()
        with patch("project_lab.study_console.study", return_value=None), self.assertRaises(ValueError):
            start.check_study_entry()
        with patch("mini_center.resume.console", return_value=None), self.assertRaises(ValueError):
            start.check_study_entry()

    def test_delivery_rejects_missing_open_or_broken_previous_copy(self):
        import tempfile
        from project_lab import study_console

        original = tempfile.tempdir
        real = study_console.study

        def without_open(*, ask, show, handle=None):
            if handle is None:
                return real(ask=ask, show=show)

        def renamed_slot(root, *args):
            return root.parent / "new-unrelated-location"

        for name, implementation in (("study", without_open), ("_copy_location", renamed_slot),
                                     ("_binding", lambda *_: "0" * 64), ("_audit", lambda *_: None),
                                     ("_receipt", lambda *_: "wrong edition")):
            with self.subTest(route=name), patch.object(sys, "argv", ["start.py", "--delivery-check"]), \
                    patch.object(start, "check", return_value=()), \
                    patch.object(start, "check_compiler_inputs"), \
                    patch.object(study_console, name, implementation), redirect_stdout(StringIO()) as out:
                with self.assertRaises(ValueError):
                    start.main()
                self.assertEqual(out.getvalue(), "")
                self.assertEqual(tempfile.tempdir, original)

    def test_probe_catches_false_success_after_revocation(self):
        import tempfile
        from project_lab import study_console

        real = study_console._audit

        def wrong_result(ask, show):
            def accept(line):
                show(line.replace("副本未通过核对", "副本已通过核对"))
            real(ask, accept)

        with patch.object(tempfile, "tempdir", str(self.root)), \
                patch.object(study_console, "_audit", wrong_result), \
                self.assertRaisesRegex(ValueError, "练习副本单独核对异常"):
            start.check_saved_lesson()

    def test_delivery_checks_resumed_history_and_current_teaching_separately(self):
        import tempfile
        from project_lab import sample_console

        real = sample_console._text_history

        def wrong_status(owner, view, scope, page, row, ask, show):
            real(owner, view, scope, page, row, ask,
                 lambda line: show(line.replace("当前未授权教学", "当前已授权教学")))

        with patch.object(tempfile, "tempdir", str(self.root)), \
                patch.object(sample_console, "_text_history", wrong_status), \
                self.assertRaisesRegex(ValueError, "恢复后的校对和停教历史不符"):
            start.check_saved_lesson(rebuild=True)

    def test_reopen_probe_requires_original_evidence_and_rejects_stale_grant(self):
        import tempfile
        from project_lab import recovery
        from project_lab.project import head

        real = recovery.recover
        checked = []

        def stale(origin, expected, copy, *, destination=None):
            self.assertIsNone(destination)
            self.assertEqual(origin.parent.parent, self.root)
            self.assertEqual(copy.parent, self.root)
            checked.append((origin, expected, copy))
            if head(origin) != expected:
                return {"materialized": False}
            return real(origin, expected, copy)

        with patch.object(tempfile, "tempdir", str(self.root)), \
                patch.object(recovery, "recover", stale), \
                patch("mini_center.workspace.create", side_effect=AssertionError), \
                patch("mini_center.resume.local_page", side_effect=AssertionError), \
                self.assertRaisesRegex(ValueError, "停教后仍认可旧练习副本"):
            start.check_saved_lesson()
        self.assertEqual(len(set(checked)), 1)

    def test_reopen_probe_does_not_touch_other_lesson_or_switch_owner(self):
        import tempfile
        from project_lab import study_console
        from project_lab.project import head
        from project_lab.recovery import recover

        with patch.object(tempfile, "tempdir", str(self.root)):
            handle, revision = study_console._new("txt")
            other = study_console._root(handle[1:33])
            marker = (other / "synthetic.marker").read_bytes()
            with patch("project_lab.recovery.recover", wraps=recover) as check, \
                    patch("project_lab.move._switch", side_effect=AssertionError), \
                    redirect_stdout(StringIO()) as out:
                start.check_saved_lesson()
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(head(other / "study"), revision)
            self.assertEqual((other / "synthetic.marker").read_bytes(), marker)
            self.assertTrue(check.called)
            for call in check.call_args_list:
                self.assertNotEqual(call.args[0].parent, other)
                self.assertIsNone(call.kwargs.get("destination"))

    def test_delivery_checks_that_rebuilt_lesson_is_usable_and_handle_arrives_first(self):
        import tempfile
        from project_lab import study_rebuild

        real = study_rebuild.rebuild

        def hide_handle(ask, show):
            real(ask, lambda line: None if line.startswith("待切换重开号 ") else show(line))

        for fake in (hide_handle, lambda ask, show: None):
            with tempfile.TemporaryDirectory(dir=self.root) as tmp, patch.object(tempfile, "tempdir", tmp), \
                    patch.object(study_rebuild, "rebuild", fake), \
                    patch("project_lab.move._switch", side_effect=AssertionError), \
                    self.assertRaises(ValueError):
                start.check_saved_lesson(rebuild=True)

    def test_delivery_check_rejects_missing_pair_route_or_one_sided_report(self):
        import tempfile

        original = tempfile.tempdir
        for name in ("review_pair", "prepare"):
            with self.subTest(route=name), patch.object(sys, "argv", ["start.py", "--delivery-check"]), \
                    patch.object(start, "check", return_value=()), \
                    patch("mini_center.compiler_input." + name, return_value=None) as route, \
                    patch.object(subprocess, "Popen", side_effect=AssertionError), \
                    redirect_stdout(StringIO()) as result:
                with self.assertRaises(ValueError):
                    start.main()
                self.assertTrue(route.called)
                self.assertNotIn("STUDIO_DELIVERY_V1_OK", result.getvalue())
                self.assertEqual(tempfile.tempdir, original)

    def test_delivery_check_exercises_real_advice_menu_and_policy(self):
        import tempfile

        with patch.object(tempfile, "tempdir", str(self.root)), \
                patch("mini_center.advice.review", return_value=None) as review, self.assertRaises(ValueError):
            start.check_compiler_inputs()
        self.assertEqual(review.call_args.kwargs["protocol"], "all")
        with patch.object(sys, "argv", ["start.py", "--delivery-check"]), \
                patch.object(start, "check", return_value=()), \
                patch("mini_center.advice_check.check_boundaries", side_effect=ValueError) as guard, \
                redirect_stdout(StringIO()) as out, self.assertRaises(ValueError):
            start.main()
        guard.assert_called_once_with()
        self.assertNotIn("STUDIO_DELIVERY_V1_OK", out.getvalue())

    def test_only_exact_success_from_candidate_with_scrubbed_environment(self):
        good = b"STUDIO_DELIVERY_V1_OK"
        for code, out, err, state in [
            (0, good + b"\r\n", b"", "verified"),
            (1, good + b"\n", b"", "unverified"),
            (0, good + b"\n", b"hidden", "unverified"),
            (0, good + b"\nhidden", b"", "unverified"),
            (0, b"SHIP_HEALTH_OK\n", b"", "unverified"),
            (0, b"", b"", "unverified"),
            (1, b"STUDIO_DELIVERY_V1_TIMEOUT\n", b"", "timeout"),
            (1, b"STUDIO_DELIVERY_V1_TIMEOUT\r\n", b"", "timeout"),
            (0, b"STUDIO_DELIVERY_V1_TIMEOUT\n", b"", "unverified"),
            (1, b"STUDIO_DELIVERY_V1_TIMEOUT\n", b"hidden", "unverified"),
            (1, b"STUDIO_DELIVERY_V1_TIMEOUT\nhidden", b"", "unverified"),
        ]:
            proc = subprocess.CompletedProcess([], code, out, err)
            with patch.dict("os.environ", PYTHONPATH="hidden", COGNITIVE_SHIP_RELEASE="hidden"), \
                    patch.object(host_check.subprocess, "run", return_value=proc) as run:
                result = host_check._check_delivery(host_check.ROOT)
            self.assertEqual(result["state"], state)
            self.assertNotIn("hidden", str(result))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], [sys.executable, "-I", "-S", "-B", "-X", "utf8",
                            str(host_check.ROOT / "studio_kit/start.py"), "--delivery-check"])
            options = run.call_args.kwargs
            self.assertEqual(options["stdin"], subprocess.DEVNULL)
            self.assertNotIn("hidden", str(options["env"]))
            self.assertFalse(Path(options["cwd"]).exists())

    def test_timeout_cannot_disclose_output_or_retry(self):
        for error, state in [(subprocess.TimeoutExpired("hidden", 1, output=b"hidden"), "timeout"),
                             (OSError("hidden"), "unavailable")]:
            with patch.object(host_check.subprocess, "run", side_effect=error) as run:
                report = host_check._check_delivery(host_check.ROOT)
            self.assertEqual(report["state"], state)
            self.assertNotIn("hidden", str(report))
            run.assert_called_once()

    def test_nested_delivery_timeout_does_not_forward_arguments_or_start_services(self):
        failure = subprocess.TimeoutExpired("hidden", 10, output=b"hidden", stderr=b"hidden")
        with patch.object(host_check.subprocess, "run", side_effect=failure) as run, \
                patch.object(ship, "workspaces", side_effect=AssertionError), \
                redirect_stdout(StringIO()) as output:
            self.assertEqual(ship.main(["--health-probe"]), 1)
        run.assert_called_once()
        self.assertEqual(output.getvalue(), "SHIP_HEALTH_TIMEOUT_DELIVERY\n")

    def test_worker_timeout_is_optional_for_existing_boolean_callers(self):
        failure = subprocess.TimeoutExpired("hidden", 5)
        with patch.object(host_check, "_worker_imports", side_effect=failure), \
                patch.object(host_check, "_check_delivery", return_value={"state": "verified"}), \
                patch.object(ship, "workspaces", side_effect=AssertionError), \
                redirect_stdout(StringIO()) as output:
            self.assertFalse(host_check.legacy_controls_ready(host_check.ROOT))
            self.assertEqual(ship.main(["--health-probe"]), 1)
        self.assertEqual(output.getvalue(), "SHIP_HEALTH_TIMEOUT_CONTROLS\n")

    def test_host_timeout_and_unverified_are_distinct(self):
        for state, signal in [("timeout", "SHIP_HEALTH_TIMEOUT_HOST\n"), ("unverified", "")]:
            with patch.object(host_check, "_check_delivery", return_value={"state": "verified"}), \
                    patch.object(host_check, "legacy_controls_ready", return_value=True), \
                    patch.object(host_check, "diagnose", return_value={"state": state}), \
                    patch.object(ship, "workspaces", side_effect=AssertionError), \
                    redirect_stdout(StringIO()) as output:
                self.assertEqual(ship.main(["--health-probe"]), 1)
            self.assertEqual(output.getvalue(), signal)

    def test_loopback_timeout_closes_disposable_worker_and_stops(self):
        studio = Mock()
        with patch.object(host_check, "_check_delivery", return_value={"state": "verified"}), \
                patch.object(host_check, "legacy_controls_ready", return_value=True), \
                patch.object(host_check, "diagnose", return_value={"state": "verified"}), \
                patch.object(ship, "workspaces") as services, patch.object(ship, "HTTPConnection") as http, \
                redirect_stdout(StringIO()) as output:
            services.return_value.__enter__.return_value = (studio, "http://127.0.0.1:1/#hidden", Mock(), None)
            http.return_value.getresponse.side_effect = TimeoutError("hidden")
            self.assertEqual(ship.main(["--health-probe"]), 1)
        self.assertEqual(output.getvalue(), "SHIP_HEALTH_TIMEOUT_LOOPBACK\n")
        http.return_value.close.assert_called_once()
        studio.shutdown.assert_called_once()
        http.assert_called_once()

    def test_private_runtime_hold_only_on_integrated_windows_candidate(self):
        with patch("cognitive_os.ship_update.needs_newer_windows_python", return_value=True), \
                patch.object(host_check.subprocess, "run") as run, patch.object(ship, "workspaces") as servers:
            self.assertEqual(host_check._check_delivery(self.root)["state"], "not_installed")
            (self.root / "studio_kit").mkdir()
            self.assertEqual(host_check._check_delivery(self.root)["state"], "incomplete")
            self.assertEqual(host_check._check_delivery(host_check.ROOT)["state"], "windows_python_313_required")
            with redirect_stdout(StringIO()) as stdout:
                self.assertEqual(ship.main(["--instance", str(self.root/"probe"), "--health-probe"]), 3)
            self.assertEqual(stdout.getvalue(), "SHIP_WINDOWS_PYTHON_313_REQUIRED\n")
            run.assert_not_called()
            servers.assert_not_called()

    def test_core_only_does_not_claim_coverage_partial_kit_does_not_borrow_files(self):
        with patch.object(host_check.subprocess, "run") as run:
            self.assertEqual(host_check._check_delivery(self.root)["state"], "not_installed")
            for name in ("media_lab", "project_lab", "studio_kit"):
                (self.root / name).mkdir()
                self.assertEqual(host_check._check_delivery(self.root)["state"], "incomplete")
            entry = self.root / "studio_kit/start.py"
            entry.touch()
            for name in ("project_lab/teaching.py", "media_lab/library.py", "mini_center/__init__.py",
                         "cognitive_os/__init__.py"):
                path = self.root / name
                path.parent.mkdir(exist_ok=True)
                path.touch()
            (self.root / "alias").hardlink_to(entry)
            self.assertEqual(host_check._check_delivery(self.root)["state"], "incomplete")
        run.assert_not_called()

    def test_rejected_before_instance_start_and_not_part_of_normal_boot(self):
        instance = self.root / "new"
        args = ["--instance", str(instance)]
        for state in ("incomplete", "timeout", "unavailable", "unverified"):
            with patch.object(host_check, "_check_delivery", return_value={"state": state}), \
                    patch.object(host_check, "legacy_controls_ready", side_effect=AssertionError), \
                    patch.object(ship, "workspaces") as servers, redirect_stdout(StringIO()) as output:
                self.assertEqual(ship.main(args + ["--health-probe"]), 1)
                self.assertEqual(output.getvalue(), "SHIP_HEALTH_TIMEOUT_DELIVERY\n" if state == "timeout" else "")
                servers.assert_not_called()
                self.assertFalse(instance.exists())
        with patch.object(host_check, "_check_delivery", side_effect=AssertionError), \
                patch.object(ship, "workspaces", side_effect=StopIteration), self.assertRaises(StopIteration):
            ship.main(args)


class Selected(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.commit = "d" * 40
        self.plan = dict(active=self.commit, state="verified", binding=b"private")
        self.inspect = self.enterContext(patch.object(ship_handoff, "inspect", return_value=self.plan))
        self.slot = self.enterContext(patch.object(ship_handoff, "ExistingStore")).return_value.slot
        self.slot.return_value = self.root / self.commit
        self.probe = self.enterContext(patch.object(host_check, "_check_delivery", return_value={
            "state": "verified", "scope": "local_synthetic", "connection": "not_checked",
            "check": "studio_delivery_v1"}))
        self.enterContext(patch.object(host_check, "_check_core", side_effect=AssertionError))
        self.out = self.enterContext(redirect_stdout(StringIO()))

    def test_no_implicit_grant_or_trial(self):
        self.assertEqual(ship_handoff.check_tools(self.root, lambda _: "", delivery=True), 2)
        self.inspect.return_value = {"state": "unresolved"}
        self.assertEqual(ship_handoff.check_tools(self.root, Mock(side_effect=AssertionError), delivery=True), 1)
        self.probe.assert_not_called()
        self.slot.assert_not_called()

    def test_selected_only_and_no_supervisor_claim(self):
        self.assertEqual(ship_handoff.check_tools(self.root, lambda _: "CHECK", delivery=True), 0)
        self.slot.assert_called_once_with(self.commit)
        self.probe.assert_called_once_with(self.root / self.commit / "code")
        self.assertEqual(self.inspect.call_count, 3)
        self.assertEqual(json.loads(self.out.getvalue()), {
            "state": "verified", "scope": "local_synthetic", "connection": "not_checked",
            "check": "studio_delivery_v1", "selected": self.commit, "supervisor": "not_checked",
            "activated": False})

    def test_drop_success_after_selection_change(self):
        self.inspect.side_effect = [self.plan, self.plan, dict(self.plan, active="e"*40)]
        self.assertEqual(ship_handoff.check_tools(self.root, lambda _: "CHECK", delivery=True), 1)
        self.assertEqual(json.loads(self.out.getvalue()), {"state": "selection_changed"})
        self.probe.assert_called_once()
