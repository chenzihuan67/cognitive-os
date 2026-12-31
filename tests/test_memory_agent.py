from importlib.metadata import version,PackageNotFoundError
import unittest

from cognitive_os.file_workflow import PINS
from cognitive_os.butler.memory_agent_candidate import qualify


def available():
    try:
        return version("openai-agents")=="0.28.0" and version("mcp")=="1.30.0" and all(
            version(name)==wanted for name,wanted in PINS.items())
    except PackageNotFoundError:
        return False


@unittest.skipUnless(available(),"optional combined memory SDK lab not installed")
class ActualMemorySDK(unittest.TestCase):
    def test_actual_differential_and_scope(self):
        result=qualify()
        self.assertEqual(len(result["cases"]),6)
        self.assertTrue(all(case["direct_index_sdk_equal"] for case in result["cases"]))
        for flag in ("read_only_verified","withdrawal_verified","model_write_denied","scope_expansion_denied","budget_enforced"):
            self.assertTrue(result[flag])
        self.assertFalse(result["inference"])
        self.assertFalse(result["claim_truth_verified"])
