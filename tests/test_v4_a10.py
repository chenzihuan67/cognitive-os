import io
import json
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import patch

from tests import probe_v4_a10 as probe


class A10(TestCase):
    def setUp(self):
        self.device = dict(name="NVIDIA GeForce RTX 3090", index=0, driver_version="550.12",
                           temperature_c=45, memory_total_mib=24576, memory_free_mib=0)

    def test_default_does_not_probe(self):
        with patch.object(probe.inventory, "probe_nvidia") as observe, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(probe.main([]), 0)
            observe.assert_not_called()
            data = json.loads(out.getvalue())
            self.assertEqual((data["probe"], data["e3"]), ("not_run", "unverified"))

    def test_windows_runtime_boundary_and_allowlist(self):
        rows = [self.device, dict(self.device, index=1, name="NVIDIA GeForce RTX 3090 Ti"),
                dict(self.device, index=2, name="private-path")]
        for minor, expected in [(12, "requires_313"), (13, "version_only")]:
            with patch.object(probe.os, "name", "nt"), patch.object(probe.sys, "version_info", (3, minor, 1)):
                result = probe.summary(dict(status="ok", devices=rows, host="private-path"))
            self.assertNotIn("private-path", json.dumps(result))
            self.assertEqual((result["integrated_runtime"], result["e3"]), (expected, "unverified"))
            self.assertEqual(result["targets"], [dict(index=0, model="RTX 3090", memory_total_mib=24576,
                                                       memory_free_mib=0, temperature_c=45, driver="550.12")])

    def test_failed_ambiguous_and_partial(self):
        for rows in ([], [self.device, self.device], [None], [dict(self.device, index=True)]):
            result = probe.summary(dict(status="ok", devices=rows))
            self.assertEqual((result["probe"], result["targets"]), ("probe_failed", []))
        bad = dict(self.device, temperature_c=float("nan"), memory_free_mib=99999, driver_version="private-path")
        row, = probe.summary(dict(status="ok", devices=[bad]))["targets"]
        for key in ("temperature_c", "memory_free_mib", "driver"):
            self.assertIsNone(row[key])
        self.assertEqual(probe.summary(dict(status="not_found"))["probe"], "not_found")

    def test_explicit_observation_only_with_mocked_host(self):
        with patch.object(probe.os, "name", "nt"), patch.object(probe.inventory, "probe_nvidia") as observe:
            for rows, code in (([self.device], 0), ([], 1)):
                observe.return_value = dict(status="ok", devices=rows)
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(probe.main(["--probe-nvidia"]), code)
                self.assertEqual(json.loads(out.getvalue())["e3"], "unverified")
            self.assertEqual(observe.call_count, 2)
