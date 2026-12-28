"""GitHub backend lanes (docs/archive/backends-plan.md step 3): the factory starts builders itself, no Cyrus."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the repo root, where the scripts are
sys.path.insert(0, HERE)
import review  # noqa: E402

os.environ["FORGEWRIGHT_NO_POPUPS"] = "1"  # tests never put desktop popups on the owner's screen
os.environ["FORGEWRIGHT_NO_PHONE"] = "1"  # ... nor phone pushes, also under `python -m unittest`, which skips conftest.py


def load_review(project):
    """A fresh copy of review.py with FACTORY_PROJECT=project (module constants are read at import)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    env["FACTORY_PROJECT"] = project
    import importlib
    import projectcfg
    try:
        with mock.patch.dict(os.environ, env, clear=True):
            importlib.reload(projectcfg)  # it reads FACTORY_PROJECT and the project file at import
            spec = importlib.util.spec_from_file_location(f"review_{project}", os.path.join(HERE, "review.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
    finally:
        importlib.reload(projectcfg)  # back to this process's project for the other tests
    # Never touch the live factory's files: start_agy saves state at once on GitHub projects
    # (a test run once replaced ~/.forgewright/demogame/state-demogame.json with a fake job).
    scratch = tempfile.mkdtemp(prefix="gf-test-")
    mod.HOME, mod.STATE, mod.LOCK = scratch, os.path.join(scratch, "state.json"), os.path.join(scratch, "review.lock")
    mod.deliver = _no_mail  # an alarm in a test must not mail the owner or fill the live mail-queue.json
    return mod


def _no_mail(*a, **k):
    raise AssertionError("unit tests must not mail")


class Done:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


def gh_issue(n, labels, desc="Do the thing."):
    return {"id": f"DR-{n}", "identifier": f"DR-{n}", "title": f"M0-0{n}: thing {n}", "description": desc,
            "labels": labels, "state": {"type": "unstarted"}, "delegate": {"id": "factory"},
            "inverseRelations": {"nodes": []}}


class LinearLanesUnchanged(unittest.TestCase):
    def test_linear_project_keeps_its_lanes_and_keys(self):
        self.assertEqual(set(review.SIDE_LANES), {"antigravity", "grok"})
        self.assertEqual(review.issue_key("cyrus/pla-42-fix"), "PLA-42")
        self.assertEqual(review.lane_command("antigravity", "m", "t", effort="high"),
                         review.agy_command("m", "t", effort="high"))
        self.assertEqual(review.lane_command("grok", "grok-4.7", "t"), review.agy_command("grok-4.7", "t"))

    def test_linear_builder_prompt_text_unchanged(self):
        p = review.builder_prompt("PLA-1", "TEXT")
        self.assertTrue(p.startswith("You work on Linear issue PLA-1 in this git worktree. Follow AGENTS.md (red/green TDD;"))
        self.assertIn("never use the iPhone 17 simulator).\n\nTEXT\n\nCommit your work on this branch.", p)
        self.assertIn(review.BUILDER_PR_RULE, p)


class GitHubLanes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def test_config(self):
        r = self.r
        self.assertEqual((r.BACKEND, r.KEY_PREFIX, r.TRACKER_NAME), ("github", "DR", "GitHub"))
        self.assertEqual(set(r.SIDE_LANES), {"opencode", "claude", "antigravity"})
        self.assertEqual(r.GITHUB_LANES["opencode"]["model"], "linuxbox/qwen4-35b-a3b")
        self.assertEqual(r.issue_key("opencode/dr-12"), "DR-12")
        self.assertIsNone(r.issue_key("cyrus/pla-12"))

    def test_lane_commands(self):
        r = self.r
        oc = r.lane_command("opencode", "linuxbox/qwen3.8-flash-next", "PROMPT")
        self.assertEqual(oc, ["timeout", "90m", os.path.expanduser("~/.local/bin/opencode"), "run", "--auto",
                              "-m", "linuxbox/qwen3.8-flash-next", "PROMPT"])
        cl = r.lane_command("claude", "sonnet", "PROMPT")
        self.assertEqual(cl[:6], ["timeout", "90m", r.CLAUDE, "-p", "PROMPT", "--model"])
        self.assertEqual(cl[cl.index("--allowedTools") + 1], "Read,Edit,Write,Grep,Glob,Bash")

    def test_github_prompt(self):
        p = self.r.builder_prompt("DR-5", "TEXT")
        self.assertIn(f"[{self.r.LANE_MARK}] You work on GitHub issue DR-5 (example-owner/demogame)", p)
        self.assertIn("Do not push and do not open a PR", p)
        self.assertNotIn("iPhone", p)

    def test_queue_and_lane_choice(self):
        r = self.r
        issues = [gh_issue(3, ["fx:ready", "owner:claude"]), gh_issue(2, ["fx:ready", "owner:local"]),
                  gh_issue(1, ["fx:backlog", "owner:local"]), gh_issue(4, ["fx:review", "owner:local"])]
        self.assertEqual([i["identifier"] for i in r.github_queue(issues)], ["DR-2", "DR-3"])
        self.assertEqual([r.github_lane(i) for i in issues], ["claude", "opencode", "opencode", "opencode"])

    def test_priority_label_goes_first(self):
        r = self.r
        hot = dict(gh_issue(9, ["fx:ready", "owner:local", "priority:2"]), priority=2)
        issues = [gh_issue(5, ["fx:ready", "owner:local"]), hot, gh_issue(3, ["fx:ready", "owner:local"])]
        self.assertEqual([i["identifier"] for i in r.github_queue(issues)], ["DR-9", "DR-3", "DR-5"])

    def test_start_runs_local_model_with_claude_plan(self):
        r = self.r
        tracker, st, started = mock.Mock(), {}, []
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.dict(r.GITHUB_LANES["opencode"], {"dir": d}), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r, "local_plan", lambda title, desc, key="": "1. Edit `a.gd`. Check: `godot --quit`."), \
             mock.patch.object(r, "review_plan", lambda t, d, p, key="": {"verdict": "approve", "reason": "ok", "plan": "", "question": ""}), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or mock.Mock(pid=4242)):
            r.start_github_work("opencode", [gh_issue(7, ["fx:ready", "owner:local"]),
                                             gh_issue(8, ["fx:ready", "owner:claude"])], st)
        self.assertEqual(len(started), 1)
        cmd = started[0]
        self.assertEqual(cmd[3:7], ["run", "--auto", "-m", "linuxbox/qwen4-35b-a3b"])
        self.assertIn("You work on GitHub issue DR-7", cmd[-1])
        self.assertIn("1. Edit `a.gd`", cmd[-1])
        desc = tracker.set_description.call_args[0][1]
        self.assertTrue(desc.startswith("[agent=opencode]"))
        self.assertIn(r.PLAN_MARK, desc)
        self.assertIn(mock.call("DR-7", "fx:building"), tracker.set_state.call_args_list)
        self.assertEqual((st["oc"]["key"], st["oc"]["pid"], st["oc"]["branch"]), ("DR-7", 4242, "opencode/dr-7"))
        self.assertEqual(st["oc_done"], ["DR-7"])

    def test_finish_opens_pr_and_moves_to_review(self):
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"title": "M0-05: input map"}
        calls = []

        def sh(*a, **k):
            calls.append(a)
            if a[:3] == ("git", "rev-list", "--count"):
                return Done("2\n")
            if a[:2] == ("git", "log"):
                return Done("DR-5: add input map actions\nDR-5: test\n")
            if a[:3] == ("gh", "pr", "create"):
                return Done("https://github.com/example-owner/demogame/pull/9\n")
            return Done()
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "DR-5-oc.log")
            open(log, "w").write("Changed project.godot input map. Tests pass.")
            st = {"oc": {"pid": 999999, "tree": d, "key": "DR-5", "issue": "DR-5", "log": log, "base": "origin/main",
                         "branch": "opencode/dr-5", "model": "linuxbox/qwen3.8-flash-next", "effort": ""}}
            with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "sh", sh), \
                 mock.patch.object(r, "open_pr_for", lambda key: None), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side("opencode", [], st, [])
        self.assertIn(("git", "push", "origin", "HEAD:refs/heads/opencode/dr-5"), calls)
        create = next(c for c in calls if c[:3] == ("gh", "pr", "create"))
        self.assertIn("opencode/dr-5", create)
        self.assertIn(mock.call("DR-5", "fx:review"), tracker.set_state.call_args_list)
        self.assertIsNone(st["oc"])

    def finish_without_commit(self, lane, job, log_text, attempts, issue_desc="[agent=opencode]\n\nDo it.\n\n## Local model plan\n\n1. step"):
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"description": issue_desc, "title": "M0-05: input"}
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "DR-6.log")
            open(log, "w").write(log_text)
            st = {job: {"pid": 999999, "tree": d, "key": "DR-6", "issue": "DR-6", "log": log, "base": "origin/main",
                        "branch": f"{lane}/dr-6", "model": "m", "effort": ""},
                  f"{job}_done": ["DR-6"], "local_attempts": {"DR-6": attempts}}
            with mock.patch.object(r, "TRACKER", tracker), \
                 mock.patch.object(r, "sh", lambda *a, **k: Done("0\n" if a[:2] == ("git", "rev-list") else "")), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side(lane, [], st, [])
        return tracker, st

    def test_local_failure_replans_in_smaller_steps(self):
        t, st = self.finish_without_commit("opencode", "oc", "BLOCKED: step 3 names a function that does not exist", 1)
        desc = t.set_description.call_args.args[1]
        self.assertNotIn(self.r.PLAN_MARK, desc)  # the old plan is gone, so the plan stage plans again
        self.assertIn("## Local attempt failed (1)", desc)
        self.assertIn("step 3 names a function that does not exist", desc)
        self.assertIn("one edit per step", desc)
        self.assertEqual(t.set_state.call_args_list[-1], mock.call("DR-6", "fx:plan"))
        self.assertNotIn("DR-6", st["oc_done"])  # it may start again after the new plan

    def test_after_the_last_local_attempt_claude_builds_it(self):
        with mock.patch.object(self.r, "ESCALATE_TO", "claude"):
            t, _ = self.finish_without_commit("opencode", "oc", "gave up", self.r.LOCAL_ATTEMPTS)
        t.swap_label.assert_called_once_with("DR-6", "owner:local", "owner:claude")
        self.assertTrue(t.set_description.call_args.args[1].startswith("[agent=claude]"))
        self.assertEqual(t.set_state.call_args_list[-1], mock.call("DR-6", "fx:ready"))

    def test_after_the_last_local_attempt_antigravity_builds_it(self):
        t, _ = self.finish_without_commit("opencode", "oc", "gave up", self.r.LOCAL_ATTEMPTS)
        t.swap_label.assert_called_once_with("DR-6", "owner:local", "owner:agy")
        self.assertEqual(t.set_state.call_args_list[-1], mock.call("DR-6", "fx:ready"))

    def test_escalate_to_owner_setting(self):
        with mock.patch.object(self.r, "ESCALATE_TO", "owner"):
            t, _ = self.finish_without_commit("opencode", "oc", "gave up", self.r.LOCAL_ATTEMPTS)
        t.swap_label.assert_not_called()
        self.assertEqual(t.set_state.call_args_list[-1], mock.call("DR-6", "fx:needs-owner"))

    def test_claude_lane_no_commit_goes_to_owner(self):
        t, _ = self.finish_without_commit("claude", "cl", "BLOCKED: needs a decision", 0)
        self.assertIn(mock.call("DR-6", "fx:needs-owner"), t.set_state.call_args_list)
        self.assertIn("BLOCKED", t.comment.call_args[0][1])

    def test_missing_log_does_not_crash(self):
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"description": "d", "title": "t"}
        with tempfile.TemporaryDirectory() as d:
            st = {"oc": {"pid": 999999, "tree": d, "key": "DR-6", "issue": "DR-6", "log": os.path.join(d, "gone.log"),
                         "base": "origin/main", "branch": "opencode/dr-6", "model": "m", "effort": ""}}
            with mock.patch.object(r, "TRACKER", tracker), \
                 mock.patch.object(r, "sh", lambda *a, **k: Done("0\n" if a[:2] == ("git", "rev-list") else "")), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side("opencode", [], st, [])
        self.assertIsNone(st["oc"])

    def test_job_without_worktree_is_dropped(self):
        r = self.r
        st = {"cl": {"pid": 1, "tree": "/nonexistent/DR-12", "key": "DR-12", "issue": "DR-12", "log": "/nonexistent/x.log"}}
        with mock.patch.object(r, "TRACKER", mock.Mock()), mock.patch.object(r, "sh", side_effect=AssertionError("no git")):
            r.run_side("claude", [], st, [])
        self.assertIsNone(st["cl"])

    def test_finished_build_hands_on_to_the_next_issue_in_the_same_pass(self):
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"title": "M0-05: input", "description": "d"}
        started = []
        def sh(*a, **k):
            if a[:2] == ("git", "status"):
                return Done("")
            if a[:3] == ("git", "rev-list", "--count"):
                return Done("1\n")
            if a[:3] == ("gh", "pr", "create"):
                return Done("https://github.com/o/r/pull/9\n")
            return Done("DR-5: x\n")
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "DR-5-oc.log")
            open(log, "w").write("done")
            st = {"oc": {"pid": 999999, "tree": d, "key": "DR-5", "issue": "DR-5", "log": log, "base": "origin/main",
                         "branch": "opencode/dr-5", "model": "m", "effort": ""}}
            nxt = gh_issue(6, ["fx:ready", "owner:local"], "[agent=opencode]\n\nx\n\n## Local model plan\n\n1. y")
            with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "sh", sh), \
                 mock.patch.object(r, "open_pr_for", lambda key: None), mock.patch.object(r, "lane_ok", lambda l, s: True), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)), \
                 mock.patch.object(r, "start_agy", lambda key, *a, **k: started.append(key)):
                r.run_side("opencode", [nxt], st, [])
        self.assertEqual(started, ["DR-6"])

    def test_doing_saves_what_the_factory_is_doing(self):
        import json
        r = self.r
        st = {}
        r.doing("reviewing PR #9 with claude", st)
        self.assertEqual(json.load(open(r.STATE))["now"]["text"], "reviewing PR #9 with claude")

    def test_tests_never_write_live_state(self):
        self.assertTrue(self.r.STATE.startswith(tempfile.gettempdir()))

    def test_state_is_saved_when_a_builder_starts(self):
        r = self.r
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(r.GITHUB_LANES["opencode"], {"dir": d}), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: mock.Mock(pid=77)):
            r.start_agy("DR-9", "DR-9", "opencode/dr-9", "origin/main", "T", {"x": 1}, model="linuxbox/m", lane="opencode")
        import json
        self.assertEqual(json.load(open(r.STATE))["oc"]["pid"], 77)

    def test_opencode_runs_in_its_worktree(self):
        r = self.r
        started = []
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(r.GITHUB_LANES["opencode"], {"dir": d}), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: started.append((cmd, k)) or mock.Mock(pid=1)):
            r.start_agy("DR-9", "DR-9", "opencode/dr-9", "origin/main", "T", {}, model="linuxbox/m", lane="opencode")
            tree = os.path.join(d, "DR-9")
        cmd, kw = started[0]
        self.assertEqual(cmd[cmd.index("--dir") + 1], tree)
        self.assertEqual((kw["cwd"], kw["env"]["PWD"]), (tree, tree))
        self.assertIn("never cd out of it", cmd[-1])

    def test_start_agy_clears_orphan_worktree_directory(self):
        r = self.r
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(r.GITHUB_LANES["opencode"], {"dir": d}), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: mock.Mock(pid=1)):
            orphan = os.path.join(d, "DR-99")
            os.makedirs(os.path.join(orphan, "assets"))
            seen_exists = []

            def fake_sh(*a, **k):
                if a[:3] == ("git", "worktree", "add"):
                    seen_exists.append(os.path.exists(orphan))
                return Done()

            with mock.patch.object(r, "sh", fake_sh):
                r.start_agy("DR-99", "DR-99", "opencode/dr-99", "origin/main", "T", {}, model="linuxbox/m", lane="opencode")
        self.assertEqual(seen_exists, [False])

    def test_failed_fix_round_goes_to_claude_without_a_replan(self):
        """Demo Game #345, Dec 8: the local model server crashed in a fix round and the card went to the owner."""
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"id": "DR-6", "identifier": "DR-6", "title": "T", "description": "[agent=opencode]\n\nBody"}
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "x.log")
            open(log, "w").write("vk::Queue::submit: ErrorDeviceLost")
            st = {"oc": {"pid": 999999, "tree": d, "key": "DR-6", "issue": "DR-6", "log": log, "base": "origin/opencode/dr-6",
                         "branch": "opencode/dr-6", "model": "m", "effort": ""}}
            with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "local_failed", side_effect=AssertionError), \
                 mock.patch.object(r, "sh", lambda *a, **k: Done("0\n" if a[:2] == ("git", "rev-list") else "")), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side("opencode", [], st, [])
        states = [c.args[1] for c in tracker.set_state.call_args_list]
        self.assertEqual(states, ["fx:review"])
        tracker.swap_label.assert_any_call("DR-6", "owner:local", "owner:claude")
        self.assertEqual(r.builder_for(tracker.set_description.call_args.args[1]), "claude")
        self.assertIn("made no commit, so Claude runs this fix round", tracker.comment.call_args.args[1])

    def test_report_only_fix_round_refreshes_pr_and_requeues_review_once_per_head(self):
        """DR-941 (PR #943): when code needs no change and a GitHub builder outputs a fresh BEGIN/END PR REPORT
        with 0 commits, refresh the PR body + factory checks and re-queue review once per head SHA."""
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"id": "DR-941", "identifier": "DR-941", "title": "Extend --picktest",
                                      "description": "[agent=opencode]\n\nBody"}
        pr = {"number": 943, "headRefOid": "bb941ec", "headRefName": "opencode/dr-941", "isDraft": True}
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "DR-941-oc.log")
            open(log, "w").write("BEGIN PR REPORT\nAll checks pass at bb941ec.\nEND PR REPORT\n")
            job = {"pid": 999999, "tree": d, "key": "DR-941", "issue": "DR-941", "log": log,
                   "base": "origin/opencode/dr-941", "branch": "opencode/dr-941", "model": "m", "effort": ""}
            st = {"oc": dict(job)}
            sh_calls = []
            def fake_sh(*a, **k):
                sh_calls.append(a)
                return Done("0\n" if a[:2] == ("git", "rev-list") else "")
            with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "open_pr_for", return_value=pr), \
                 mock.patch.object(r, "agy_refresh_pr") as refresh, mock.patch.object(r, "set_status") as set_st, \
                 mock.patch.object(r, "sh", fake_sh), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side("opencode", [], st, [])
            refresh.assert_called_once_with(943, "DR-941", d, job)
            set_st.assert_called_once_with("bb941ec", "pending", r.PENDING_MARK)
            self.assertTrue(any(c[:3] == ("gh", "pr", "ready") for c in sh_calls))
            self.assertEqual(st["body_refreshed"], ["bb941ec"])
            tracker.swap_label.assert_not_called()
            # A second 0-commit round at the same head SHA must not loop: escalate normally.
            st["oc"] = dict(job)
            with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "open_pr_for", return_value=pr), \
                 mock.patch.object(r, "agy_refresh_pr") as refresh2, mock.patch.object(r, "set_status") as set_st2, \
                 mock.patch.object(r, "sh", fake_sh), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side("opencode", [], st, [])
            refresh2.assert_not_called()
            set_st2.assert_not_called()
            tracker.swap_label.assert_any_call("DR-941", "owner:local", "owner:claude")

    def finish_with_failed_pr_lookup(self, base):
        """`gh pr list` fails while a job with commits finishes."""
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"title": "M0-05: input map"}
        calls = []

        def sh(*a, **k):
            calls.append(a)
            if a[:3] == ("git", "rev-list", "--count"):
                return Done("2\n")
            if a[:3] == ("gh", "pr", "list"):
                return Done("", returncode=1, stderr="HTTP 502")
            return Done()
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "DR-5-oc.log")
            open(log, "w").write("Fixed it.")
            job = {"pid": 999999, "tree": d, "key": "DR-5", "issue": "DR-5", "log": log, "base": base,
                   "branch": "opencode/dr-5", "model": "m", "effort": ""}
            st = {"oc": dict(job)}
            with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "sh", sh), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side("opencode", [], st, [])
        return calls, tracker, st, job

    def test_failed_pr_lookup_keeps_a_fix_round(self):
        # A failed `gh pr list` looked like "the PR closed": the fix round was dropped and its worktree removed.
        calls, tracker, st, job = self.finish_with_failed_pr_lookup("origin/opencode/dr-5")
        self.assertFalse([c for c in calls if c[:3] == ("git", "worktree", "remove")])
        self.assertFalse([c for c in calls if c[:2] == ("git", "push")])
        tracker.comment.assert_not_called()
        self.assertEqual(st["oc"], job)  # kept: the next pass tries again

    def test_failed_pr_lookup_keeps_new_work_unpushed(self):
        calls, tracker, st, job = self.finish_with_failed_pr_lookup("origin/main")
        self.assertFalse([c for c in calls if c[:2] == ("git", "push")])
        self.assertFalse([c for c in calls if c[:3] == ("git", "worktree", "remove")])
        self.assertEqual(st["oc"], job)

    def test_new_work_push_never_plain_forces(self):
        # A plain --force could overwrite a live PR branch; the lease only replaces the head it just saw.
        calls = []

        def sh(*a, **k):
            calls.append(a)
            if a[:2] == ("git", "ls-remote"):
                return Done("abc123\trefs/heads/opencode/dr-5\n")
            return Done(returncode=0 if any(str(x).startswith("--force-with-lease") for x in a) else 1)
        with mock.patch.object(self.r, "sh", sh):
            self.assertTrue(self.r.push_branch("/tree", "opencode/dr-5", replace=True))
        self.assertFalse([c for c in calls if "--force" in c])
        self.assertIn("--force-with-lease=refs/heads/opencode/dr-5:abc123", calls[-1])

    def test_claude_builder_cannot_push(self):
        cmd = self.r.lane_command("claude", "sonnet", "P")
        self.assertIn("Bash(git push:*),Bash(gh:*)", cmd[cmd.index("--disallowedTools") + 1])

    def test_claude_builder_cannot_wait_in_the_background(self):
        # DR-420: a `claude -p` builder backgrounded a long paint run, ended its turn "waiting on that
        # notification", and the job died with no commit, twice.
        cmd = self.r.lane_command("claude", "sonnet", "P")
        banned = cmd[cmd.index("--disallowedTools") + 1]
        for tool in ("Monitor", "ScheduleWakeup"):
            self.assertIn(tool, banned)
        self.assertIn("foreground", self.r.builder_prompt("DR-9", "spec"))

    def test_local_fix_round_gets_a_claude_plan(self):
        r = self.r
        with mock.patch.object(r, "local_plan", lambda t, d, key="": "1. Edit x."):
            out = r.local_fix_text("T", "Fix round for PR #3. FINDINGS", "linuxbox/qwen3.8-flash-next")
        self.assertIn("FINDINGS", out)
        self.assertIn(r.PLAN_MARK, out)
        self.assertIn("1. Edit x.", out)

    def test_planner_gets_more_steps_after_a_failure(self):
        r = self.r
        asks = []
        with mock.patch.object(r, "sh", lambda *a, **k: asks.append(k.get("input")) or Done("1. x")):
            r.local_plan("T", "plain issue")
            r.local_plan("T", "issue\n\n## Local attempt failed (1)\n\nlog")
        prompts = [a for a in asks if a]
        self.assertIn("at most 8 steps", prompts[0])
        self.assertIn("at most 15 steps", prompts[1])

class LocalModelProbe(unittest.TestCase):
    def test_llama_cpp_aliases_count(self):
        listing = '{"data": [{"id": "caveling-2-mini", "aliases": ["caveling-2-mini", "qwen3.8-flash-next"]}]}'
        self.assertTrue(review.lmstudio_has_model(listing, "qwen3.8-flash-next"))
        self.assertTrue(review.lmstudio_has_model(listing, "caveling-2-mini"))
        self.assertFalse(review.lmstudio_has_model(listing, "qwen3.8-27b"))
        self.assertTrue(review.lmstudio_has_model('{"data": [{"id": "unsloth/qwen3.8-27b"}]}', "unsloth/qwen3.8-27b"))

    def test_both_opencode_config_spellings(self):
        mac = {"providers": {"linuxbox": {"options": {"baseURL": "http://mac/v1"},
                                          "models": {"linuxbox-model": {"modelID": "atomicchat/qwen"}}}}}
        linux = {"provider": {"linuxbox": {"options": {"baseURL": "http://localhost:1234/v1"},
                                           "models": {"fast": {"id": "qwen3.8-flash-next"}}}}}
        self.assertEqual(review.provider_base_url(mac, "linuxbox"), "http://mac/v1")
        self.assertEqual(review.lmstudio_model_id("linuxbox/linuxbox-model", mac), "atomicchat/qwen")
        self.assertEqual(review.provider_base_url(linux, "linuxbox"), "http://localhost:1234/v1")
        self.assertEqual(review.lmstudio_model_id("linuxbox/fast", linux), "qwen3.8-flash-next")
        self.assertEqual(review.lmstudio_model_id("linuxbox/other", linux), "other")


if __name__ == "__main__":
    unittest.main()


class OpencodeBackup(unittest.TestCase):
    """Owner 2026-12-15: a cloud model builds owner:local work only while the local model is down."""
    LOCAL, BACKUP = "linuxbox/qwen4-35b-a3b", "opencode/deepseek-v4.1-flash-free"

    def run_with(self, up, backup=BACKUP):
        with mock.patch.dict(review.GITHUB_LANES["opencode"], {"model": self.LOCAL}), \
             mock.patch.object(review, "OPENCODE_BACKUP", backup), \
             mock.patch.object(review, "check_model", side_effect=lambda st, m: m in up) as cm:
            return review.opencode_lane_model({}), review.lane_ok("opencode", {}), review.lane_model("opencode", {}), cm

    def test_local_up_uses_local_and_never_probes_backup(self):
        model, ok, use, cm = self.run_with({self.LOCAL, self.BACKUP})
        self.assertEqual((model, ok, use), (self.LOCAL, True, self.LOCAL))
        self.assertNotIn(self.BACKUP, [c.args[1] for c in cm.call_args_list])

    def test_local_down_uses_backup(self):
        model, ok, use, _ = self.run_with({self.BACKUP})
        self.assertEqual((model, ok, use), (self.BACKUP, True, self.BACKUP))

    def test_both_down_lane_waits(self):
        model, ok, use, _ = self.run_with(set())
        self.assertEqual((model, ok, use), (None, False, self.LOCAL))

    def test_no_backup_set_lane_waits(self):
        model, ok, _, cm = self.run_with({self.BACKUP}, backup="")
        self.assertEqual((model, ok), (None, False))
        self.assertEqual({c.args[1] for c in cm.call_args_list}, {self.LOCAL})

    def test_backup_gets_no_local_plan(self):
        self.assertFalse(review.is_local_model(self.BACKUP))


class BorrowFromLocal(unittest.TestCase):
    """An idle Claude or Antigravity lane takes one issue from a long local queue, a few a day."""

    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def queue(self, n):
        plan = f"[agent=opencode]\n\nDo it.\n\n## {self.r.PLAN_MARK}\n\n1. step"
        return [gh_issue(k, ["fx:ready", "owner:local"], desc=plan) for k in range(1, n + 1)]

    def borrow(self, lane, issues, st, cap=2, min_backlog=3):
        r = self.r
        tracker = mock.Mock()
        with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "BORROW_PER_DAY", {lane: cap}), \
             mock.patch.object(r, "BORROW_MIN_BACKLOG", min_backlog):
            return r.borrow_from_local(lane, issues, st, today="2026-12-14"), tracker

    def test_takes_the_second_local_issue_and_relabels_it(self):
        issues, st = self.queue(4), {}
        i, tracker = self.borrow("claude", issues, st)
        self.assertEqual(i["identifier"], "DR-2")  # DR-1 stays the local model's next build
        tracker.swap_label.assert_called_once_with("DR-2", "owner:local", "owner:claude")
        self.assertEqual(self.r.github_lane(i), "claude")
        self.assertTrue(i["description"].startswith("[agent=claude]"))
        self.assertNotIn(self.r.PLAN_MARK, i["description"])  # the small-model step plan is not Claude's
        self.assertEqual(st["borrowed"], {"day": "2026-12-14", "claude": 1})

    def test_short_local_queue_is_left_alone(self):
        i, tracker = self.borrow("antigravity", self.queue(2), {})
        self.assertIsNone(i)
        tracker.swap_label.assert_not_called()

    def test_daily_cap_and_reset(self):
        st = {"borrowed": {"day": "2026-12-14", "claude": 2}}
        self.assertIsNone(self.borrow("claude", self.queue(5), st)[0])
        st = {"borrowed": {"day": "2026-12-13", "claude": 2}}
        self.assertIsNotNone(self.borrow("claude", self.queue(5), st)[0])
        self.assertEqual(st["borrowed"], {"day": "2026-12-14", "claude": 1})

    def test_off_without_a_cap_and_never_for_the_local_lane(self):
        self.assertIsNone(self.borrow("claude", self.queue(5), {}, cap=0)[0])
        self.assertIsNone(self.borrow("opencode", self.queue(5), {})[0])

    def test_idle_claude_lane_starts_a_borrowed_issue(self):
        r = self.r
        tracker, st, started = mock.Mock(), {}, []
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "BORROW_PER_DAY", {"claude": 1}), mock.patch.object(r, "BORROW_MIN_BACKLOG", 3), \
             mock.patch.dict(r.GITHUB_LANES["claude"], {"dir": d}), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or mock.Mock(pid=77)):
            r.start_github_work("claude", self.queue(4), st)
        self.assertEqual(len(started), 1)
        self.assertIn("You work on GitHub issue DR-2", started[0][4])
        self.assertEqual(st["cl"]["key"], "DR-2")

    def test_idle_antigravity_borrows_from_busy_claude_queue_when_configured(self):
        r = self.r
        building = gh_issue(882, ["fx:building", "owner:claude"], desc="[agent=claude]\n\nHarder fights.")
        pinned = gh_issue(899, ["fx:ready", "owner:claude"],
                          desc="[agent=claude]\n\nA separate Claude session builds this card, at the owner's request.")
        target = gh_issue(915, ["fx:ready", "owner:claude"], desc="[agent=claude]\n\nCapture complete acceptance logs.")
        tracker, st, started = mock.Mock(), {"cl": {"key": "DR-882", "pid": 123}}, []
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "BORROW_FROM_CLAUDE", 0):
            self.assertIsNone(r.borrow_from_claude("antigravity", [building, pinned, target], st, today="2026-12-22"))
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "BORROW_FROM_CLAUDE", 5), \
             mock.patch.dict(r.GITHUB_LANES["antigravity"], {"dir": d, "model": "gemini-helium"}), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or mock.Mock(pid=99)):
            r.start_github_work("antigravity", [building, pinned, target], st)
        self.assertEqual(len(started), 1)
        self.assertIn("gemini-4-neon", started[0])
        self.assertIn("DR-915", started[0][-1])
        tracker.swap_label.assert_called_once_with("DR-915", "owner:claude", "owner:agy")
        self.assertEqual(st["agy"]["key"], "DR-915")
        self.assertEqual(st["agy"]["model"], "gemini-4-neon")
        self.assertEqual(st["borrowed_claude"], {"day": r.time.strftime("%Y-%m-%d"), "antigravity": 1})

    def test_borrow_from_claude_skips_issue_that_agy_already_failed(self):
        r = self.r
        building = gh_issue(882, ["fx:building", "owner:claude"], desc="[agent=claude]\n\nHarder fights.")
        target = gh_issue(915, ["fx:ready", "owner:claude"], desc="[agent=claude]\n\nFix test.")
        tracker, st = mock.Mock(), {"cl": {"key": "DR-882", "pid": 123}}
        with mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "issue", return_value={"description": "[agent=antigravity]\n\nFix test."}), \
             mock.patch.object(r, "set_description"), \
             mock.patch.object(r, "swap_owner"), \
             mock.patch.object(r, "set_state"), \
             mock.patch.object(r, "comment"):
            r.agy_failed("DR-915", "DR-915", "no commit", st=st)
        with mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "BORROW_FROM_CLAUDE", 5):
            self.assertIsNone(r.borrow_from_claude("antigravity", [building, target], st, today="2026-12-24"))

    def borrow_and_start(self, auto, desc, difficulty):
        r = self.r
        building = gh_issue(882, ["fx:building", "owner:claude"], desc="[agent=claude]\n\nHarder fights.")
        target = gh_issue(915, ["fx:ready", "owner:claude"], desc=desc)
        tracker, st, started = mock.Mock(), {"cl": {"key": "DR-882", "pid": 123}}, []
        label = {"kind": "code", "difficulty": difficulty, "reason": "test", "source": "test"}
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "BORROW_FROM_CLAUDE", 5), \
             mock.patch.object(r, "AGY_AUTO_MODEL", auto), \
             mock.patch.object(r, "issue_label", return_value=label), \
             mock.patch.object(r, "lane_ok", return_value=True), \
             mock.patch.dict(r.GITHUB_LANES["antigravity"], {"dir": d, "model": "gemini-helium"}), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or mock.Mock(pid=99)):
            r.start_github_work("antigravity", [building, target], st)
        tracker.swap_label.assert_called_once_with("DR-915", "owner:claude", "owner:agy")
        self.assertIn("[agent=antigravity]", target["description"])
        comments = " ".join(str(c) for c in tracker.comment.call_args_list)
        return st["agy"]["model"], target["description"], comments

    def test_borrow_with_agy_auto_model_picks_the_model_by_difficulty(self):
        for tags in ("[agent=claude]", "[agent=claude] [model=sonnet]", "[agent=claude] [model=claude-opus-5-6]"):
            for difficulty, want in (("medium", "gemini-helium"), ("hard", "gemini-4-neon")):
                with self.subTest(tags=tags, difficulty=difficulty):
                    model, desc, comments = self.borrow_and_start(True, f"{tags}\n\nCapture logs.", difficulty)
                    self.assertEqual(model, want)
                    self.assertNotIn("[model=gemini-", desc)
                    self.assertIn("was idle while Claude was busy", comments)
                    self.assertNotIn("Antigravity (gemini-4-neon) was idle", comments)

    def test_borrow_with_agy_auto_model_keeps_an_explicit_gemini_model(self):
        model, _, _ = self.borrow_and_start(True, "[agent=claude] [model=gemini-4-neon]\n\nCapture logs.", "medium")
        self.assertEqual(model, "gemini-4-neon")

    def test_borrow_without_agy_auto_model_pins_neon(self):
        model, desc, comments = self.borrow_and_start(False, "[agent=claude]\n\nCapture logs.", "medium")
        self.assertEqual(model, "gemini-4-neon")
        self.assertIn("[model=gemini-4-neon]", desc)
        self.assertIn("(gemini-4-neon) was idle", comments)


class AcceptanceGate(unittest.TestCase):
    """A PR whose factory-run acceptance checks fail at its head goes back to the builder before any LLM review,
    unless the same check fails on main too."""

    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    BODY = ("Issue: DR-9 thing\n\n## Acceptance (run by the factory at abc1234)\n\n"
            "**PASS** `timeout 120 godot --quit` (exit 0)\n\n```\nok\n```\n\n"
            "**FAIL** `uv run pytest tools/tests` (exit 1)\n\n```\n3 failed\n```\n\n"
            "**FAIL** `timeout 120 godot -- --smoke` (exit timeout)\n\n```\n(no result)\n```\n\n## Summary\n\nDone.")

    def runner(self, failing_on_main):
        ran = []
        def run(c):
            ran.append(c)
            return Done(returncode=1 if c in failing_on_main else 0)
        return run, ran

    def gate(self, body, head, st, failing_on_main=()):
        r = self.r
        run, ran = self.runner(set(failing_on_main))
        with mock.patch.object(r, "sh", lambda *a, **k: Done(stdout="main123\n")), \
             mock.patch.object(r, "ACCEPTANCE_SETUP", ""):
            return r.acceptance_gate(body, head, st, runner=run), ran

    def test_parses_fails_at_this_head_only(self):
        r = self.r
        self.assertEqual(r.acceptance_fails(self.BODY, "abc1234ffff"),
                         [("uv run pytest tools/tests", "1"), ("timeout 120 godot -- --smoke", "timeout")])
        self.assertEqual(r.acceptance_fails(self.BODY, "def5678"), [])  # stale section: older head
        self.assertEqual(r.acceptance_fails("no section", "abc1234"), [])

    def test_fails_that_pass_on_main_send_it_back(self):
        st = {}
        found, ran = self.gate(self.BODY, "abc1234ff", st, failing_on_main=["uv run pytest tools/tests"])
        self.assertEqual(len(found), 1)
        self.assertIn("`timeout 120 godot -- --smoke`", found[0])
        self.assertIn("passes on main", found[0])
        self.assertEqual(st["main_fails"], {"sha": "main123", "fail": ["uv run pytest tools/tests"],
                                            "pass": ["timeout 120 godot -- --smoke"]})

    def test_main_results_are_cached_per_main_commit(self):
        st = {"main_fails": {"sha": "main123", "fail": ["uv run pytest tools/tests"], "pass": ["timeout 120 godot -- --smoke"]}}
        found, ran = self.gate(self.BODY, "abc1234ff", st)
        self.assertEqual(ran, [])
        self.assertEqual(len(found), 1)
        st["main_fails"]["sha"] = "older"
        found, ran = self.gate(self.BODY, "abc1234ff", st)
        self.assertEqual(len(ran), 2)  # main moved: run again

    def test_all_fails_also_on_main_do_not_block(self):
        found, _ = self.gate(self.BODY, "abc1234ff", {}, failing_on_main=["uv run pytest tools/tests",
                                                                          "timeout 120 godot -- --smoke"])
        self.assertEqual(found, [])

    def test_passing_pr_runs_nothing_on_main(self):
        body = self.BODY.replace("**FAIL**", "**PASS**")
        found, ran = self.gate(body, "abc1234ff", {})
        self.assertEqual((found, ran), ([], []))


class HumanToBuilderRouting(unittest.TestCase):
    """Issues leaving owner:human or entering fx:plan without a builder owner:* label must not sit stranded,
    and GitHub lanes honor explicit model= tags from owner answers."""

    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def test_plan_github_assigns_default_owner_when_missing(self):
        r = self.r
        tracker = mock.Mock()
        orphan = {"id": "DR-636", "identifier": "DR-636", "title": "Playtest timing",
                  "description": "Measure boss clear.", "labels": ["fx:plan"],
                  "priority": 0, "state": {"type": "unstarted"}, "delegate": {"id": "factory"},
                  "inverseRelations": {"nodes": []}, "comments": {"nodes": []}}
        human = dict(orphan, id="DR-637", identifier="DR-637", labels=["fx:plan", "owner:human"])
        with mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "plan_for_local", return_value=("Measure boss clear.\n\n## Step plan\n1. Run",
                                                                  {"verdict": "approve", "reason": "ok", "question": ""})):
            r.plan_github([human, orphan], {})
        tracker.swap_label.assert_called_once_with("DR-636", "", "owner:local")
        tracker.set_state.assert_any_call("DR-636", "fx:ready")
        self.assertNotIn(mock.call("DR-637", "fx:ready"), tracker.set_state.call_args_list)

    def test_github_lane_honors_model_override_in_description(self):
        r = self.r
        tracker, st, started = mock.Mock(), {}, []
        card = {"id": "DR-636", "identifier": "DR-636", "title": "Playtest timing",
                "description": "[agent=antigravity]\n\nCard\n\n## Owner answer\n[model=gemini-4-neon]\nhave antigravity Neon resolve",
                "labels": ["fx:ready", "owner:agy"], "priority": 0, "state": {"type": "unstarted"},
                "delegate": {"id": "factory"}, "inverseRelations": {"nodes": []}, "comments": {"nodes": []}}
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.dict(r.GITHUB_LANES["antigravity"], {"dir": d, "model": "gemini-helium"}), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or mock.Mock(pid=88)):
            r.start_github_work("antigravity", [card], st)
        self.assertEqual(len(started), 1)
        self.assertIn("gemini-4-neon", started[0])
        self.assertEqual(st["agy"]["model"], "gemini-4-neon")

    def test_answered_human_playtest_card_runs_on_github_when_human_hold_is_released(self):
        r = self.r
        unanswered = {"id": "DR-636", "identifier": "DR-636",
                      "title": "Human playtest timing for rustwood_boss (10-15 min target)",
                      "description": "Time the first clear.", "labels": ["fx:plan", "owner:agy"],
                      "priority": 0, "state": {"type": "unstarted"}, "delegate": {"id": "factory"},
                      "inverseRelations": {"nodes": []}, "comments": {"nodes": []}}
        self.assertTrue(r.owner_held(unanswered))
        answered = dict(unanswered,
                        description="Time the first clear.\n\n## Owner answer (2026-12-22), binding for this issue\n\nhave antigravity Neon resolve")
        self.assertFalse(r.owner_held(answered))
        reheld = dict(answered, labels=["fx:plan", "owner:agy", "owner:human"])
        self.assertTrue(r.owner_held(reheld))
        paused = dict(answered, title="Human playtest timing (paused)")
        self.assertTrue(r.owner_held(paused))
        self.assertEqual([x["identifier"] for x in r.github_queue([answered], "fx:plan")], ["DR-636"])

    def test_lane_concurrency_runs_two_github_jobs_in_parallel_and_reaps_independently(self):
        r = self.r
        tracker, st, started, pids = mock.Mock(), {}, [], [101, 102]
        c1 = {"id": "DR-1", "identifier": "DR-1", "title": "First", "description": "[agent=antigravity]\n\nOne",
              "labels": ["fx:ready", "owner:agy"], "priority": 0, "state": {"type": "unstarted"},
              "delegate": {"id": "factory"}, "inverseRelations": {"nodes": []}, "comments": {"nodes": []}}
        c2 = {"id": "DR-2", "identifier": "DR-2", "title": "Second", "description": "[agent=antigravity]\n\nTwo",
              "labels": ["fx:ready", "owner:agy"], "priority": 0, "state": {"type": "unstarted"},
              "delegate": {"id": "factory"}, "inverseRelations": {"nodes": []}, "comments": {"nodes": []}}

        def fake_popen(cmd, **k):
            started.append(cmd)
            return mock.Mock(pid=pids.pop(0))

        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "LANE_CONCURRENCY", {"antigravity": 2}), \
             mock.patch.dict(r.GITHUB_LANES["antigravity"], {"dir": d, "model": "gemini-helium"}), \
             mock.patch.object(r, "lane_ok", return_value=True), \
             mock.patch.object(r, "sh", lambda *a, **k: Done()), \
             mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(stdout="")), \
             mock.patch.object(r.subprocess, "Popen", fake_popen):
            r.run_side("antigravity", [c1, c2], st, [])
        self.assertEqual(len(started), 2)
        self.assertEqual(st["agy"]["key"], "DR-1")
        self.assertEqual(len(st.get("agy_extra") or []), 1)
        self.assertEqual(st["agy_extra"][0]["key"], "DR-2")
        self.assertEqual(r.active_lane_keys(st), {"DR-1", "DR-2"})

    def test_agy_auto_model_routes_hard_to_neon_and_medium_to_helium(self):
        r = self.r
        st = {}
        hard = {"id": "DR-10", "identifier": "DR-10", "title": "Refactor 3D renderer", "description": "Deep multi-system fix"}
        med = {"id": "DR-11", "identifier": "DR-11", "title": "Add HUD tooltip", "description": "Small UI widget"}
        pinned = {"id": "DR-12", "identifier": "DR-12", "title": "Add HUD tooltip", "description": "[model=gemini-4-neon]\nSmall UI widget"}
        with mock.patch.object(r, "AGY_AUTO_MODEL", True), \
             mock.patch.dict(r.GITHUB_LANES["antigravity"], {"model": "gemini-helium"}), \
             mock.patch.object(r, "label_for", side_effect=[
                 {"kind": "code", "difficulty": "hard", "reason": "multi-system", "source": "test"},
                 {"kind": "code", "difficulty": "medium", "reason": "single widget", "source": "test"},
                 None,
                 {"kind": "code", "difficulty": "hard", "reason": "multi-system", "source": "test"},
             ]):
            self.assertEqual(r.lane_model("antigravity", st, hard["description"], title=hard["title"], issue=hard), "gemini-4-neon")
            self.assertEqual(r.lane_model("antigravity", st, med["description"], title=med["title"], issue=med), "gemini-helium")
            self.assertEqual(r.lane_model("antigravity", st, pinned["description"], title=pinned["title"], issue=pinned), "gemini-4-neon")
            st["agy_model_down"] = {"gemini-4-neon": r.time.time() + 3600}
            self.assertEqual(r.lane_model("antigravity", st, hard["description"], title=hard["title"], issue=hard), "gemini-helium")

    def test_promote_idle_lanes_fills_second_slot_when_concurrency_gt_1(self):
        r = self.r
        tracker = mock.Mock()
        m6_busy = {"id": "DR-1", "identifier": "DR-1", "title": "M6-01: Active", "description": "",
                   "labels": ["fx:building", "owner:agy", "m6"], "priority": 0, "state": {"type": "started"},
                   "delegate": {"id": "factory"}, "inverseRelations": {"nodes": []}, "comments": {"nodes": []}}
        m7_agy = {"id": "DR-2", "identifier": "DR-2", "title": "M7-01: Next", "description": "",
                  "labels": ["fx:backlog", "owner:agy", "m7"], "priority": 0, "state": {"type": "unstarted"},
                  "delegate": {"id": "factory"}, "inverseRelations": {"nodes": []}, "comments": {"nodes": []}}
        with mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "PROMOTE_IDLE_LANES", True), \
             mock.patch.object(r, "LANE_CONCURRENCY", {"antigravity": 2}):
            moved = r.promote_backlog([m6_busy, m7_agy])
        self.assertEqual(moved, ["DR-2"])

    def test_reaped_fix_round_removes_stale_pr_from_callers_list(self):
        """Reaping a finished fix round must drop its stale PR from the caller's `prs` list in place,
        so heal_prs() in the same pass does not escalate the pre-push headRefOid to the arbiter."""
        r = self.r
        tracker = mock.Mock()
        tracker.issue.return_value = {"title": "Fix pacing", "description": "d"}
        stale_pr = {"number": 42, "headRefName": "opencode/dr-5", "headRefOid": "oldsha", "isDraft": True}
        other_pr = {"number": 43, "headRefName": "opencode/dr-6", "headRefOid": "othersha", "isDraft": False}
        prs = [stale_pr, other_pr]

        def sh(*a, **k):
            if a[:3] == ("git", "rev-list", "--count"):
                return Done("1\n")
            return Done("")

        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "DR-5-cl.log")
            open(log, "w").write("Pushed fix.")
            st = {"cl": {"pid": 999999, "tree": d, "key": "DR-5", "issue": "DR-5", "log": log,
                         "base": "origin/opencode/dr-5", "branch": "opencode/dr-5",
                         "model": "sonnet", "effort": "", "base_sha": "oldsha"}}
            with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "sh", sh), \
                 mock.patch.object(r, "open_pr_for", lambda key: stale_pr if key == "DR-5" else None), \
                 mock.patch.object(r, "agy_refresh_pr", lambda *a, **k: None), \
                 mock.patch.object(r, "lane_ok", return_value=False), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                r.run_side("claude", [], st, prs)
        self.assertEqual([p["number"] for p in prs], [43])

    def _reap_model_error(self, base):
        """An Antigravity job that died on a model error with no commit; returns the states and owners set."""
        r, calls = self.r, []
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "DR-5-agy.log")
            open(log, "w").write('AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED"}')
            job = {"pid": 999999, "tree": d, "key": "DR-5", "issue": "DR-5", "log": log, "base": base, "branch": "b"}
            st = {"agy_done": ["DR-5"]}
            with mock.patch.object(r, "BACKEND", "github"), \
                 mock.patch.object(r, "issue", lambda k: {"title": "t", "description": "[agent=antigravity]\n\nd"}), \
                 mock.patch.object(r, "sh", lambda *a, **k: Done("0\n" if "rev-list" in a else "")), \
                 mock.patch.object(r, "commit_leftovers", lambda *a: False), \
                 mock.patch.object(r, "open_pr_for", lambda k: None), mock.patch.object(r, "comment", lambda *a: None), \
                 mock.patch.object(r, "set_description", lambda *a: None), \
                 mock.patch.object(r, "swap_owner", lambda i, a, b: calls.append(b)), \
                 mock.patch.object(r, "set_state", lambda i, s: calls.append(s)), \
                 mock.patch.object(r.subprocess, "run", lambda *a, **k: Done(returncode=1)):
                keep, _ = r._reap_side_job("antigravity", job, st, [])
        self.assertFalse(keep)
        return calls

    def test_retried_new_work_goes_back_to_the_queue(self):
        """The retry left the card in fx:building, but the queue takes only fx:ready: it sat there with no builder."""
        self.assertEqual(self._reap_model_error("origin/main"), ["fx:ready"])

    def test_fix_round_that_died_on_a_model_error_goes_to_claude(self):
        self.assertEqual(self._reap_model_error("origin/antigravity/dr-5")[-1], "fx:review")
        self.assertIn("owner:claude", self._reap_model_error("origin/antigravity/dr-5"))
