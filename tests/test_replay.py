import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import replay
import review


def sh(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class PickTests(unittest.TestCase):
    def test_split_files_keeps_hidden_tests_and_code(self):
        tests, code = replay.split_files(["tools/tests/test_a.py", "tools/a.py", "docs/x.png", "scripts/b.gd"],
                                         ["tools/tests/test_*.py"])
        self.assertEqual(tests, ["tools/tests/test_a.py"])
        self.assertEqual(code, ["tools/a.py", "scripts/b.gd"])

    def test_spec_drops_the_factory_plan_and_acceptance_results(self):
        body = "Do X.\n\n## Acceptance\n`uv run pytest`\n\n## Local model plan\nstep 1\n"
        self.assertEqual(replay.spec_text(body), "Do X.\n\n## Acceptance\n`uv run pytest`")
        self.assertEqual(replay.spec_text("A\n## Acceptance (run by the factory at abc123)\n**PASS**"), "A")

    def test_check_command_fills_in_the_tests(self):
        self.assertEqual(replay.check_command(["t/a.py", "t/b.py"], "uv run pytest -q {tests}"),
                         "uv run pytest -q t/a.py t/b.py")


class PromptTests(unittest.TestCase):
    TASK = {"key": "AB-7", "spec": "Title: x\n\nDo X."}

    def setUp(self):
        patch = mock.patch.object(review, "BACKEND", "github")  # replay runs GitHub projects only
        patch.start()
        self.addCleanup(patch.stop)

    def test_replay_mark_replaces_the_lane_mark(self):
        text = replay.prompt(self.TASK, lessons=False)
        self.assertNotIn(review.LANE_MARK, text)
        self.assertIn(replay.REPLAY_MARK, text)
        self.assertIn("Do X.", text)

    def test_lessons_switch_ignores_the_holdout_arm(self):
        with mock.patch.object(review, "project_lessons", return_value="\n\nLESSON ONE"):
            self.assertIn("LESSON ONE", replay.prompt(self.TASK, lessons=True))
            self.assertNotIn("LESSON ONE", replay.prompt(self.TASK, lessons=False))
        self.assertEqual(review.lessons_text.__module__, "review")


    def test_shown_tests_are_named_in_the_prompt(self):
        task = dict(self.TASK, tests=["t/test_a.py"])
        with mock.patch.object(replay, "SHOW_TESTS", True):
            self.assertIn("t/test_a.py", replay.prompt(task, lessons=False))
            self.assertTrue(replay.config_label("l", "m", True).endswith(":tests-shown"))
        with mock.patch.object(replay, "SHOW_TESTS", False):
            self.assertNotIn("t/test_a.py", replay.prompt(task, lessons=False))


class SandboxTests(unittest.TestCase):
    def test_builder_env_is_logged_out_of_github(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "t", "GITHUB_TOKEN": "t"}):
            env = replay.sandbox_env("/tree", "/empty")
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertEqual((env["GH_CONFIG_DIR"], env["PWD"]), ("/empty", "/tree"))
        out = subprocess.run(["git", "config", "--get-urlmatch", "credential.helper", "https://github.com"], env=env,
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(out, "")  # no helper can hand out the keyring's token

    def test_clone_cannot_push_and_tests_come_back(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "src")
            os.makedirs(os.path.join(src, "t"))
            sh("git", "init", "-q", "-b", "main", cwd=src)
            sh("git", "config", "user.email", "x@example.com", cwd=src)
            sh("git", "config", "user.name", "x", cwd=src)
            open(os.path.join(src, "a.py"), "w").write("A = 1\n")
            sh("git", "add", ".", cwd=src)
            sh("git", "commit", "-qm", "base", cwd=src)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=src, capture_output=True, text=True).stdout.strip()
            open(os.path.join(src, "a.py"), "w").write("A = 2\n")
            open(os.path.join(src, "t", "test_a.py"), "w").write("import a\ndef test_a():\n    assert a.A == 2\n")
            sh("git", "add", ".", cwd=src)
            sh("git", "commit", "-qm", "ref", cwd=src)
            ref = subprocess.run(["git", "rev-parse", "HEAD"], cwd=src, capture_output=True, text=True).stdout.strip()
            task = {"key": "AB-1", "base": base, "ref": ref, "tests": ["t/test_a.py"]}
            with mock.patch.object(replay, "SOURCE", src), mock.patch.object(replay, "RUNS", os.path.join(d, "runs")):
                tree = replay.clone_at(base, "run-AB-1")
                self.assertFalse(replay.has_commit(tree, ref))  # the answer is not in the clone
                self.assertEqual(replay.named_commits(dict(task, spec=f"see {ref} and {base}")), [base])
                self.assertFalse(os.path.exists(os.path.join(tree, "t", "test_a.py")))
                push = subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=tree, capture_output=True, text=True)
                self.assertNotEqual(push.returncode, 0)
                os.makedirs(os.path.join(tree, "t"), exist_ok=True)
                open(os.path.join(tree, "t", "test_a.py"), "w").write("def test_a():\n    pass\n")  # a builder "fixed" the test
                replay.put_back_tests(tree, task)
                self.assertIn("a.A == 2", open(os.path.join(tree, "t", "test_a.py")).read())
                check = f"{shlex.quote(sys.executable)} -m pytest -q -p no:cacheprovider {{tests}}"
                self.assertFalse(replay.run_check(tree, task, check)[0])  # the base fails the hidden test
                # another size than "A = 1": in the same second, Python would reuse the stale .pyc
                open(os.path.join(tree, "a.py"), "w").write("A = 2  # fixed\n")
                self.assertTrue(replay.run_check(tree, task, check)[0])
                tree = replay.clone_at(base, "run-AB-1")
                replay.show_tests(tree, task)
                self.assertTrue(os.path.exists(os.path.join(tree, "t", "test_a.py")))
                self.assertEqual(replay.git("status", "--porcelain", cwd=tree).stdout, "")
                self.assertFalse(replay.has_commit(tree, ref))

    @unittest.skipUnless(shutil.which("bwrap"), "needs bubblewrap")
    def test_sandbox_hides_the_factory_home_and_keeps_the_clone(self):
        with tempfile.TemporaryDirectory(dir=os.path.expanduser("~")) as d:
            home, other = os.path.join(d, "home"), os.path.join(d, "checkout")
            tree, box = os.path.join(home, "replay-runs", "run-AB-1"), os.path.join(home, "replay-runs", "box")
            for path in (tree, box, other, os.path.join(home, "repo")):
                os.makedirs(path)
            for path in (tree, other, os.path.join(home, "repo")):
                open(os.path.join(path, "answer.txt"), "w").write("x")
            with mock.patch.multiple(replay, HOME=home, SOURCE=os.path.join(home, "repo"), HIDE=[other]):
                cmd = replay.sandbox(tree, box)
            probe = subprocess.run(cmd + ["true"], capture_output=True, text=True)
            if probe.returncode:
                self.skipTest("bubblewrap cannot start here: " + probe.stderr.strip()[-120:])
            seen = subprocess.run(cmd + ["find", d, "-name", "answer.txt"], capture_output=True, text=True).stdout.split()
            self.assertEqual(seen, [os.path.join(os.path.realpath(tree), "answer.txt")])

    def test_no_bubblewrap_no_replay(self):
        with mock.patch.object(shutil, "which", return_value=None), self.assertRaises(SystemExit):
            replay.sandbox("/tree", "/box")


class ScoreTests(unittest.TestCase):
    def test_summary_counts_the_latest_run_of_each_task_in_the_newest_suite(self):
        rows = [{"suite": "s1", "config": "c", "task": "A", "passed": True},
                {"suite": "s2", "config": "c", "task": "A", "passed": False},
                {"suite": "s2", "config": "c", "task": "A", "passed": True},
                {"suite": "s2", "config": "c", "task": "B", "passed": False},
                {"suite": "s2", "config": "d", "task": "A", "passed": False}]
        self.assertEqual(replay.summary(rows), {"c": (1, 2), "d": (0, 1)})

    def test_done_before_skips_tasks_this_config_already_ran(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.jsonl")
            with open(path, "w") as f:
                f.write(json.dumps({"suite": "s", "config": "c", "task": "A"}) + "\n")
                f.write(json.dumps({"suite": "old", "config": "c", "task": "B"}) + "\n")
            with mock.patch.object(replay, "RESULTS", path):
                self.assertEqual(replay.done_before("c", "s"), {"A"})

    def test_until_ends_a_night_run_in_the_morning_only(self):
        at = lambda h, m: datetime.datetime(2026, 12, 17, h, m)
        self.assertFalse(replay.past("05:30", at(22, 5)))
        self.assertFalse(replay.past("05:30", at(3, 0)))
        self.assertTrue(replay.past("05:30", at(5, 31)))
        self.assertFalse(replay.past("", at(5, 31)))
        self.assertTrue(replay.past("21:00", at(21, 30)))


if __name__ == "__main__":
    unittest.main()
