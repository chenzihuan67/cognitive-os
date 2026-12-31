"""The whole portable entry has one locally guarded personal path."""

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compute_lab import windows_once as app


class StatusBox:
    def __init__(self, status=app.INITIAL, sha=app.FIRST, lost=False):
        self.doc, self.sha, self.lost = status, sha, lost
        self.writes = 0

    def owner(self):
        pass

    def api(self, path, payload=None):
        if payload is None:
            assert path == app.PATH + "?ref=" + app.BRANCH
            data = app.encode(self.doc)
            return {
                "type": "file",
                "encoding": "base64",
                "size": len(data),
                "content": base64.b64encode(data),
                "sha": self.sha,
            }
        assert (
            path == app.PATH
            and payload["branch"] == app.BRANCH
            and payload["sha"] == self.sha
        )
        self.writes += 1
        self.doc = json.loads(base64.b64decode(payload["content"]))
        self.sha = "0" * 40
        if self.lost:
            raise TimeoutError


GOOD = app.receipt(dict.fromkeys(app.KEYS, "pass"))
PART = app.receipt(GOOD["checks"] | {"codex": "unavailable"})


class WindowsOnce(unittest.TestCase):
    def test_no_unbounded_public_fields(self):
        for checks in (
            {},
            GOOD["checks"] | {"account": "pass"},
            GOOD["checks"] | {"acp": "unknown"},
        ):
            with self.assertRaises(ValueError):
                app.receipt(checks)
        for key, val in (
            ("state", "partial"),
            ("raw", "private"),
            ("catalog", "other"),
        ):
            with self.assertRaises(ValueError):
                app.deliver(StatusBox(), GOOD | {key: val})
        self.assertEqual(PART["state"], "partial")

    def test_transport_lost_after_success(self):
        box = StatusBox(lost=True)
        for _ in range(2):
            self.assertTrue(app.deliver(box, GOOD, lambda _: None))
        self.assertEqual(box.writes, 1)

    def test_stale_wrong_owner_changed_or_unrecognized(self):
        denied = StatusBox()
        denied.owner = lambda: (_ for _ in ()).throw(PermissionError())
        for box in (
            denied,
            StatusBox(PART),
            StatusBox({"task": "execute"}),
            StatusBox(sha="1" * 40),
            StatusBox(GOOD | {"raw": "private"}),
        ):
            self.assertFalse(app.deliver(box, GOOD))
            self.assertEqual(box.writes, 0)

    def test_wrong_archive_never_extracted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(ValueError):
                app.install_temp_codex(root, b"invalid")
            self.assertEqual(list(root.iterdir()), [])

    def test_existing_client_only_reused_if_exact(self):
        import hashlib

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "fixture.exe"
            source.write_bytes(b"local-only")
            with (
                patch.object(app, "binary", return_value=str(source)),
                patch.object(app, "CLIENT_SIZE", source.stat().st_size),
                patch.object(
                    app, "CLIENT_SHA", hashlib.sha256(source.read_bytes()).hexdigest()
                ),
                patch.object(app, "fetch", return_value=b"invalid") as fetch,
            ):
                app.install_temp_codex(root)
                fetch.assert_not_called()
                self.assertTrue(app.matches_client(root / "codex.exe"))
                source.write_bytes(b"modified!!")
                with self.assertRaises(ValueError):
                    app.install_temp_codex(root)
                fetch.assert_called_once()

    def test_staging_failure_does_not_skip_gpu(self):
        with (
            patch.object(
                app, "clients", side_effect=OSError("temporary folder locked")
            ),
            patch.object(app, "gpu", return_value=dict.fromkeys(app.GPU, "pass")),
        ):
            checks = app.qualify(False)["checks"]
            self.assertEqual(checks["vram"], "pass")
            self.assertEqual(checks["cleanup"], "fail")
            self.assertEqual(checks["codex"], "unavailable")

    def test_account_hold_does_not_block_local_receipt(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(app, "qualify", return_value=PART) as local,
            patch.object(
                app.direct_echo, "run_direct", side_effect=OSError("private")
            ) as echo,
            patch.object(app, "Mailbox", return_value=StatusBox()) as make,
        ):
            self.assertEqual(app.one_run(Path(temp).resolve(strict=True)), 2)
            local.assert_called_once_with(False)
            echo.assert_called_once_with()
            self.assertEqual(make.return_value.doc, PART)
            self.assertEqual(make.return_value.writes, 1)

    def test_cached_diagnostics_no_restaging(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(app, "qualify", return_value=GOOD) as local,
            patch.object(app.direct_echo, "run_direct", return_value=0),
            patch.object(app, "Mailbox", return_value=StatusBox()) as make,
        ):
            for _ in range(2):
                self.assertEqual(app.one_run(Path(temp).resolve(strict=True)), 0)
            local.assert_called_once_with(False)
            self.assertEqual(make.return_value.writes, 1)
            self.assertEqual(
                json.loads((Path(temp) / "windows-once.json").read_bytes()), GOOD
            )

    def test_offline_no_accounts_no_gpu_no_real_mailbox(self):
        from contextlib import nullcontext

        with (
            patch.object(sys, "argv", ["entry", "--smoke"]),
            patch.object(app, "clients", return_value=nullcontext()),
            patch.object(app.direct_echo, "run_direct") as echo,
            patch.object(app, "gpu") as gpu,
            patch.object(app, "Mailbox") as box,
            patch.object(
                app, "development", return_value=dict.fromkeys(app.DEV, "pass")
            ),
            patch.object(app, "recovery", return_value={"recovery": "pass"}),
            patch.object(app, "loopback", return_value={"agy_mcp": "pass"}),
            patch.object(app, "offline", return_value={"offline_ab": "pass"}),
        ):
            self.assertEqual(app.main(), 0)
            for item in (echo, gpu, box):
                item.assert_not_called()

    def test_independent_groups_continue(self):
        from contextlib import nullcontext

        with (
            patch.object(app, "clients", return_value=nullcontext()),
            patch.object(app, "development", side_effect=RuntimeError("private")),
            patch.object(app, "recovery", return_value={"recovery": "pass"}),
            patch.object(app, "loopback", return_value={"raw": "private"}),
            patch.object(app, "offline", return_value={"offline_ab": "pass"}),
            patch.object(app, "gpu", return_value=dict.fromkeys(app.GPU, "pass")),
        ):
            report = app.qualify(False)
            self.assertEqual(report["state"], "partial")
            self.assertEqual(report["checks"]["agy_mcp"], "fail")
            self.assertEqual(report["checks"]["vram"], "pass")
            self.assertEqual(report["checks"]["recovery"], "pass")
            self.assertNotIn("private", str(report))
