"""A test run must not read the factory settings of the shell that started it (2026-12-19: the daily retro ran the
suite with FACTORY_LESSONS_FILE set by supervise.py, and 12 prompt tests failed on a git call)."""
import os
import unittest


class EnvIsolationTest(unittest.TestCase):
    def test_no_factory_setting_reaches_the_tests(self):
        self.assertEqual([k for k in os.environ if k.startswith("FACTORY_")], [])
