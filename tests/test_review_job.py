"""Reviews run as one background job per lane, so a long review does not hold the lane lock (PLA-1615)."""
import contextlib
import json
import os
import signal
import tempfile
import time
import unittest
from unittest import mock

import review as r


PR = {"number": 7, "headRefOid": "abc123", "headRefName": "factory/pla-7-x", "title": "PLA-7: x", "isDraft": False,
      "body": "generated-by-cyrus", "labels": [], "mergeable": "MERGEABLE", "commits": []}


class FakePopen:
    started = []

    def __init__(self, args, **kw):
        self.args, self.kw, self.pid = args, kw, 4242
        FakePopen.started.append(self)


def job_paths():
    d = tempfile.mkdtemp()
    return mock.patch.object(r, "REVIEW_JOB_FILE", os.path.join(d, "review-job.json"))


def a_job(path, **kw):
    return dict({"pr": 7, "sha": "abc123", "started": 1000, "pid": 4242, "pid_start": "t0", "file": path}, **kw)


class NoRealJobTest(unittest.TestCase):
    def test_a_test_run_cannot_write_the_live_job_file(self):
        self.assertFalse(r.REVIEW_JOB_FILE.startswith(r.HOME), r.REVIEW_JOB_FILE)


class StartTests(unittest.TestCase):
    def setUp(self):
        FakePopen.started = []

    def run_reviews(self, st, prs, env=None, local=None):
        reviewed = []
        with job_paths(), mock.patch.dict(os.environ, env or {}), mock.patch.dict(r.localcfg._LOCAL, local or {}), \
             mock.patch.object(r.subprocess, "Popen", FakePopen), \
             mock.patch.object(r, "pid_start", return_value="Sun Dec 20 10:00:00 2026"), \
             mock.patch.object(r, "review", lambda pr, st: reviewed.append(pr["number"])):
            for pr in prs:
                r.review_or_start(pr, st)
        return reviewed

    def test_one_job_per_lane(self):
        st = {}
        reviewed = self.run_reviews(st, [PR, dict(PR, number=8, headRefOid="def")])
        self.assertEqual(reviewed, [])  # nothing reviews inside the pass
        self.assertEqual(len(FakePopen.started), 1)
        self.assertEqual(st["review_job"]["pr"], 7)
        self.assertEqual(st["review_job"]["sha"], "abc123")
        self.assertEqual(st["review_job"]["pid"], 4242)
        self.assertEqual(st["review_job"]["pid_start"], "Sun Dec 20 10:00:00 2026")
        p = FakePopen.started[0]
        self.assertIn("--review-job", p.args)
        self.assertIn(st["review_job"]["file"], p.args)
        self.assertTrue(p.kw.get("start_new_session"))

    def test_each_job_has_its_own_files(self):
        st = {}
        self.run_reviews(st, [PR])
        first = st.pop("review_job")["file"]
        self.run_reviews(st, [dict(PR, number=8, headRefOid="def456")])
        self.assertIn("-7-abc123", first)
        self.assertIn("-8-def456", st["review_job"]["file"])

    def test_job_input_holds_the_pr_and_the_state(self):
        st = {"reviews": [[1, "PLA-1", "pass", "", []]]}
        with job_paths(), mock.patch.object(r.subprocess, "Popen", FakePopen), \
             mock.patch.object(r, "pid_start", return_value="x"):
            r.review_or_start(PR, st)
            job = json.load(open(st["review_job"]["file"]))
        self.assertEqual(job["pr"]["number"], 7)
        self.assertEqual(job["st"]["reviews"], st["reviews"])

    def test_inline_switch_keeps_the_old_way(self):
        st = {}
        reviewed = self.run_reviews(st, [PR, dict(PR, number=8)], env={"FACTORY_INLINE_REVIEW": "1"})
        self.assertEqual(reviewed, [7, 8])
        self.assertEqual(FakePopen.started, [])
        self.assertNotIn("review_job", st)

    def test_inline_switch_from_factory_local_env(self):
        st = {}
        reviewed = self.run_reviews(st, [PR], local={"FACTORY_INLINE_REVIEW": "1"})
        self.assertEqual(reviewed, [7])
        self.assertEqual(FakePopen.started, [])


class CollectTests(unittest.TestCase):
    def step(self, st, now, alive_start="t0", kill_ok=True):
        def kill(pid, sig):
            if not kill_ok:
                raise ProcessLookupError
        with mock.patch.object(r, "pid_start", return_value=alive_start), mock.patch.object(r.os, "kill", kill), \
             mock.patch.object(r.os, "killpg") as killpg, mock.patch.object(r, "set_status") as status, \
             mock.patch.object(r, "ask_owner") as owner, mock.patch.object(r, "sh") as sh:
            sh.return_value = mock.Mock(stdout=json.dumps(PR), returncode=0)
            r.review_job_step(st, now=now)
        return killpg, status, owner

    def test_running_job_stays(self):
        st = {"review_job": a_job("/nope/job.json")}
        killpg, status, _ = self.step(st, 1000 + 600)
        self.assertEqual(st["review_job"]["pr"], 7)
        killpg.assert_not_called()
        status.assert_not_called()

    def test_empty_pid_start_is_not_dead(self):
        st = {"review_job": a_job("/nope/job.json", pid_start="")}
        killpg, status, _ = self.step(st, 1000 + 600, alive_start="")
        self.assertEqual(st["review_job"]["pr"], 7)
        status.assert_not_called()
        st = {"review_job": a_job("/nope/job.json", pid_start="")}
        killpg, status, _ = self.step(st, 1000 + 600, alive_start="", kill_ok=False)
        self.assertIsNone(st["review_job"])

    def test_finished_job_is_cleared_and_its_state_merged(self):
        base = {"reviews": [[1, "PLA-1", "pass", "", []]], "arbitrated": ["s1"], "arbiter_fixed": [7],
                "held_followups": {"5": [{"title": "t"}]}, "reviews_today": {"day": "2026-12-20", "codex": 1}}
        after = {"reviews": [[1, "PLA-1", "pass", "", []], [2, "PLA-7", "fail", "", []]], "arbitrated": ["s1", "abc123"],
                 "arbiter_fixed": [7, 7], "held_followups": {}, "reviews_today": {"day": "2026-12-20", "codex": 2},
                 "runs": [[2, "PLA-7", 60, None]]}
        changes = {k: [base.get(k), after.get(k)] for k in after}
        path = os.path.join(tempfile.mkdtemp(), "review-job-7-abc123.json")
        open(path, "w").write("{}")
        # the pass changed state while the job ran
        st = {"reviews": [[1, "PLA-1", "pass", "", []]], "arbitrated": ["s1", "zz"], "arbiter_fixed": [7],
              "held_followups": {"5": [{"title": "t"}], "9": []}, "reviews_today": {"day": "2026-12-20", "codex": 1},
              "rereviewed": ["q"], "review_job": a_job(path)}
        with open(path + ".done", "w") as f:
            json.dump({"changes": changes, "kicked": ["iss-7"]}, f)
        with mock.patch.object(r, "KICKED", set()) as kicked:
            _, status, _ = self.step(st, 2000, alive_start="")
            self.assertEqual(kicked, {"iss-7"})
        self.assertFalse(os.path.exists(path + ".done"))
        self.assertFalse(os.path.exists(path))
        status.assert_not_called()
        self.assertIsNone(st["review_job"])
        self.assertEqual(st["reviews"][-1][2], "fail")
        self.assertEqual(st["arbitrated"], ["s1", "zz", "abc123"])
        self.assertEqual(st["arbiter_fixed"], [7, 7])  # counts survive: final_decision counts them
        self.assertEqual(st["held_followups"], {"9": []})
        self.assertEqual(st["reviews_today"]["codex"], 2)
        self.assertEqual(st["runs"], [[2, "PLA-7", 60, None]])
        self.assertEqual(st["rereviewed"], ["q"])

    def test_a_key_the_job_removed_is_removed_from_the_lane_state(self):
        # Dec 29: a job's quota probe removed agy_down_until; the merge wrote None and each later pass crashed on it.
        d = tempfile.mkdtemp()
        path = os.path.join(d, "review-job.json")
        base = {"agy_down_until": 5, "agy": {"id": 1}, "newer": 5}
        with open(path, "w") as f:
            json.dump({"pr": PR, "st": base}, f)

        def review(pr, st):
            del st["agy_down_until"], st["newer"]
            st["agy"] = None  # a stored None stays: it is a value

        with mock.patch.object(r, "STATE", os.path.join(d, "state.json")), \
             mock.patch.object(r, "review", review), mock.patch.object(r, "CURRENT", {}):
            r.review_job(path)
        st = {**base, "newer": 9, "review_job": a_job(path)}
        self.step(st, 1200, alive_start="")
        self.assertNotIn("agy_down_until", st)
        self.assertEqual(st["newer"], 9)  # the pass set a newer value while the job ran
        self.assertIsNone(st["agy"])
        self.assertIn("agy", st)

    def test_job_that_died_without_a_result_retries(self):
        st = {"review_job": a_job("/nope/job.json")}
        _, status, _ = self.step(st, 1200, alive_start="")
        self.assertIsNone(st["review_job"])
        sha, state, _ = status.call_args[0]
        self.assertEqual((sha, state), ("abc123", "error"))  # reviewed_recently: an error retries

    def test_external_sigterm_on_review_job_retries_instead_of_leaving_pending(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "review-job.json")
        with open(path, "w") as f:
            json.dump({"pr": PR, "st": {}}, f)

        def killed_review(pr, st):
            raise SystemExit(143)  # external SIGTERM (e.g. memory watchdog)

        with mock.patch.object(r, "STATE", os.path.join(d, "state.json")), \
             mock.patch.object(r, "review", killed_review), mock.patch.object(r, "CURRENT", {}):
            with self.assertRaises(SystemExit):
                r.review_job(path)
        st = {"review_job": a_job(path)}
        _, status, owner = self.step(st, 1200, alive_start="")
        self.assertIsNone(st["review_job"])
        self.assertEqual(status.call_args[0][:2], ("abc123", "error"))
        owner.assert_not_called()

    def test_hung_job_gets_sigterm_and_the_next_pass_collects_it(self):
        path = os.path.join(tempfile.mkdtemp(), "job.json")
        st = {"review_job": a_job(path)}
        killpg, status, _ = self.step(st, 1000 + r.REVIEW_JOB_LIMIT + 1)
        killpg.assert_called_once_with(4242, r.signal.SIGTERM)
        self.assertTrue(st["review_job"]["stopped"])  # not cleared: the job's finally blocks still run
        status.assert_not_called()
        self.assertEqual(st["review_stops"], {"abc123": 1})
        with open(path + ".done", "w") as f:  # the job's SIGTERM handler wrote a partial result
            json.dump({"changes": {"runs": [None, [[1, "PLA-7", 9, None]]]}, "kicked": []}, f)
        _, status, owner = self.step(st, 1000 + r.REVIEW_JOB_LIMIT + 200, alive_start="")
        self.assertIsNone(st["review_job"])
        self.assertEqual(st["runs"], [[1, "PLA-7", 9, None]])
        self.assertEqual(status.call_args[0][:2], ("abc123", "error"))
        owner.assert_not_called()
        self.assertFalse(r.reviewed_recently({"state": "error", "updated_at": "2026-12-20T10:00:00Z"},
                                             "2026-12-20T10:06:00Z"))

    def test_a_job_that_ignores_sigterm_gets_sigkill(self):
        st = {"review_job": a_job("/nope/job.json", stopped=True)}
        killpg, _, _ = self.step(st, 1000 + r.REVIEW_JOB_LIMIT + 200)
        killpg.assert_called_once_with(4242, r.signal.SIGKILL)
        self.assertEqual(st["review_job"]["pr"], 7)

    def test_second_stop_on_the_same_head_goes_to_the_owner(self):
        st = {"review_job": a_job("/nope/job.json"), "review_stops": {"abc123": 1}}
        self.step(st, 1000 + r.REVIEW_JOB_LIMIT + 1)
        self.assertEqual(st["review_stops"], {"abc123": 2})
        _, status, owner = self.step(st, 1000 + r.REVIEW_JOB_LIMIT + 200, alive_start="")
        self.assertIsNone(st["review_job"])
        self.assertEqual(status.call_args[0][:2], ("abc123", "failure"))  # no new review
        self.assertEqual(owner.call_args[0][0]["number"], 7)

    def test_limit_leaves_room_for_long_reviews(self):
        self.assertGreaterEqual(r.REVIEW_JOB_LIMIT, 4 * 3600)

    def test_a_reused_pid_is_not_stopped(self):
        st = {"review_job": a_job("/nope/job.json")}
        killpg, _, _ = self.step(st, 1000 + r.REVIEW_JOB_LIMIT + 1, alive_start="other")
        killpg.assert_not_called()
        self.assertIsNone(st["review_job"])


class JobTests(unittest.TestCase):
    def test_job_runs_review_and_never_writes_the_lane_state(self):
        d = tempfile.mkdtemp()
        lane_state = os.path.join(d, "state.json")
        with open(lane_state, "w") as f:
            f.write('{"lane": 1}')
        path = os.path.join(d, "review-job.json")
        with open(path, "w") as f:
            json.dump({"pr": PR, "st": {"reviews": [], "arbitrated": ["s1"]}}, f)

        def fake_review(pr, st):
            r.doing("reviewing", st)  # GitHub projects save state here
            st["arbitrated"].append(pr["headRefOid"])
            st["reviews_today"] = {"day": "d", "codex": 1}
            r.note_kick("iss-7", r.AT + " fix it")  # what comment() does for a fix round

        with mock.patch.object(r, "STATE", lane_state), mock.patch.object(r, "BACKEND", "github"), \
             mock.patch.object(r, "review", fake_review), mock.patch.object(r, "CURRENT", {}):
            r.KICKED.clear()
            try:
                r.review_job(path)
            finally:
                r.KICKED.clear()
            self.assertEqual(r.STATE, lane_state)
        self.assertEqual(open(lane_state).read(), '{"lane": 1}')
        out = json.load(open(path + ".done"))
        self.assertEqual(out["changes"]["arbitrated"], [["s1"], ["s1", "abc123"]])
        self.assertEqual(out["changes"]["reviews_today"], [None, {"day": "d", "codex": 1}])
        self.assertNotIn("now", out["changes"])
        self.assertNotIn("reviews", out["changes"])
        self.assertEqual(out["kicked"], ["iss-7"])
        self.assertEqual(sorted(os.listdir(d)), ["review-job.json", "review-job.json.done", "state.json"])

    def test_job_crash_marks_the_pr_like_an_inline_crash(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "review-job.json")
        with open(path, "w") as f:
            json.dump({"pr": PR, "st": {}}, f)

        def boom(pr, st):
            st["reviews_today"] = {"day": "d", "claude": 1}
            raise RuntimeError("gh down")

        with mock.patch.object(r, "STATE", os.path.join(d, "state.json")), mock.patch.object(r, "review", boom), \
             mock.patch.object(r, "set_status") as status, mock.patch.object(r, "CURRENT", {}):
            r.review_job(path)
        status.assert_called_once_with("abc123", "error", "review crashed: gh down")
        self.assertIn("reviews_today", json.load(open(path + ".done"))["changes"])


    def write_job(self, st):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "review-job.json")
        with open(path, "w") as f:
            json.dump({"pr": PR, "st": st}, f)
        return d, path

    def test_sigterm_still_writes_the_result_and_cleans_up(self):
        d, path = self.write_job({})
        cleaned = []

        def slow_review(pr, st):
            st["reviews_today"] = {"day": "d", "codex": 1}
            try:
                os.kill(os.getpid(), signal.SIGTERM)  # the pass stops a hung job
                time.sleep(5)
            finally:
                cleaned.append("worktree removed")

        old = signal.getsignal(signal.SIGTERM)
        with mock.patch.object(r, "STATE", os.path.join(d, "state.json")), mock.patch.object(r, "review", slow_review), \
             mock.patch.object(r, "set_status") as status, mock.patch.object(r, "CURRENT", {}):
            with self.assertRaises(SystemExit):
                r.review_job(path)
        self.assertEqual(signal.getsignal(signal.SIGTERM), old)
        self.assertEqual(cleaned, ["worktree removed"])
        status.assert_not_called()  # the pass decides: retry or owner
        self.assertIn("reviews_today", json.load(open(path + ".done"))["changes"])

    def test_job_merges_nothing_into_a_main_that_turned_red(self):
        d, path = self.write_job({})
        lane_state = os.path.join(d, "state.json")
        with open(lane_state, "w") as f:
            json.dump({"main_red": {"issue": "PLA-99"}}, f)
        seen = []

        def fake_review(pr, st):
            seen.append(r.merge_paused(st, pr))
            seen.append("main_red" in st)

        with mock.patch.object(r, "STATE", lane_state), mock.patch.object(r, "review", fake_review), \
             mock.patch.object(r, "CURRENT", {}):
            r.review_job(path)
        self.assertEqual(seen, [True, False])
        self.assertEqual(json.load(open(lane_state)), {"main_red": {"issue": "PLA-99"}})
        self.assertFalse(r.merge_paused({}, PR))  # outside a job: the pass's own state

    def test_job_reads_main_red_from_its_state_when_the_lane_file_is_bad(self):
        d, path = self.write_job({"main_red": {"issue": "PLA-99"}})
        seen = []
        with mock.patch.object(r, "STATE", os.path.join(d, "missing.json")), \
             mock.patch.object(r, "review", lambda pr, st: seen.append(r.merge_paused(st, pr))), \
             mock.patch.object(r, "CURRENT", {}):
            r.review_job(path)
        self.assertEqual(seen, [True])


class PrTreeTests(unittest.TestCase):
    def tree(self, fail):
        work = tempfile.mkdtemp()

        def sh(*args, **kw):
            return mock.Mock(returncode=1 if fail in args else 0, stdout="", stderr="boom")

        with mock.patch.object(r, "sh", sh), mock.patch.object(r, "WORK", work):
            with self.assertRaises(RuntimeError):
                with r.pr_tree("PLA-7", "abc123"):
                    self.fail("reviewed an empty folder")
        return work

    def test_failed_fetch_raises(self):
        self.tree("fetch")

    def test_failed_worktree_add_raises_and_leaves_no_folder(self):
        self.assertEqual(os.listdir(self.tree("add")), [])


class PassTests(unittest.TestCase):
    def run_one_pass(self, st, prs, **extra):
        """One run_pass over prs with every outside call mocked."""
        gh = mock.Mock(stdout=json.dumps(prs), returncode=0)
        patches = dict(dict(PRIMARY=False, BACKEND="github", SIDE_LANES={},
                       warn_unknown_settings=mock.Mock(), flush_mail=mock.Mock(), sh=mock.Mock(return_value=gh),
                       file_held_followups=mock.Mock(), factory_issues=mock.Mock(return_value=[]),
                       update_linear_stats=mock.Mock(), write_issue_files=mock.Mock(), refresh_crashes=mock.Mock(),
                       disk_low=mock.Mock(return_value=False), free_gb=mock.Mock(return_value=100),
                       promote_backlog=mock.Mock(return_value=False), plan_github=mock.Mock(),
                       handle_owner_comments=mock.Mock(), main_gate=mock.Mock(), read_cyrus_log=mock.Mock(return_value=""),
                       statuses=mock.Mock(return_value=[]), set_status=mock.Mock(), doing=mock.Mock(),
                       pid_start=mock.Mock(return_value="t0"),
                       merge_passed_prs=mock.Mock(),
                       merge_owner_approved=mock.Mock(), heal=mock.Mock(), check_stall=mock.Mock()), **extra)
        with contextlib.ExitStack() as stack:
            stack.enter_context(job_paths())
            stack.enter_context(mock.patch.object(r.subprocess, "Popen", side_effect=AssertionError("second job")))
            stack.enter_context(mock.patch.object(r.os, "killpg", side_effect=AssertionError("job stopped")))
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(r, name, value))
            r.run_pass(st)

    def test_running_job_does_not_block_merges(self):
        st = {"review_job": {"pr": 7, "sha": "abc123", "started": time.time(), "pid": 4242, "pid_start": "t0"}}
        merged, reviewed = [], []
        self.run_one_pass(st, [PR, dict(PR, number=8, headRefOid="def")],
                          review=lambda pr, st: reviewed.append(pr["number"]),
                          merge_passed_prs=lambda prs, st, issues, live: merged.append([p["number"] for p in prs]))
        self.assertEqual(reviewed, [])
        self.assertEqual(merged, [[7, 8]])
        self.assertEqual(st["review_job"]["pr"], 7)

    def test_the_free_job_goes_to_the_oldest_pr(self):
        # 2026-12-21: gh lists the newest PR first, so newer PRs took each free job and an older one waited.
        asked = []
        self.run_one_pass({}, [dict(PR, number=8, headRefOid="def"), PR],
                          review_or_start=lambda pr, st: asked.append(pr["number"]))
        self.assertEqual(asked, [7, 8])

    def test_pr_on_a_merged_base_branch_moves_to_main(self):
        # 2026-12-21: two PRs were opened on a branch that had merged already; a merge would have missed main.
        def moved(prs, merged):
            calls = []
            def fake(*a, **k):
                calls.append(a)
                return mock.Mock(stdout=json.dumps(merged), returncode=0)
            with mock.patch.object(r, "sh", fake):
                r.retarget_merged_bases(prs)
            return [a[3] for a in calls if a[:3] == ("gh", "pr", "edit")]
        stale = dict(PR, baseRefName="factory/pla-6-x")
        self.assertEqual(moved([stale], [{"number": 6}]), ["7"])
        self.assertEqual(moved([stale], []), [])  # the base is not merged: a real stack
        self.assertEqual(moved([dict(PR, baseRefName="main")], [{"number": 6}]), [])
        parent = dict(PR, number=6, headRefName="factory/pla-6-x", baseRefName="main")
        self.assertEqual(moved([stale, parent], [{"number": 5}]), [])  # the base branch has an open PR again

    def test_each_pass_checks_the_base_branches(self):
        seen = []
        self.run_one_pass({}, [PR], retarget_merged_bases=lambda prs: seen.append([p["number"] for p in prs]),
                          review_or_start=mock.Mock())
        self.assertEqual(seen, [[7]])

    def test_merge_step_leaves_the_pr_under_review(self):
        st = {"review_job": {"pr": 7, "sha": "abc123"}}
        with mock.patch.object(r, "statuses") as statuses:
            r.merge_passed_prs([PR], st, [], set())
        statuses.assert_not_called()

    def test_heal_leaves_the_pr_under_review(self):
        st = {"review_job": {"pr": 7, "sha": "abc123"}}
        with mock.patch.object(r, "read_cyrus_log", return_value=""), mock.patch.object(r, "statuses") as statuses:
            r.heal_prs(st, [PR], [], set(), 10000)
        statuses.assert_not_called()

    def test_heal_rereview_waits_for_the_busy_job(self):
        st = {"review_job": {"pr": 9, "sha": "zzz"}}
        with mock.patch.object(r, "read_cyrus_log", return_value=""), \
             mock.patch.object(r, "pr_key", return_value="PLA-7"), \
             mock.patch.object(r, "statuses", return_value=[{"state": "failure", "updated_at": "2026-12-20T10:00:00Z",
                                                             "description": "codex: fail"}]), \
             mock.patch.object(r, "review") as rev, mock.patch.object(r, "issue") as iss:
            r.heal_prs(st, [PR], [], set(), r.calendar.timegm((2026, 12, 20, 11, 0, 0)))
        rev.assert_not_called()
        iss.assert_not_called()
        self.assertEqual(st.get("rereviewed"), [])

    def test_heal_rereview_waits_while_arbiter_fix_is_pending(self):
        now = r.calendar.timegm((2026, 12, 20, 11, 0, 0))
        st = {"arbiter_fix_at": {"abc123": now - 600}, "arbiter_fix_text": {"abc123": "fix plan"}}
        with mock.patch.object(r, "read_cyrus_log", return_value=""), \
             mock.patch.object(r, "pr_key", return_value="PLA-7"), \
             mock.patch.object(r, "statuses", return_value=[{"state": "failure", "updated_at": "2026-12-20T10:40:00Z",
                                                             "description": "pre-check: fail"}]), \
             mock.patch.object(r, "review_or_start") as rev, mock.patch.object(r, "issue", return_value={"id": "1", "description": ""}), \
             mock.patch.object(r, "escalate") as esc:
            r.heal_prs(st, [PR], [], set(), now)
        rev.assert_not_called()
        esc.assert_not_called()
        self.assertEqual(st.get("rereviewed", []), [])

    def test_pass_refreshes_prs_after_review_job_finishes(self):
        now = time.time()
        st = {"review_job": {"pr": 7, "sha": "abc123", "started": now - 60, "pid": 4242, "pid_start": "t0", "file": "/tmp/j"}}
        draft_pr = dict(PR, isDraft=True)
        pr_lists = iter([json.dumps([PR]), json.dumps([draft_pr])])
        healed = []

        def fake_sh(*args, **kw):
            if args[:3] == ("gh", "pr", "list"):
                return mock.Mock(stdout=next(pr_lists), returncode=0)
            return mock.Mock(stdout="", returncode=0)

        def finish_on_second(s):
            if s.get("_seen"):
                s["review_job"] = None
            else:
                s["_seen"] = True

        self.run_one_pass(st, [PR], sh=fake_sh,
                          review_job_step=finish_on_second,
                          heal=lambda s, prs, issues: healed.append([p["isDraft"] for p in prs]))
        self.assertEqual(healed, [[True]])


class MergeTests(unittest.TestCase):
    def test_three_way_merge(self):
        self.assertEqual(r.merge3([1, 2], [1, 2, 3], [2, 4]), [2, 3, 4])
        self.assertEqual(r.merge3({"a": 1}, {"a": 1, "b": 2}, {"a": 5}), {"a": 5, "b": 2})
        self.assertEqual(r.merge3({"a": 1}, {"a": 9}, {"a": 1}), {"a": 9})  # job did not touch it
        self.assertEqual(r.merge3(None, None, 3), 3)
        self.assertEqual(r.merge3(None, ["p"], ["j"]), ["p", "j"])  # both made the key while the job ran
        self.assertEqual(r.merge3(None, {"p": 1}, {"j": 2}), {"p": 1, "j": 2})
        self.assertEqual(r.merge3(1, 2, 3), 2)  # the pass's newer value (a probe) wins over the job's
        self.assertEqual(r.merge3(1, 1, 3), 3)
        self.assertEqual(r.merge3({"codex_checked": 1}, {"codex_checked": 5}, {"codex_checked": 3}), {"codex_checked": 5})


if __name__ == "__main__":
    unittest.main()
