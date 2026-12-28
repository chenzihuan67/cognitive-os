"""Second half of the temporary Studio tests. Keep original test IDs."""

from project_lab import test_studio_review as review


def load_tests(loader, tests, pattern):
    for case in review._PANEL_CASES:
        tests.addTests(loader.loadTestsFromTestCase(case))
    return tests
