import unittest

import os
import tempfile
import time
import calendar

from supervise import (find_problems, held_builders, last_events, lock_waiters, loop_age, new_problems, newest_process_starts, no_pr_counts,
                       queued_only, queued_sessions, quiet_issues, review_issues, reviewed_lately, session_activity,
                       session_starts)

NOW = 1_000_000.0
MIN = 60


def pr(number, minutes_ago, draft=False, labels=(), branch=None, repo="appone"):
    return {"repo": repo, "number": number, "isDraft": draft, "labels": list(labels),
            "updated": NOW - minutes_ago * MIN, "branch": branch or f"jp/pla-{number}-x"}


class FindProblemsTests(unittest.TestCase):
    """2026-12-01: most 15-minute supervise ticks found nothing, yet each re-read a 237k-token session."""

    def test_all_flowing_is_silent(self):
        prs = [pr(1, 5), pr(2, 50, draft=True, branch="jp/pla-2-x")]
        self.assertEqual(find_problems({}, prs, live={"PLA-2": 5 * MIN}, log_age=60, now=NOW), [])

    def test_main_red(self):
        self.assertEqual(find_problems({"appone": {"issue": "PLA-9"}}, [], live=set(), log_age=0, now=NOW),
                         ["appone main is red (PLA-9)"])

    def test_owner_session_pr_is_not_a_factory_problem(self):
        """appthree#71 (2026-12-06): branch coin-holder-sound came from an owner chat session. review.py never
        reviews a branch with no PLA key, so a wake at 30 min found nothing to fix."""
        prs = [pr(71, 31, branch="coin-holder-sound", repo="appthree"),
               pr(72, 31, draft=True, branch="coin-holder-wip", repo="appthree")]
        self.assertEqual(find_problems({}, prs, live={}, log_age=0, now=NOW), [])

    def test_ready_pr_not_reviewed_for_30_min(self):
        self.assertEqual(find_problems({}, [pr(7, 31)], live=set(), log_age=0, now=NOW),
                         ["appone#7 is ready but untouched for 31 min"])

    def test_ready_pr_waits_for_red_main(self):
        """PR #782 (2026-12-02): passed and waited for green main; the red main is its own problem."""
        self.assertEqual(find_problems({"appone": {"issue": "PLA-9"}}, [pr(7, 33)], live=set(), log_age=0, now=NOW),
                         ["appone main is red (PLA-9)"])

    def test_ready_pr_waits_for_live_builder(self):
        """appthree#51 (2026-12-05): review.py waits while the builder session runs (it was recording a motion
        video); a hung builder is reported by its own LONG_RUN line."""
        self.assertEqual(find_problems({}, [pr(7, 31)], live={"PLA-7": 10 * MIN}, log_age=0, now=NOW), [])

    def test_ready_pr_waits_for_running_review(self):
        """2026-12-15: a fix round pushed, then a slow local-model re-review ran for 8 min with its cwd in
        review-worktrees; the check called the PR untouched 36 min and woke a supervisor for nothing."""
        self.assertEqual(find_problems({}, [pr(7, 36)], live={}, log_age=0, now=NOW, reviewing={"PLA-7"}), [])

    def test_ready_pr_queued_behind_a_running_review(self):
        """2026-12-21: a lane reviews one PR at a time. A fixed PR waited 33 min behind three older PRs, and the
        check woke a supervisor for a queue that moved. Another lane's review is no excuse, nor is a 2 h wait."""
        running = pr(6, 5)
        self.assertEqual(find_problems({}, [running, pr(7, 33)], live={}, log_age=0, now=NOW, reviewing={"PLA-6"}), [])
        self.assertEqual(find_problems({}, [pr(6, 5, repo="apptwo"), pr(7, 33)], live={}, log_age=0, now=NOW,
                                       reviewing={"PLA-6"}), ["appone#7 is ready but untouched for 33 min"])
        self.assertEqual(find_problems({}, [running, pr(7, 120)], live={}, log_age=0, now=NOW, reviewing={"PLA-6"}),
                         ["appone#7 is ready but untouched for 120 min"])

    def test_ready_pr_queued_in_the_gap_between_two_reviews(self):
        """2026-12-21: one review ended and the next job had no worktree yet when the check ran, so the lane looked
        idle and a PR queued for 53 min woke a supervisor. A lane that reviewed lately still moves its queue."""
        self.assertEqual(find_problems({}, [pr(7, 53)], live={}, log_age=0, now=NOW, moving={"appone"}), [])
        self.assertEqual(find_problems({}, [pr(7, 53)], live={}, log_age=0, now=NOW, moving={"apptwo"}),
                         ["appone#7 is ready but untouched for 53 min"])
        self.assertEqual(find_problems({}, [pr(7, 120)], live={}, log_age=0, now=NOW, moving={"appone"}),
                         ["appone#7 is ready but untouched for 120 min"])

    def test_reviewed_lately_reads_the_lane_log(self):
        now = time.mktime(time.strptime("2026-12-21 11:53:10", "%Y-%m-%d %H:%M:%S"))
        gate = "12-21 11:53:01 main gate on ab12 waits: 5-minute load 48 is above 40"
        self.assertTrue(reviewed_lately(["12-21 11:50:40 review PR #6 (PLA-6): pass by codex", gate], now))
        self.assertTrue(reviewed_lately(["12-21 11:53:03 review job started for PR #6 at ab12", gate], now))
        self.assertFalse(reviewed_lately(["12-21 11:20:00 review PR #6 (PLA-6): pass by codex", gate], now))
        self.assertFalse(reviewed_lately([gate, "no stamp"], now))
        january = time.mktime(time.strptime("2027-01-05 09:00:00", "%Y-%m-%d %H:%M:%S"))
        self.assertFalse(reviewed_lately(["12-21 11:53:03 review PR #6 (PLA-6): pass by codex"], january))

    def test_review_issues_reads_review_worktree_cwds(self):
        out = "p1\nfcwd\nn/h/factory/review-worktrees/PLA-7-ab12cd\np2\nfcwd\nn/h/factory/review-worktrees/plan-x1\n"
        self.assertEqual(review_issues(out), {"PLA-7"})

    def test_needs_owner_pr(self):
        self.assertEqual(find_problems({}, [pr(7, 40, labels=["needs-owner"])], live=set(), log_age=0, now=NOW),
                         ["appone#7 needs the owner (untouched 40 min)"])

    def test_needs_owner_pr_with_live_fix_round_is_quiet(self):
        """2026-12-19: a needs-owner PR got an art fix round; the builder ran 48 min, yet the check woke a
        supervisor that found the work already moving."""
        self.assertEqual(find_problems({}, [pr(7, 40, labels=["needs-owner"])], live={"PLA-7": 48 * MIN},
                                       log_age=0, now=NOW), [])

    def test_red_main_with_live_fix_builder_is_quiet(self):
        """2026-12-19: main went red, review.py sent the fix 14 min before; the check woke a supervisor anyway.
        A hung fix builder still shows by its own LONG_RUN line."""
        self.assertEqual(find_problems({"appone": {"issue": "PLA-9"}}, [], live={"PLA-9": 14 * MIN},
                                       log_age=0, now=NOW), [])

    def test_draft_with_no_live_builder(self):
        self.assertEqual(find_problems({}, [pr(8, 45, draft=True, branch="jp/pla-8-x")], live=set(), log_age=0, now=NOW),
                         ["appone#8 draft untouched 45 min and no live builder for PLA-8"])

    def test_factory_loop_dead(self):
        self.assertEqual(find_problems({}, [], live=set(), log_age=31 * MIN, now=NOW),
                         ["review.log and state.json untouched for 31 min: factory loop may be dead"])


    def test_builder_running_over_an_hour(self):
        """2026-12-03: owner asked for a check on agents that hang or run too long."""
        self.assertEqual(find_problems({}, [], live={"PLA-5": 61 * MIN, "PLA-6": 20 * MIN}, log_age=0, now=NOW),
                         ["PLA-5 builder running 61 min: may be hung"])

    def test_long_builder_with_fresh_activity_is_not_hung(self):
        """PLA-1231 (2026-12-07): a 61-minute OpenCode builder had edited its worktree 7 minutes before; this
        was the third false 'may be hung' wake of the day (PLA-1227, PLA-1224)."""
        live = {"PLA-5": 61 * MIN, "PLA-6": 90 * MIN, "PLA-7": 70 * MIN}
        quiet = {"PLA-5": 7 * MIN, "PLA-6": 25 * MIN}
        self.assertEqual(find_problems({}, [], live=live, log_age=0, now=NOW, quiet=quiet),
                         ["PLA-6 builder running 90 min: may be hung", "PLA-7 builder running 70 min: may be hung"])

    def test_issue_that_keeps_ending_with_no_pr(self):
        """PLA-1057 (2026-12-03): Codex ended 3 sessions with only a test and no PR."""
        self.assertEqual(find_problems({}, [], live={}, log_age=0, now=NOW, no_pr={"PLA-1057": 3, "PLA-9": 1}),
                         ["PLA-1057 ended 3 times in 6 h with no PR: builder is stuck"])


class HelperTests(unittest.TestCase):
    def test_no_pr_counts_only_the_last_six_hours_and_skips_issues_with_a_pr(self):
        now = time.mktime((2026, 12, 3, 13, 0, 0, 0, 0, -1))
        lines = ["12-03 02:15:18 heal: PLA-1050 ended with no PR, so it holds no slot",
                 "12-03 11:41:47 review PR #814 (PLA-1061): fail by pre-check",
                 "12-03 11:56:18 heal: PLA-1061 ended with no PR, so it holds no slot",
                 "12-03 10:40:40 heal: PLA-1057 ended with no PR, so it holds no slot",
                 "12-03 12:47:42 heal: PLA-1057 ended with no PR, so it holds no slot",
                 "12-01 09:00:00 heal: PLA-1 ended with no PR, so it holds no slot",
                 "12-03 11:00:00 dispatched PLA-2 to codex"]
        self.assertEqual(no_pr_counts(lines, now), {"PLA-1057": 2})


class SessionStartTests(unittest.TestCase):
    """PLA-1057 (2026-12-03): the Codex builder runs in the app-server daemon, outside the worktree,
    so process age says nothing; the Cyrus session start does."""

    def test_last_start_per_issue(self):
        lines = ["2026-12-03T18:11:24.354Z [INFO ] [EdgeWorker] {session=a, issue=PLA-1057} Starting agent session for issue PLA-1057",
                 "2026-12-03T19:00:44.635Z [INFO ] [EdgeWorker] {session=b, issue=PLA-1057} Starting agent session for issue PLA-1057",
                 "2026-12-03T19:00:45.000Z [INFO ] other"]
        self.assertEqual(session_starts(lines), {"PLA-1057": calendar.timegm((2026, 12, 3, 19, 0, 44, 0, 0, 0))})

    def test_ended_session_has_no_start(self):
        """PLA-1137 (2026-12-05): its session ended at 02:29, but a short process in the old worktree
        made supervise report 'builder running 684 min'."""
        lines = ["2026-12-05T08:20:55.298Z [INFO ] [EdgeWorker] {session=a, issue=PLA-1137} Starting agent session for issue PLA-1137",
                 "2026-12-05T08:29:48.513Z [INFO ] [AgentSessionManager] {session=a, platform=linear, issue=PLA-1137} Session completed (subtype: success)",
                 "2026-12-05T08:30:00.000Z [INFO ] [EdgeWorker] {session=b, issue=PLA-9} Starting agent session for issue PLA-9",
                 "2026-12-05T08:31:00.000Z [INFO ] [EdgeWorker] Stopped 1 sessions for unassigned issue PLA-9"]
        self.assertEqual(session_starts(lines), {})


class LastEventsTests(unittest.TestCase):
    """PLA-1224 (2026-12-07): a Claude fix round ran 63 min with a Cyrus tool_progress event every 30 s."""

    def test_last_cyrus_line_per_issue(self):
        lines = ["2026-12-07T23:09:14.008Z [INFO ] [EdgeWorker] {session=a, platform=linear, issue=PLA-1227} [event:message_emitted]",
                 "2026-12-07T23:11:44.038Z [WARN ] [AgentSessionManager] {session=a, platform=linear, issue=PLA-1227} Unknown message type",
                 "2026-12-07T23:12:00.000Z [INFO ] other"]
        self.assertEqual(last_events(lines), {"PLA-1227": calendar.timegm((2026, 12, 7, 23, 11, 44, 0, 0, 0))})


class SessionActivityTests(unittest.TestCase):
    """PLA-1786 (2026-12-29): an OpenCode builder waited 70 min for the simulator lock. It posted Linear thoughts,
    but OpenCode logs nothing to Cyrus and the worktree did not change, so supervise woke Claude for 'may be hung'."""

    def test_newest_activity_per_issue(self):
        nodes = [{"issue": {"identifier": "PLA-1786"}, "updatedAt": "2026-12-29T06:49:12.150Z"},
                 {"issue": {"identifier": "PLA-1786"}, "updatedAt": "2026-12-28T20:00:00.000Z"},
                 {"issue": None, "updatedAt": "2026-12-29T06:00:00.000Z"}]
        self.assertEqual(session_activity(nodes), {"PLA-1786": calendar.timegm((2026, 12, 29, 6, 49, 12, 0, 0, 0))})

    def test_linear_activity_makes_builder_not_quiet(self):
        quiet = quiet_issues(["PLA-999999"], [], NOW, activity={"PLA-999999": NOW - 5 * MIN})
        self.assertEqual(quiet, {"PLA-999999": 5 * MIN})


class ProcessStartTests(unittest.TestCase):
    """PLA-1495 (2026-12-18): a Codex art builder made files in /tmp and started an ssh mesh job 5 min before,
    yet logged no Cyrus event and changed no worktree file, so supervise woke Claude for 'may be hung'."""

    def test_newest_process_start_per_worktree(self):
        lsof = "p3679\nn/Users/x/.cyrus/worktrees/PLA-1495\np290\nn/Users/x/.cyrus/worktrees/PLA-1495\n" \
               "p11\nn/Users/x/.cyrus/agy-worktrees/PLA-9\np12\nn/Users/x/dev/other\n"
        ps = "  3679   05:42\n  290   07:38\n   11 1-02:03:04\n   12   00:01\n"
        self.assertEqual(newest_process_starts(lsof, ps, NOW),
                         {"PLA-1495": NOW - (5 * 60 + 42), "PLA-9": NOW - (26 * 3600 + 3 * 60 + 4)})


class LockWaitTests(unittest.TestCase):
    """2027-01-01: a builder's test and balance runs waited 67 min on the shared simulator lock behind the
    main gate. supervise woke Claude for 'may be hung'; a lockf with no child only waits for its turn."""

    def test_lockf_with_no_child_waits(self):
        lsof = "p21077\nn/Users/x/.cyrus/worktrees/PLA-44\np500\nn/Users/x/.cyrus/worktrees/PLA-45\n" \
               "p600\nn/Users/x/dev/other\n"
        ps = "21077 21076 lockf\n  500   499 lockf\n  501   500 bash\n  600     1 lockf\n"
        self.assertEqual(lock_waiters(lsof, ps), {"PLA-44"})


class NewProblemsTests(unittest.TestCase):
    def test_same_problem_wakes_once_per_six_hours(self):
        seen = {}
        self.assertEqual(new_problems(["a"], seen, NOW), ["a"])
        self.assertEqual(new_problems(["a"], seen, NOW + 3600), [])
        self.assertEqual(new_problems(["a"], seen, NOW + 7 * 3600), ["a"])

    def test_minutes_in_text_do_not_make_a_new_problem(self):
        seen = {}
        new_problems(["appone#7 is ready but untouched for 31 min"], seen, NOW)
        self.assertEqual(new_problems(["appone#7 is ready but untouched for 46 min"], seen, NOW + 900), [])

    def test_needs_owner_wakes_once_a_day(self):
        seen = {}
        p = "apptwo#48 needs the owner (untouched 40 min)"
        self.assertEqual(new_problems([p], seen, NOW), [p])
        self.assertEqual(new_problems([p], seen, NOW + 7 * 3600), [])
        self.assertEqual(new_problems([p], seen, NOW + 25 * 3600), [p])


class LoopAgeTests(unittest.TestCase):
    """2026-12-01: review.py ran every 2 min and wrote state.json, but logged nothing for 34 min; a false 'loop dead' wake."""

    def test_quiet_log_with_fresh_state_is_alive(self):
        d = tempfile.mkdtemp()
        log, state = os.path.join(d, "review.log"), os.path.join(d, "state.json")
        for f in (log, state):
            open(f, "w").close()
        os.utime(log, (NOW - 34 * MIN, NOW - 34 * MIN))
        os.utime(state, (NOW - 1 * MIN, NOW - 1 * MIN))
        self.assertEqual(loop_age([log, state], NOW), 1 * MIN)

    def test_missing_file_is_skipped(self):
        d = tempfile.mkdtemp()
        log = os.path.join(d, "review.log")
        open(log, "w").close()
        os.utime(log, (NOW - 40 * MIN, NOW - 40 * MIN))
        self.assertEqual(loop_age([log, os.path.join(d, "nope")], NOW), 40 * MIN)


class PromptReadsAgentsMd(unittest.TestCase):
    def test_supervisor_is_told_to_read_agents_md(self):
        import supervise
        self.assertIn("~/dev/forgewright/AGENTS.md", supervise.PROMPT)
        supervise.PROMPT.format(problems="- x")  # still formats with the one placeholder


class QueuedSessionTests(unittest.TestCase):
    """appone #879 / appthree #112 (2026-12-08): Cyrus held both fix rounds in its queue (5 running at the
    maxConcurrentSessions limit). A queued session has no process, so supervise woke Claude for 'no live builder'."""

    START = "2026-12-08T21:17:08.698Z [INFO ] [EdgeWorker] {session=fa7c, issue=PLA-1265} Starting agent session for issue PLA-1265"
    AT = calendar.timegm((2026, 12, 8, 21, 17, 8, 0, 0, 0))

    def test_start_with_no_session_started_event_is_queued(self):
        lines = [self.START, "2026-12-08T21:17:08.751Z [INFO ] [EdgeWorker] Session start queued: 5 running, 5 waiting"]
        self.assertEqual(queued_sessions(lines, self.AT + 40 * MIN), {"PLA-1265": 40 * MIN})

    def test_started_session_is_not_queued(self):
        lines = [self.START, "2026-12-08T21:59:00.000Z [INFO ] [EdgeWorker] {session=fa7c, platform=linear, "
                             "issue=PLA-1265} [event:session_started] {}"]
        self.assertEqual(queued_sessions(lines, self.AT + 50 * MIN), {})

    def test_ended_or_very_old_start_is_not_queued(self):
        ended = [self.START, "2026-12-08T21:20:00.000Z [INFO ] [EdgeWorker] Stopped 1 sessions for unassigned issue PLA-1265"]
        self.assertEqual(queued_sessions(ended, self.AT + 10 * MIN), {})
        self.assertEqual(queued_sessions([self.START], self.AT + 4 * 3600), {})  # killed, not queued

    def test_queued_draft_is_not_reported(self):
        prs = [{"repo": "appthree", "number": 112, "isDraft": True, "updated": NOW - 40 * MIN, "labels": [],
                "branch": "examplefactory/pla-1265-x"}]
        live = queued_sessions([self.START], self.AT + 40 * MIN)
        self.assertEqual(find_problems({}, prs, live, 0, NOW, quiet={"PLA-1265": 40 * MIN}), [])

    def test_queued_over_an_hour_is_not_hung(self):
        """appone #879 (2026-12-08): the fix round waited 67 min in the Cyrus queue behind four live
        sessions. supervise woke Claude for 'builder running 67 min: may be hung'; no builder had started."""
        live = {"PLA-1249": 67 * MIN, "PLA-5": 61 * MIN}
        self.assertEqual(find_problems({}, [], live, 0, NOW, queued={"PLA-1249": 67 * MIN}),
                         ["PLA-5 builder running 61 min: may be hung"])

    def test_session_with_a_process_is_not_queued_only(self):
        """OpenCode logs no session_started, so a running OpenCode builder looks queued; its worktree has a
        process, and a hung one must still be reported."""
        self.assertEqual(queued_only([self.START], self.AT + 70 * MIN, {"PLA-1265"}), set())
        self.assertEqual(queued_only([self.START], self.AT + 70 * MIN, set()), {"PLA-1265"})


if __name__ == "__main__":
    unittest.main()



class RetroImportTests(unittest.TestCase):
    def test_ghstatus_imports_without_tomllib(self):
        """The Mac supervisor runs /usr/bin/python3 (3.9, no tomllib); the daily retro imports ghstatus there."""
        import importlib
        import sys
        from unittest import mock
        github = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "github")
        with mock.patch.dict(sys.modules, {"tomllib": None}), mock.patch.object(sys, "path", [github] + sys.path):
            sys.modules.pop("ghstatus", None)
            ghstatus = importlib.import_module("ghstatus")
            sys.modules.pop("ghstatus", None)
        self.assertTrue(callable(ghstatus.trend_line))


class SupervisorDirTests(unittest.TestCase):
    """Owner 2026-12-16: the supervisor works from the factory folder, not from the app repo."""

    def test_supervisor_dir_setting_picks_the_work_folder(self):
        import supervise
        self.assertEqual(supervise.workdir({"FACTORY_SUPERVISOR_DIR": "~/dev/Forgewright"}.get),
                         os.path.expanduser("~/dev/Forgewright"))

    def test_without_the_setting_it_is_the_app_repo(self):
        import supervise, localcfg
        self.assertEqual(supervise.workdir({}.get), os.path.expanduser(f"~/dev/{localcfg.APP.lower()}"))


class HeldBuildersTests(unittest.TestCase):
    """2026-12-24: an Antigravity fix round ended at 10:29:48; review.py pushed it at 10:31:24. A tick between
    saw no worktree process and woke a supervisor for a draft that review.py still held in state["agy"]."""

    def test_agy_record_counts_as_live(self):
        self.assertEqual(held_builders([{"agy": {"key": "PLA-7", "pid": 1}}, {}, {"agy": None}]), {"PLA-7": 0})

    def test_held_draft_is_silent(self):
        prs = [pr(7, 48, draft=True)]
        self.assertEqual(find_problems({}, prs, live=held_builders([{"agy": {"key": "PLA-7"}}]), log_age=0, now=NOW), [])
