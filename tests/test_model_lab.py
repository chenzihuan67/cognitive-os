from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cognitive_os.model_lab import result_files, read_result
from cognitive_os.queue import JobQueue


class ModelLabTests(unittest.TestCase):
    def test_results_boundary(self):
        with TemporaryDirectory() as temp:
            instance = Path(temp) / "instance.toml"
            folder = instance.parent / "projects/llm_sample"
            folder.mkdir(parents=True)
            name = "sample-" + "a"*32 + ".json"
            (folder / name).write_text("{}", encoding="utf-8")
            self.assertEqual(result_files(instance), [name])
            self.assertEqual(read_result(instance, name), "{}")
            with self.assertRaises(ValueError):
                read_result(instance, "../../instance.toml")

    def test_expected_job_keeps_fifo(self):
        import sys
        with TemporaryDirectory() as temp:
            instance = Path(temp) / "instance.toml"
            instance.write_text('schema_version = 1\n[projects.test]\nruntime = "external"\nworkspace = "projects/test"\n', encoding="utf-8")
            queue = JobQueue(instance)
            first = queue.enqueue("test", [sys.executable, "-c", "pass"])
            second = queue.enqueue("test", [sys.executable, "-c", "pass"])
            self.assertIsNone(queue.claim(second))
            self.assertEqual(queue.claim(first)["id"], first)
            queue.finish(first, "succeeded", 0)
            self.assertEqual(queue.claim(second)["id"], second)
