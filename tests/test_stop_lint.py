"""The Stop hook runs the quick PR check when a Claude builder wants to finish (owner 2026-12-20)."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

import stop_lint

TREE = "/Users/x/.cyrus/worktrees/PLA-12"
HEAD = "a" * 40
PR = {"number": 7, "url": "https://github.com/o/r/pull/7", "isDraft": False, "state": "OPEN", "headRefOid": HEAD}


def done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


class StopLint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in (("STATE", tmp.name), ("REPOS", "o/r,o/other")):
            patch = mock.patch.object(stop_lint, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def stop(self, cwd=TREE, pr=None, lint=None, head=HEAD, session="s1"):
        self.calls = []
        answers = {"gh": pr or done(out=json.dumps(PR)), "git": done(out=head + "\n"), "lint": lint or done()}

        def run(cmd, **kw):
            self.calls.append((cmd, kw))
            return answers[cmd[0] if cmd[0] in ("gh", "git") else "lint"]
        err = io.StringIO()
        with mock.patch.object(stop_lint.subprocess, "run", run), redirect_stderr(err):
            code = stop_lint.main(io.StringIO(json.dumps({"cwd": cwd, "session_id": session})))
        return code, err.getvalue()

    def test_a_session_outside_the_factory_worktrees_runs_nothing(self):
        self.assertEqual(self.stop(cwd="/Users/x/dev/Forgewright"), (0, ""))
        self.assertEqual(self.calls, [])

    def test_findings_send_the_builder_back(self):
        code, err = self.stop(lint=done(1, "- No head SHA in PR body.\n"))
        self.assertEqual(code, 2)
        self.assertIn("No head SHA in PR body.", err)
        cmd, kw = next(c for c in self.calls if c[0][0] not in ("gh", "git"))
        self.assertEqual(cmd[-4:], ("--pr", "7", "--repo", "o/r"))
        self.assertEqual(kw["cwd"], TREE)
        self.assertIn("this repo", kw["env"]["FACTORY_TARGETED_TESTS"])  # not another project's test command

    def test_a_clean_pr_lets_the_builder_stop(self):
        self.assertEqual(self.stop(), (0, ""))

    def test_no_pr_a_draft_or_a_merged_pr_lets_the_builder_stop(self):
        for pr in (done(1, err="no pull requests found for branch \"x\""),
                   done(out=json.dumps({**PR, "isDraft": True})),
                   done(out=json.dumps({**PR, "state": "MERGED"}))):
            self.assertEqual(self.stop(pr=pr, lint=done(1, "- bad\n")), (0, ""))

    def test_a_repo_that_is_not_a_lane_is_not_checked(self):
        other = done(out=json.dumps({**PR, "url": "https://github.com/o/tool/pull/7"}))
        self.assertEqual(self.stop(pr=other, lint=done(1, "- bad\n")), (0, ""))

    def test_an_unpushed_commit_sends_the_builder_back(self):
        code, err = self.stop(head="b" * 40)
        self.assertEqual(code, 2)
        self.assertIn("not the PR head", err)

    def test_a_check_that_cannot_run_says_so_and_does_not_block(self):
        for kw in ({"pr": done(1, err="HTTP 502")}, {"lint": done(1, err="Traceback: boom")}):
            code, err = self.stop(**kw)
            self.assertEqual(code, 1)
            self.assertIn("could not run", err)

    def test_a_session_is_sent_back_three_times_at_most(self):
        bad = done(1, "- bad\n")
        self.assertEqual([self.stop(lint=bad)[0] for _ in range(4)], [2, 2, 2, 1])
        self.assertEqual(self.stop(lint=bad, session="s2")[0], 2)


if __name__ == "__main__":
    unittest.main()
