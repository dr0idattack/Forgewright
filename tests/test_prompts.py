"""Unit tests for shared prompt and backend-capability helpers (prompts.py)."""
import unittest

import prompts


class BackendCapabilitiesTests(unittest.TestCase):
    def test_capabilities_by_backend(self):
        gh = prompts.capabilities("github")
        lin = prompts.capabilities("linear")
        self.assertTrue(gh["supports_labels"])
        self.assertFalse(gh["uses_cyrus"])
        self.assertTrue(gh["records_doing"])
        self.assertFalse(lin["supports_labels"])
        self.assertTrue(lin["uses_cyrus"])
        self.assertFalse(lin["records_doing"])


class SharedPromptsTests(unittest.TestCase):
    def test_builder_prompt_linear_and_github(self):
        gh = prompts.builder_prompt(
            "github", "DR-12", "Fix crash", repo="owner/repo",
            lane_mark="forgewright-lane:demo", lessons="",
            github_rule="GH_RULE", linear_rule="LIN_RULE",
        )
        self.assertIn("[forgewright-lane:demo]", gh)
        self.assertIn("GitHub issue DR-12 (owner/repo)", gh)
        self.assertIn("GH_RULE", gh)
        self.assertIn("BEGIN PR REPORT", gh)
        self.assertIn("pr_lint.py", gh)
        self.assertIn("verbatim", gh)

        lin = prompts.builder_prompt(
            "linear", "PLA-12", "Fix crash", repo="owner/repo",
            lane_mark="forgewright-lane:app", lessons="",
            github_rule="GH_RULE", linear_rule="LIN_RULE",
        )
        self.assertIn("Linear issue PLA-12", lin)
        self.assertIn("LIN_RULE", lin)
        self.assertIn("pr_lint.py --report .factory/REPORT.md", lin)

    def test_leftover_message_formats_by_backend(self):
        self.assertEqual(
            prompts.leftover_message("linear", "PLA-9", "Add sound"),
            "PLA-9: Antigravity changes (committed by the factory)",
        )
        self.assertEqual(
            prompts.leftover_message("github", "DR-42", "M2-03: Add tavern"),
            "M2-03 (#42): Add tavern",
        )
        self.assertEqual(
            prompts.leftover_message("github", "DR-42", "Plain title"),
            "DR-42 (#42): Plain title",
        )

    def test_whole_report_and_report_only_fix_ready(self):
        log = "noise\nBEGIN PR REPORT\nAll checks passed.\nEND PR REPORT\ntrailer"
        self.assertEqual(prompts.whole_report(log), "All checks passed.")
        pr = {"headRefOid": "abc123"}
        self.assertTrue(prompts.report_only_fix_ready("github", pr, log, []))
        self.assertFalse(prompts.report_only_fix_ready("github", pr, log, ["abc123"]))
        self.assertFalse(prompts.report_only_fix_ready("linear", pr, log, []))
        blocked_log = "BEGIN PR REPORT\nBLOCKED: missing asset\nEND PR REPORT"
        self.assertFalse(prompts.report_only_fix_ready("github", pr, blocked_log, []))

    def test_whole_report_of_an_interrupted_run_is_empty(self):
        # A side-lane job stopped as hung left only its talk and exit noise; the PR body showed it as the summary.
        log = ("Now running the tests, waiting on the simulator lock.\n"
               "terminating 1 background task(s) on exit\nerror: interrupted\n")
        self.assertEqual(prompts.whole_report(log), "")
        marked = "BEGIN PR REPORT\n## Summary\nDone.\nEND PR REPORT\nterminating 1 background task(s) on exit\nerror: interrupted"
        self.assertEqual(prompts.whole_report(marked), "## Summary\nDone.")

    def test_blocked_reason(self):
        self.assertEqual(prompts.blocked_reason("Notes\nBLOCKED: needs key", "github"), "needs key")
        self.assertEqual(prompts.blocked_reason("Notes\nBLOCKED: needs key", "linear"), "")
