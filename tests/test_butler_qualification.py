"""Deterministic protocol acceptance is not model or device qualification."""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from cognitive_os.butler.contract import SCHEMAS
from cognitive_os.butler.owner import sha
from cognitive_os.butler.qualification import qualify, SUITE


class Qualification(unittest.TestCase):
    def test_loopback_full_suite(self):
        result=qualify()
        self.assertTrue(result["passed"])
        self.assertEqual(result["suite"],SUITE)
        self.assertEqual(result["contract_sha256"],sha(SCHEMAS))
        self.assertEqual(result["tool_count"],len(SCHEMAS))
        self.assertEqual({t for r in result["cases"] for t in r["tools"]},set(SCHEMAS))
        self.assertEqual([(r["name"],r["calls"]) for r in result["cases"]],
                         [("simple_contract",10),("successful_report",2),("missing_amount",2),
                          ("queued_revocation",3),("scope_denial",3),("experience_retraction",3)])
        self.assertTrue(all(r["restart_checked"] and r["passed"] for r in result["cases"]))
        self.assertTrue(result["synthetic_driver"])
        for field in ("model_qualified","os_isolation_verified","inference","real_device_verified"):
            self.assertIs(result[field],False)
        self.assertEqual(result["authority"],"none")
        self.assertEqual([r["reason"] for r in result["cases"][4]["outcomes"]],
                         ["scope_or_conflict","invalid","scope_or_conflict"])
        self.assertEqual(result,qualify()) # no per-run identifiers or volatile timings

    def test_cli_report(self):
        p=subprocess.run([sys.executable,"-m","cognitive_os.butler","qualify-synthetic",
                          "--transport","loopback"],capture_output=True,text=True,timeout=30,check=True)
        value=json.loads(p.stdout)
        self.assertTrue(value["passed"])
        self.assertFalse(value["model_qualified"])
        self.assertNotIn("BUTLER_TOKEN",p.stdout)

    def test_unexpected_result_fails_closed_and_disposable_state_removed(self):
        from cognitive_os.butler.qualification import create
        roots=[]
        def track(root,goal):
            roots.append(root)
            return create(root,goal)
        with patch("cognitive_os.butler.qualification.create",side_effect=track), \
             patch("cognitive_os.butler.qualification.exchange",return_value={
                 "contract_version":True,"outcome":"ok","reason":"observed"}):
            with self.assertRaises(ValueError):
                qualify()
        self.assertTrue(roots)
        self.assertTrue(all(not root.exists() for root in roots))

    def test_arbitrary_transport_not_allowed(self):
        with self.assertRaises(ValueError):
            qualify("external")

if __name__=="__main__":
    unittest.main()
