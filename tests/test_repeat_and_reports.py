"""The factory keeps a builder's whole report, warns about a repeated failure, and can check a report before the PR."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import pr_lint
import review

SHA = "abc1234def5678abc1234def5678abc1234def56"
NOISE = ("warning: Invalid \"unsandboxed\" permission rules found; they are ignored and grant nothing:\n"
         "  ~/.gemini/config/config.json:\n    • unsandboxed(python3 -c \"\n## not a heading\nprint('x')\n\")\n\n"
         "Fix: replace \"unsandboxed\" with \"command\" (e.g. command(git status)), or remove the rule.\n"
         "root agent idle; waiting up to 1h30m0s for 1 background task(s)\n")
REPORT = (f"### What was tested (head `{SHA[:9]}`)\n- `swift test --filter A`: 5 passed at {SHA}\n\n## Acceptance checklist\n"
          + "".join(f"- [x] item {n} — evidence: `SomeTests.testNumber{n}` {'detail ' * 40}\n" for n in range(1, 12)))


def body(log):
    return review.agy_pr_text("PLA-7", "Bees", ["PLA-7: add the bees"], log, "m")[1]


class WholeReportTests(unittest.TestCase):
    def test_a_long_report_keeps_its_first_line_and_its_checklist_heading(self):
        """2026-12-21: the last 2500 characters only. The cut dropped the head SHA and the checklist heading, and the
        pre-check then failed the PR for a missing SHA and checklist."""
        self.assertGreater(len(REPORT), 2500)
        text = body(NOISE + "I'm waiting for the tests to finish.\n\n" + REPORT)
        self.assertIn(REPORT.strip(), text)

    def test_tool_warnings_and_progress_talk_before_the_report_are_dropped(self):
        text = body(NOISE + "I'm waiting for the tests to finish.\n\n" + REPORT)
        for junk in ("unsandboxed", "not a heading", "waiting for the tests", "root agent idle"):
            self.assertNotIn(junk, text)

    def test_marked_report_wins_and_an_open_marker_loses_nothing(self):
        self.assertNotIn("chat", body("chat\nBEGIN PR REPORT\nDone: bees.\nEND PR REPORT\nchat"))
        self.assertIn("Done: bees.", body("BEGIN PR REPORT\nDone: bees."))

    def test_a_report_with_no_heading_stays_whole(self):
        self.assertIn("Tapping plays the sound.", body(NOISE + "Tapping plays the sound.\nTested: 3 passed."))

    def test_a_huge_log_is_cut_at_a_line_start(self):
        text = body("\n".join(f"line {n} of the log" for n in range(9000)))
        self.assertLess(len(text), 26000)
        self.assertRegex(text.split("## Summary\n\n")[1], r"^line \d+ of")


def fail(*points, by="claude"):
    return f"**Adversarial review ({by}): FAIL**\n\n- [x] fine: ok\n" + "\n".join(points)


ART1 = "- **blocker** The tank sprite faces the wrong way."
ART2 = "- [ ] Clean poses: two poses have stray specks."


class RepeatWarningTests(unittest.TestCase):
    def test_the_same_kind_twice_names_it_and_shows_the_earlier_points(self):
        note = review.repeat_note([fail(ART1), "a comment", fail(ART2)])
        self.assertIn("art", note)
        self.assertIn("The tank sprite faces the wrong way.", note)
        self.assertNotIn("fine: ok", note)

    def test_pre_check_failures_count_too(self):
        first = fail("- **blocker** Acceptance checklist item 2 is not checked.", by="pre-check")
        self.assertIn("checklist", review.repeat_note([first, fail(
            "- **blocker** Acceptance checklist item 1 has no evidence.", by="pre-check")]))

    def test_no_note_for_one_failure_a_new_kind_or_a_pass_between(self):
        sound = fail("- **major** The sound is too quiet, raise its loudness.")
        passed = "**Adversarial review (claude): PASS**"
        for bodies in ([], [fail(ART1)], [fail(ART1), sound], [fail(ART1), passed, fail(ART2)],
                       [fail("- **major** Odd."), fail("- **major** Strange.")]):
            self.assertEqual(review.repeat_note(bodies), "", bodies)

    def test_the_note_is_short(self):
        self.assertLess(len(review.repeat_note([fail(*[ART1 * 9] * 60), fail(ART2)])), 2600)


class ReportCheckTests(unittest.TestCase):
    def lint(self, *args):
        out = io.StringIO()
        with mock.patch.object(pr_lint, "collect_local", return_value=(SHA, ["a.swift"], "+x\n", "MERGEABLE", {}, {})), \
             mock.patch("scanners.scan", return_value={"block": [], "warn": []}), redirect_stdout(out):
            return pr_lint.main(list(args)), out.getvalue()

    def test_a_run_without_a_report_says_that_the_report_was_not_checked(self):
        code, out = self.lint()
        self.assertEqual(code, 0)
        self.assertIn("not checked", out)

    def test_report_file_is_checked_like_a_pr_body(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md") as f:
            f.write("Done.")
            f.flush()
            code, out = self.lint("--report", f.name)
            self.assertEqual(code, 1)
            self.assertIn("No head SHA", out)
            self.assertNotIn("not checked", out)

    def test_the_builder_prompt_asks_for_a_marked_whole_report(self):
        with mock.patch.object(review, "BACKEND", "linear"), mock.patch.object(review, "lessons_text", return_value=""):
            text = review.builder_prompt("PLA-7", "Do it.")
        for part in ("BEGIN PR REPORT", "--report", "fix round"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
