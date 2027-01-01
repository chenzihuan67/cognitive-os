import unittest

from tests.probe_v4_preflight import ROOT, check


class Preflight(unittest.TestCase):
    def test_preflight_requires_reviewed_studio_scripts(self):
        from unittest.mock import patch
        from tests.probe_v4_preflight import check_studio
        check_studio()
        with patch.dict("cognitive_os.host_check._STUDIO_SCRIPTS", {"studio.js": "0"*64}):
            with self.assertRaisesRegex(ValueError, "Studio host"):
                check_studio()

    def test_real_registers_and_invalid_links(self):
        def read(name):
            return (ROOT / "docs" / name).read_text(encoding="utf-8")

        def exists(name):
            return (ROOT / name).is_file()

        self.assertIn("E3=UNVERIFIED", check(read, exists))
        with self.assertRaisesRegex(ValueError, "missing evidence"):
            check(read, lambda name: exists(name) and name != "tests_browser/v4_goals.py")
        for key in "ABD":
            with self.subTest(journey=key):
                file = "research/V4-PREFLIGHT.md"
                row, = (line for line in read(file).splitlines() if line.startswith("|" + key + " "))
                cells = row.split("|")
                tasks = cells[2].split(",")
                tasks.remove("49")
                cells[2] = ",".join(tasks)
                with self.assertRaisesRegex(ValueError, "missing reserved workspace check " + key):
                    check(lambda name: read(name).replace(row, "|".join(cells))
                          if name == file else read(name), exists)
        first, = (line for line in read("research/V4-CROSS-47.md").splitlines() if line.startswith("|01|"))
        links = first.split("|")[3]
        for file, original, replacement in (
                ("V4-CROSS-47.md", "|47|", "|48|"),
                ("V4-CROSS-47.md", f"|{links}|E2|", f"|{links}|E3|"),
                ("V4-CROSS-47.md", f"|{links}|", f"|{links},{links}|"),
                ("V4-CROSS-47.md", f"|{links}|", f"|{links},65|"),
                ("V4-CROSS-47.md", "10b CSV", "10z CSV"),
                ("V4-CROSS-47.md", "10b CSV", "10b CSV E1；10b CSV"),
                ("HANDOFF.md", "关联原需求 07,08,15", "关联原需求 08,15"),
                ("V4-R1-47.md", "|47|", "|46|"),
                ("V4-R1-47.md", "|01|", "|01|改名"),
                ("V4-64.md", "|64|", "|65|"),
                ("V4-PREFLIGHT.md", "|01,02,", "|01,01,02,"),
                ("V4-PREFLIGHT.md", ",63,64|", ",63|"),
                ("V4-PREFLIGHT.md", "|A 首次", "|Z 首次"),
                ("V4-PREFLIGHT.md", "|01,02,", "|99,02,"),
                ("E3-WINDOWS-3090-HANDOFF-A10.md", "32–34", "32–33")):
            with self.subTest(file=file, mutation=replacement), self.assertRaises(ValueError):
                check(lambda name: read(name).replace(original, replacement, 1)
                      if name.endswith(file) else read(name), exists)
