"""The Mac (Linear) lanes learn too: the reviewer reads the lessons, and supervise.py runs a daily retro per lane."""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

import review
import supervise


class LinearReviewerReadsLessons(unittest.TestCase):
    def test_linear_prompt_has_reviewer_lessons(self):
        with mock.patch.object(review, "BACKEND", "linear"), \
                mock.patch.object(review, "lessons_text", lambda roles=(), intro="", key="": f"\n{intro}\nLESSON {roles}\n"):
            p = review.prompt("PLA-1", "spec", 5, "body", "title")
        self.assertIn("LESSON ('reviewer',)", p)


class MacRetro(unittest.TestCase):
    def test_one_lane_retro_a_day(self):
        seen = {}
        repos = {"app": "state.json", "two": "state-two.json"}
        self.assertEqual(supervise.retro_lane(repos, "docs/lessons.md", seen, 1000.0), "app")
        self.assertEqual(supervise.retro_lane(repos, "docs/lessons.md", seen, 1001.0), "two")
        self.assertIsNone(supervise.retro_lane(repos, "docs/lessons.md", seen, 1002.0))
        self.assertEqual(supervise.retro_lane(repos, "docs/lessons.md", seen, 1000.0 + 86400), "app")

    def test_no_lessons_file_no_retro(self):
        self.assertIsNone(supervise.retro_lane({"app": "state.json"}, "", {}, 1000.0))

    def test_retro_prompt_names_lane_files(self):
        p = supervise.retro_prompt("app", "state-two.json", "docs/lessons.md", "trend", "scores")
        for part in ("app", "review-two.log", "docs/lessons.md", "trend", "scores"):
            self.assertIn(part, p)

    def test_retro_learns_from_more_than_failed_reviews(self):
        """Owner 2026-12-14 ("learn even more"): red mains, heal and stuck-builder events, supervisor fixes and
        owner PR comments are failures too. Lessons seen in other lanes are shared."""
        p = supervise.retro_prompt("app", "state-two.json", "docs/lessons.md", "trend", "scores")
        for part in ("main is red", "heal:", "supervisor", "owner", "other lanes"):
            self.assertIn(part, p)

    def test_supervisor_prompt_uses_the_install_bot_handle(self):
        import os, subprocess, sys
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = subprocess.run([sys.executable, "-c", "import sys; sys.path[:0]=['mac']; import supervise; print(supervise.PROMPT)"],
                           cwd=root, capture_output=True, text=True, env={**os.environ, "FACTORY_BOT_LOGIN": "shopbot"})
        self.assertIn("@shopbot [agent=claude]", r.stdout, r.stderr[-300:])


class IdleLaneRetro(unittest.TestCase):
    """A lane with no work since the last retros has nothing to teach: skip the claude run, and say so in the log."""
    NOW = time.mktime(time.strptime("2026-12-21 10:00:00", "%Y-%m-%d %H:%M:%S"))

    def test_only_housekeeping_lines_is_idle(self):
        lines = ["12-15 15:58:55 dispatched PLA-1 to codex (m)",
                 "12-20 20:36:59 refreshed Linear token",
                 "12-20 08:41:18 ALARM App factory: disk almost full",
                 "12-20 09:00:00 linear step: <urlopen error [Errno 65] No route to host>",
                 "12-21 09:03:03 heal: killed older duplicate session 99",
                 "12-20 09:57:28 heal: PLA-2 is parked or closed, killed its session 5"]
        self.assertTrue(supervise.lane_idle(lines, 0, self.NOW))

    def test_any_other_recent_line_is_work(self):
        for text in ("main is red at abc", "review PR #3 (PLA-1): fail by claude", "heal: PLA-1 ended with no PR",
                     "dispatched PLA-1 to codex (m)", "a line nobody knows yet"):
            self.assertFalse(supervise.lane_idle(["12-20 11:00:00 " + text], 0, self.NOW), text)

    def test_year_change_keeps_yesterdays_work(self):
        now = time.mktime(time.strptime("2027-01-01 08:00:00", "%Y-%m-%d %H:%M:%S"))
        self.assertFalse(supervise.lane_idle(["12-31 20:00:00 main is red at abc"], 0, now))

    def test_a_touched_pr_or_a_failed_check_is_not_idle(self):
        self.assertFalse(supervise.lane_idle([], 1, self.NOW))
        self.assertFalse(supervise.lane_idle([], None, self.NOW))

    def test_failed_gh_is_unknown_not_zero(self):
        with mock.patch.object(supervise.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="")):
            self.assertIsNone(supervise.touched_prs("app", self.NOW))
        with mock.patch.object(supervise.subprocess, "run", return_value=mock.Mock(returncode=0, stdout='[{"number": 3}]')):
            self.assertEqual(supervise.touched_prs("app", self.NOW), 1)

    def run_lane(self, line):
        root = tempfile.mkdtemp()
        with open(os.path.join(root, "review-app.log"), "w") as f:
            f.write(line + "\n")
        log = os.path.join(root, "supervise.log")
        with mock.patch.object(supervise, "HERE", root), mock.patch.object(supervise, "LOG", log), \
                mock.patch.object(supervise, "REPOS", {"app": "state-app.json"}), \
                mock.patch.object(supervise, "touched_prs", return_value=0), \
                mock.patch.object(supervise.head, "command", return_value=(["true"], "")), \
                mock.patch.object(supervise.subprocess, "run", return_value=mock.Mock(stdout="ok", stderr="")) as run, \
                mock.patch.dict(sys.modules, {"ghstatus": mock.MagicMock()}):
            supervise.run_retro("app", self.NOW)
        return run.called, open(log).read()

    def test_idle_lane_starts_no_claude_and_logs_it(self):
        called, log = self.run_lane("12-20 20:36:59 refreshed Linear token")
        self.assertFalse(called)
        self.assertIn("daily retro skipped: app", log)

    def test_busy_lane_still_gets_its_retro(self):
        called, log = self.run_lane("12-21 08:00:00 main is red at abc")
        self.assertTrue(called)
        self.assertIn("daily retro: app", log)


class BuilderLessonsInIssueFile(unittest.TestCase):
    """Builders started by Cyrus get the lessons from the harness (.factory/ISSUE.md), not from the repo's AGENTS.md."""

    def test_issue_file_has_builder_lessons(self):
        import os
        import tempfile
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "PLA-9"))
        issue = {"identifier": "PLA-9", "title": "t", "description": "d", "comments": {"nodes": []}}
        with mock.patch.object(review, "lessons_text", lambda roles=(), intro="", key="": f"\n{intro}\nLESSON {roles}\n"):
            path = review.write_issue_files([issue], roots=(root,))[0]
        text = open(path).read()
        self.assertIn("LESSON ('builder',)", text)

    def test_no_lessons_no_section(self):
        import os
        import tempfile
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "PLA-9"))
        issue = {"identifier": "PLA-9", "title": "t", "description": "d", "comments": {"nodes": []}}
        with mock.patch.object(review, "lessons_text", lambda roles=(), intro="", key="": ""):
            path = review.write_issue_files([issue], roots=(root,))[0]
        self.assertNotIn("Lessons", open(path).read())


class MainGateStatus(unittest.TestCase):
    """The factory records each main gate result on the commit (a GitHub status), so no agent records gate runs."""

    def test_summary_has_totals(self):
        log = "Test Suite 'All tests' passed\n Executed 75 tests, with 1 test skipped and 0 failures (0 unexpected)\n"
        self.assertEqual(review.gate_summary("green", log), "main gate green: Executed 75 tests, with 1 test skipped and 0 failures")

    def test_summary_shows_failing_totals_over_later_green_ones(self):
        # 2026-12-12: unit tests failed 1, then a later UI suite passed 6; the status said "6 tests, with 0 failures".
        log = (" Executed 453 tests, with 1 test skipped and 1 failure (0 unexpected) in 171.6 seconds\n"
               " Executed 6 tests, with 0 failures (0 unexpected) in 56.0 seconds\n")
        self.assertEqual(review.gate_summary("red", log), "main gate red: Executed 453 tests, with 1 test skipped and 1 failure")

    def test_summary_without_totals(self):
        self.assertEqual(review.gate_summary("red", "boom"), "main gate red")


class SupervisorKeepsForgewrightClean(unittest.TestCase):
    def test_prompt_says_forgewright_is_public(self):
        # 2026-12-12: a woken supervisor merged Forgewright PR #1 with the owner's email as author and a private project name.
        self.assertIn("Forgewright is a public repo", supervise.PROMPT)
        self.assertIn("noreply", supervise.PROMPT)


class GitHubSupervisorKeepsForgewrightClean(unittest.TestCase):
    def test_prompts_say_forgewright_is_public(self):
        # 2026-12-12: an agent with no git identity could borrow a product repo's (private) one.
        import supervise_gh
        for text in (supervise_gh.PROMPT, supervise_gh.RETRO):
            self.assertIn("Forgewright is a public repo", text)
            self.assertIn("never borrow another repo's identity", text)
        self.assertIn("never borrow another repo's identity", supervise.RETRO)


class RepoListTests(unittest.TestCase):
    def test_an_entry_with_no_state_file_is_reported_not_dropped(self):
        """Redgrain was listed as owner/repo, so it had no retro and no stuck-PR check, and nothing said so."""
        repos, bad = supervise.parse_repos("app:state.json, own/grain ,two:state-two.json,")
        self.assertEqual(repos, {"app": "state.json", "two": "state-two.json"})
        self.assertEqual(bad, ["own/grain"])
        problems = supervise.setting_problems(bad)
        self.assertEqual(len(problems), 1)
        self.assertIn("own/grain", problems[0])
        self.assertIn("FACTORY_SUPERVISE_REPOS", problems[0])
        self.assertEqual(supervise.setting_problems([]), [])


class ReviewerSummaryTests(unittest.TestCase):
    def test_reviewer_lines_summarizes_recent_fail_rates(self):
        now = 1_800_000_000
        rows = [
            [now - 100, "codex", "claude", "fail", ["tests"]],
            [now - 200, "codex", "claude", "fail", ["ui"]],
            [now - 300, "antigravity", "claude", "pass", []],
            [now - 10 * 86400, "codex", "claude", "pass", []],
        ]
        line = supervise.reviewer_lines(rows, now)
        self.assertIn("codex 100% fail (2/2)", line)
        self.assertIn("antigravity 0% fail (0/1)", line)
        self.assertEqual(supervise.reviewer_lines([], now), "")
