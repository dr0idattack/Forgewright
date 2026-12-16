"""Builders see the free scanners' findings in their own pr_lint run, before the PR goes to review (owner 2026-12-15)."""
import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

import pr_lint


def run(scan):
    out = io.StringIO()
    with mock.patch.object(pr_lint, "collect_local", return_value=("abc", ["a.py"], "diff", "MERGEABLE", {}, {})), \
            mock.patch.object(pr_lint, "lint", return_value=[]), \
            mock.patch("scanners.scan", return_value=scan), redirect_stdout(out):
        code = pr_lint.main([])
    return code, out.getvalue()


class ScannersInPrLint(unittest.TestCase):
    def test_a_secret_fails_the_lint(self):
        code, out = run({"block": ["a.py:3 gitleaks: aws key"], "warn": [], "missing": []})
        self.assertEqual(code, 1)
        self.assertIn("gitleaks: aws key", out)

    def test_warnings_are_shown_but_do_not_fail(self):
        code, out = run({"block": [], "warn": ["a.py:5 ruff F401 unused import"], "missing": []})
        self.assertEqual(code, 0)
        self.assertIn("ruff F401", out)
        self.assertIn("changed lines", out)
