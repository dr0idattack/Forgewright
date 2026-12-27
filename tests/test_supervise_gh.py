"""supervise_gh.py: find stuck cards and owner holdups on GitHub projects (owner 2026-12-06)."""
import os
import tempfile
import time
import unittest
from unittest import mock

import supervise_gh as s

NOW = time.time()


def iss(n, labels, mins_ago, body="", title="card"):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - mins_ago * 60))
    return {"number": n, "title": title, "labels": [{"name": x} for x in labels], "updatedAt": stamp, "body": body}


class FindProblems(unittest.TestCase):
    def test_paused_plan_is_not_abandoned(self):
        card = iss(7, ["fx:plan"], 240, title="Work (paused)")
        self.assertEqual(s.find_problems([card], {}, set(), 0, NOW)[0], [])

    def test_ready_card_with_idle_lane_is_stuck(self):
        p, o = s.find_problems([iss(211, ["fx:ready", "owner:claude"], 300)], {"cl": None}, set(), 0, NOW)
        self.assertTrue(any("#211" in x and "idle" in x for x in p))

    def test_ready_card_waits_while_lane_busy_or_blocked(self):
        p, _ = s.find_problems([iss(211, ["fx:ready", "owner:claude"], 300)], {"cl": {"pid": os.getpid()}}, set(), 0, NOW)
        self.assertEqual(p, [])
        cards = [iss(5, ["fx:ready", "owner:local"], 300, body="Depends on: #6"), iss(6, ["fx:building", "owner:local"], 1)]
        p, _ = s.find_problems(cards, {}, set(), 0, NOW)
        self.assertEqual(p, [])

    def test_ready_card_blocked_without_colon_matches_gh_issues(self):
        cards = [iss(5, ["fx:ready", "owner:claude"], 300, body="Depends on #6"), iss(6, ["fx:review", "owner:local"], 1)]
        self.assertEqual(s.find_problems(cards, {"cl": None}, set(), 0, NOW)[0], [])
        cards = [iss(5, ["fx:ready", "owner:claude"], 300, body="depends on #6"), iss(6, ["fx:review", "owner:local"], 1)]
        self.assertEqual(s.find_problems(cards, {"cl": None}, set(), 0, NOW)[0], [])
        cards = [iss(5, ["fx:ready", "owner:local"], 300, body="Depends on #4\nDepends on #6\n"), iss(6, ["fx:review", "owner:claude"], 1)]
        self.assertEqual(s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0], [])
        gate = iss(20, ["fx:backlog", "gate:owner", "owner:human"], 5, body="Depends on #6")
        self.assertEqual(s.find_problems([gate, iss(21, ["fx:ready"], 5, title="Carry over #6")], {}, set(), 0, NOW)[1], [])

    def test_ready_card_queued_behind_work_in_its_lane_is_not_stuck(self):
        # demogame #346/#347: st["oc"] is empty between jobs (planning, fix plan), but the lane was working on #344/#345
        cards = [iss(346, ["fx:ready", "owner:local"], 578), iss(344, ["fx:building", "owner:local"], 2)]
        self.assertEqual(s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0], [])
        cards = [iss(346, ["fx:ready", "owner:local"], 578), iss(345, ["fx:plan", "owner:local"], 3)]
        self.assertEqual(s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0], [])
        # another lane's work, or work that went quiet, does not excuse it
        cards = [iss(346, ["fx:ready", "owner:local"], 578), iss(336, ["fx:building", "owner:claude"], 2)]
        self.assertTrue(s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0])
        cards = [iss(346, ["fx:ready", "owner:local"], 578), iss(344, ["fx:building", "owner:local"], 60)]
        self.assertTrue(any("#346" in x for x in s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0]))

    def test_ready_card_counts_from_when_its_last_dependency_closed(self):
        # demogame Dec 8: #375/#380/#383 sat ready since 15:03, blocked by #371; #371 merged at 21:31 and the
        # check two minutes later called them untouched 390 min, though the lane started #375 on that very pass
        card = iss(380, ["fx:ready", "owner:claude"], 390, body="Depends on: #371")
        self.assertEqual(s.find_problems([card], {"cl": None}, set(), 0, NOW, closed={371: NOW - 120})[0], [])
        p = s.find_problems([card], {"cl": None}, set(), 0, NOW, closed={371: NOW - 3600})[0]
        self.assertTrue(any("#380" in x and "60 min" in x for x in p))
        self.assertTrue(s.find_problems([card], {"cl": None}, set(), 0, NOW)[0])  # no closed list: as before

    def test_ready_card_waits_for_a_long_pass(self):
        # A card queued while a long pass is holding the lock cannot be picked up until the next pass runs.
        card = iss(1015, ["fx:ready", "owner:local"], 24)
        st = {"oc": None, "pass_started": NOW - 28 * 60}
        self.assertEqual(s.find_problems([card], st, set(), 0, NOW, pass_running=True)[0], [])
        # Even if it became ready just before the long pass started, it has not waited READY_STUCK outside the pass.
        before = iss(1016, ["fx:ready", "owner:local"], 33)
        self.assertEqual(s.find_problems([before], st, set(), 0, NOW, pass_running=True)[0], [])
        # A card already stuck well before a brief pass started still alerts.
        old = iss(1017, ["fx:ready", "owner:local"], 60)
        self.assertTrue(any("#1017" in x for x in s.find_problems(
            [old], {"oc": None, "pass_started": NOW - 120}, set(), 0, NOW, pass_running=True)[0]))
        # Right after the long pass finishes, wait for the next pass to start it.
        st_ended = {"oc": None, "pass_started": NOW - 35 * 60, "now": {"at": NOW - 120}}
        self.assertEqual(s.find_problems([card], st_ended, set(), 0, NOW, pass_running=False)[0], [])
        # If no pass picks it up within READY_STUCK after the long pass ended, alert.
        st_ended["now"]["at"] = NOW - s.READY_STUCK - 60
        self.assertTrue(any("#1015" in x for x in s.find_problems([card], st_ended, set(), 0, NOW, pass_running=False)[0]))
        # If a newer pass started after the card became ready and still left it idle, alert at once.
        st_newer = {"oc": None, "pass_started": NOW - 5 * 60, "now": {"at": NOW - 60}}
        self.assertTrue(any("#1015" in x for x in s.find_problems([card], st_newer, set(), 0, NOW, pass_running=False)[0]))

    def test_stage_untouched_without_builder(self):
        p, _ = s.find_problems([iss(222, ["fx:plan-review", "owner:local"], 400)], {}, set(), 0, NOW)
        self.assertTrue(any("fx:plan-review" in x for x in p))
        p, _ = s.find_problems([iss(222, ["fx:plan", "owner:local"], 400)], {}, set(), 0, NOW)
        self.assertTrue(any("fx:plan" in x for x in p))
        p, _ = s.find_problems([iss(222, ["fx:plan", "owner:local"], 400)], {}, {"DR-222"}, 0, NOW)
        self.assertEqual(p, [])

    def test_review_card_waits_while_review_lane_is_busy(self):
        card = iss(505, ["fx:review", "owner:agy"], 240)
        # Active review job with a live PID: queued cards in fx:review are waiting their turn, not stuck.
        st_live = {"review_job": {"pr": 499, "pid": os.getpid()}}
        self.assertEqual(s.find_problems([card], st_live, set(), 0, NOW)[0], [])
        # Between jobs, a review completed within READY_STUCK still means the review queue is moving.
        st_recent = {"review_job": None, "reviews": [[NOW - 300, "DR-499", "pass"]]}
        self.assertEqual(s.find_problems([card], st_recent, set(), 0, NOW)[0], [])
        # A review job that just finished and wrote .done is waiting for the next pass to collect it.
        with tempfile.TemporaryDirectory() as home:
            job_file = os.path.join(home, "review-job-499.json")
            done_file = job_file + ".done"
            open(done_file, "w").close()
            os.utime(done_file, (NOW - 60, NOW - 60))
            st_done = {"review_job": {"pr": 499, "pid": 999999999, "file": job_file}}
            self.assertEqual(s.find_problems([card], st_done, set(), 0, NOW)[0], [])
            # Once the .done file is stale past DEAD_GRACE with no recent reviews, alert.
            os.utime(done_file, (NOW - s.DEAD_GRACE - 60, NOW - s.DEAD_GRACE - 60))
            self.assertTrue(any("#505" in x and "fx:review" in x for x in s.find_problems([card], st_done, set(), 0, NOW)[0]))
        # Idle review lane (no live job and last review older than READY_STUCK): alert.
        st_idle = {"review_job": None, "reviews": [[NOW - s.READY_STUCK - 60, "DR-499", "pass"]]}
        self.assertTrue(any("#505" in x and "fx:review" in x for x in s.find_problems([card], st_idle, set(), 0, NOW)[0]))
        # Dead review job PID with no .done file and no recent review: alert.
        st_dead = {"review_job": {"pr": 499, "pid": 999999999}}
        self.assertTrue(any("#505" in x and "fx:review" in x for x in s.find_problems([card], st_dead, set(), 0, NOW)[0]))

    def test_review_card_waits_while_owner_builder_lane_is_busy(self):
        card = iss(506, ["fx:review", "owner:claude"], 240)
        # Idle review lane, but the card's own builder lane is actively running a fix/build job: queued, not stuck.
        st_cl_live = {"review_job": None, "cl": {"pid": os.getpid(), "key": "DR-500"}}
        self.assertEqual(s.find_problems([card], st_cl_live, set(), 0, NOW)[0], [])
        # Between jobs in the card's own builder lane (another card of that lane moved within READY_STUCK): not stuck.
        sibling = iss(500, ["fx:building", "owner:claude"], 2)
        self.assertEqual(s.find_problems([card, sibling], {"review_job": None, "cl": None}, set(), 0, NOW)[0], [])
        # A different builder lane being busy does not excuse this card.
        st_other = {"review_job": None, "cl": None, "agy": {"pid": os.getpid(), "key": "DR-501"}}
        self.assertTrue(any("#506" in x and "fx:review" in x for x in s.find_problems([card], st_other, set(), 0, NOW)[0]))
        # A dead PID on the card's builder lane (outside a running pass) still alerts.
        st_cl_dead = {"review_job": None, "cl": {"pid": 999999999, "key": "DR-500"}}
        self.assertTrue(any("#506" in x and "fx:review" in x for x in s.find_problems([card], st_cl_dead, set(), 0, NOW)[0]))
        # While a pass is running, a just-ended builder lane job is being collected and does not alert.
        self.assertEqual(s.find_problems([card], st_cl_dead, set(), 0, NOW, pass_running=True)[0], [])

    def test_plan_card_waits_for_dependencies_and_counts_from_unblock(self):
        dep = iss(5, ["fx:building", "owner:agy"], 10)
        card = iss(6, ["fx:plan", "owner:local"], 400, body="Depends on: #5")
        self.assertEqual(s.find_problems([card, dep], {}, set(), 0, NOW)[0], [])
        self.assertEqual(s.find_problems([card], {}, set(), 0, NOW, closed={5: NOW - 120})[0], [])
        p = s.find_problems([card], {}, set(), 0, NOW, closed={5: NOW - s.STAGE_STUCK})[0]
        self.assertTrue(any("#6" in x and "fx:plan" in x for x in p))

    def test_needs_owner_goes_to_claude_first_then_the_owner(self):
        p, o = s.find_problems([iss(220, ["fx:needs-owner", "owner:local"], 10)], {}, set(), 0, NOW)
        self.assertTrue(p and not o)
        p, o = s.find_problems([iss(220, ["fx:needs-owner", "owner:local"], 120)], {}, set(), 0, NOW)
        self.assertTrue(o and not p)

    def test_ready_cards_wait_while_their_lane_just_finished_a_job_or_a_plan(self):
        # demogame Dec 8: the local lane pushed #398 to review and its plan check sent #399 to needs-owner minutes
        # before; ten ready cards woke Claude although the lane was only between jobs
        for stage in ("fx:review", "fx:needs-owner", "fx:backlog"):
            cards = [iss(372, ["fx:ready", "owner:local"], 207), iss(398, [stage, "owner:local"], 5)]
            self.assertFalse(any("#372" in x for x in s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0]), stage)
        cards = [iss(372, ["fx:ready", "owner:local"], 207), iss(398, ["fx:review", "owner:local"], 60)]
        self.assertTrue(any("#372" in x for x in s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0]))
        cards = [iss(372, ["fx:ready", "owner:local"], 207), iss(373, ["fx:ready", "owner:local"], 5)]
        self.assertTrue(any("#372" in x for x in s.find_problems(cards, {"oc": None}, set(), 0, NOW)[0]))

    def test_needs_owner_card_already_handed_to_the_owner_does_not_wake_claude_again(self):
        # the supervisor marks a card that is truly the owner's with owner:human (#254 woke Claude twice in 20 min)
        p, o = s.find_problems([iss(254, ["fx:needs-owner", "owner:human"], 10)], {}, set(), 0, NOW)
        self.assertEqual(p, [])
        self.assertTrue(any("#254" in x for x in o))
        self.assertIn("owner:human", s.PROMPT)

    def test_gate_is_the_owners_once_its_deps_close(self):
        gate = iss(209, ["fx:backlog", "gate:owner", "owner:human"], 5, body="Depends on: #207")
        _, o = s.find_problems([gate, iss(207, ["fx:review", "owner:local"], 1)], {}, set(), 0, NOW)
        self.assertEqual(o, [])
        _, o = s.find_problems([gate], {}, set(), 0, NOW)
        self.assertTrue(any("#209" in x for x in o))

    def test_gate_waits_for_work_carried_over_from_a_dependency(self):
        gate = iss(278, ["fx:backlog", "gate:owner", "owner:human"], 5, body="Depends on: #335")
        _, o = s.find_problems([gate, iss(360, ["fx:ready", "owner:claude"], 1, title="Rebuild, carried over from DR-335")],
                               {}, set(), 0, NOW)
        self.assertEqual(o, [])

    def test_paused_factory_hours_do_not_count_as_stuck(self):
        # the night stop pauses the factory and this check; on resume every card in a stage looked stuck for 15 h
        cards = [iss(477, ["fx:review", "owner:claude"], 900), iss(478, ["fx:ready", "owner:local"], 900)]
        p, _ = s.find_problems(cards, {}, set(), 15 * 3600, NOW, resumed=NOW - 60)
        self.assertEqual(p, [])
        p, _ = s.find_problems(cards, {}, set(), 15 * 3600, NOW, resumed=NOW - s.STAGE_STUCK)
        self.assertTrue(any("#477" in x for x in p) and any("#478" in x for x in p) and any("dead" in x for x in p))

    def test_resume_is_the_first_tick_after_a_gap(self):
        seen = {}
        self.assertEqual(s.resumed_at(seen, NOW), NOW)  # first run: no history, give the factory a grace
        self.assertEqual(s.resumed_at(seen, NOW + 900), NOW)  # regular 15 min ticks keep it
        self.assertEqual(s.resumed_at(seen, NOW + 900 + s.PAUSED), NOW + 900 + s.PAUSED)

    def test_dead_lane_process_and_dead_loop(self):
        p, _ = s.find_problems([], {"oc": {"pid": 999999999, "key": "DR-9"}}, set(), 3600, NOW)
        self.assertTrue(any("DR-9" in x for x in p))
        self.assertTrue(any("loop may be dead" in x for x in p))

    def test_dead_lane_process_waits_for_a_running_pass(self):
        # DR-272/DR-267, Dec 7: both builders ended while a review.py pass was reviewing; that pass collects them
        p, _ = s.find_problems([], {"oc": {"pid": 999999999, "key": "DR-9"}}, set(), 0, NOW, pass_running=True)
        self.assertEqual(p, [])
        p, _ = s.find_problems([], {"oc": {"pid": 999999999, "key": "DR-9"}}, set(), 3600, NOW, pass_running=True)
        self.assertEqual(len(p), 1)  # a pass that hangs is still caught: the loop is dead
        self.assertIn("loop may be dead", p[0])

    def test_running_pass_gets_longer_loop_dead_grace(self):
        # A live pass running a long acceptance check (e.g. timeout 1800) must not trigger a 30 min false alarm.
        p, _ = s.find_problems([], {}, set(), s.LOOP_DEAD + 60, NOW, pass_running=True)
        self.assertEqual(p, [])
        p, _ = s.find_problems([], {}, set(), s.LOOP_DEAD + 60, NOW, pass_running=False)
        self.assertTrue(any("loop may be dead" in x for x in p))
        p, _ = s.find_problems([], {}, set(), s.PASS_STUCK, NOW, pass_running=True)
        self.assertTrue(any("loop may be dead" in x for x in p))

    def test_dead_lane_process_waits_for_the_next_pass(self):
        # DR-296, Dec 7: the builder ended at 15:23 between two passes and the 15:25 check woke Claude for nothing
        with tempfile.TemporaryDirectory() as home:
            log = os.path.join(home, "DR-9-cl.log")
            open(log, "w").close()
            st = {"cl": {"pid": 999999999, "key": "DR-9", "log": log}}
            os.utime(log, (NOW - 120, NOW - 120))
            self.assertEqual(s.find_problems([], st, set(), 0, NOW)[0], [])
            os.utime(log, (NOW - s.DEAD_GRACE - 1, NOW - s.DEAD_GRACE - 1))
            self.assertTrue(any("DR-9" in x for x in s.find_problems([], st, set(), 0, NOW)[0]))

    def test_dead_lane_during_long_pass_waits_for_next_pass(self):
        # Builder finished 29 min ago during a 55 min pass that ended 2 min ago: the next pass has not run yet.
        with tempfile.TemporaryDirectory() as home:
            log = os.path.join(home, "DR-9-oc.log")
            open(log, "w").close()
            os.utime(log, (NOW - 29 * 60, NOW - 29 * 60))
            st = {
                "oc": {"pid": 999999999, "key": "DR-9", "log": log},
                "pass_started": NOW - 57 * 60,
                "now": {"text": "between passes", "at": NOW - 120},
            }
            self.assertEqual(s.find_problems([], st, set(), 0, NOW)[0], [])
            # If no next pass runs within DEAD_GRACE after the long pass ended, it alerts.
            st["now"]["at"] = NOW - s.DEAD_GRACE - 1
            self.assertTrue(any("DR-9" in x for x in s.find_problems([], st, set(), 0, NOW)[0]))
            # If a newer pass started AFTER the builder ended and still left it dead, it alerts at once.
            st["pass_started"] = NOW - 10 * 60
            st["now"]["at"] = NOW - 60
            self.assertTrue(any("DR-9" in x for x in s.find_problems([], st, set(), 0, NOW)[0]))

    def test_dead_claude_lane_uses_session_transcript_mtime(self):
        # claude -p buffers stdout until clean exit, so a killed or timed-out session leaves its log at startup;
        # its session transcript (.jsonl) records when it actually ended.
        import re
        from unittest import mock
        with tempfile.TemporaryDirectory() as home:
            log = os.path.join(home, "EX-9-cl.log")
            tree = os.path.join(home, "claude-worktrees", "EX-9")
            os.makedirs(tree)
            open(log, "w").close()
            os.utime(log, (NOW - 90 * 60, NOW - 90 * 60))
            sessions = os.path.join(home, ".claude", "projects", re.sub(r"[^A-Za-z0-9]", "-", tree))
            os.makedirs(sessions)
            jsonl = os.path.join(sessions, "session.jsonl")
            open(jsonl, "w").close()
            os.utime(jsonl, (NOW - 120, NOW - 120))
            st = {
                "cl": {"pid": 999999999, "key": "EX-9", "log": log, "tree": tree},
                "pass_started": NOW - 8 * 60,
                "now": {"text": "between passes", "at": NOW - 40},
            }
            with mock.patch.dict(os.environ, {"HOME": home}):
                self.assertEqual(s.find_problems([], st, set(), 0, NOW)[0], [])
                # Once the transcript is older than DEAD_GRACE (and before pass_started), it alerts.
                os.utime(jsonl, (NOW - s.DEAD_GRACE - 60, NOW - s.DEAD_GRACE - 60))
                self.assertTrue(any("EX-9" in x for x in s.find_problems([], st, set(), 0, NOW)[0]))

    def test_pass_running_reads_the_review_lock(self):
        import fcntl, subprocess, sys, tempfile
        with tempfile.TemporaryDirectory() as home:
            self.assertFalse(s.pass_running(home, "proj"))  # no lock file yet
            path = os.path.join(home, "review-proj.lock")
            open(path, "w").close()
            self.assertFalse(s.pass_running(home, "proj"))
            holder = subprocess.Popen([sys.executable, "-c",
                                       "import fcntl,sys;f=open(sys.argv[1],'w');fcntl.lockf(f,fcntl.LOCK_EX);print('ok',flush=True);sys.stdin.read()",
                                       path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                holder.stdout.readline()
                self.assertTrue(s.pass_running(home, "proj"))
            finally:
                holder.communicate("")
            self.assertFalse(s.pass_running(home, "proj"))


class OwnerPush(unittest.TestCase):
    def test_resolved_problem_wakes_again_when_it_recurs(self):
        seen = {"tick": NOW, "resumed": NOW, "retro": NOW}
        p = ["#877 Each story line is fx:needs-owner: decide it if it is not truly the owner's"]
        self.assertEqual(s.new_problems(p, seen, NOW), p)
        self.assertEqual(s.new_problems(p, seen, NOW + 900), [])  # still stuck: throttled
        self.assertEqual(s.new_problems([], seen, NOW + 1800), [])  # fixed and building again
        self.assertEqual(s.new_problems(p, seen, NOW + 2700), p)  # new incident on #877 wakes at once
        self.assertEqual(seen["tick"], NOW)

    def test_push_once_then_on_change(self):
        seen = {}
        with mock.patch.object(s.phone_push, "push", return_value=True) as push:
            self.assertTrue(s.owner_push(["#209 gate"], seen, NOW, "DR", "o/r"))
            self.assertFalse(s.owner_push(["#209 gate"], seen, NOW + 60, "DR", "o/r"))
            self.assertTrue(s.owner_push(["#209 gate", "#220 x"], seen, NOW + 120, "DR", "o/r"))
            self.assertTrue(s.owner_push(["#209 gate", "#220 x"], seen, NOW + 120 + s.OWNER_REPUSH, "DR", "o/r"))
        self.assertEqual(push.call_count, 3)
        self.assertIn("holdup (2)", push.call_args.args[0])


class Retro(unittest.TestCase):
    def test_retro_once_a_day(self):
        seen = {}
        self.assertTrue(s.retro_due(seen, NOW))
        self.assertFalse(s.retro_due(seen, NOW + 3600))
        self.assertTrue(s.retro_due(seen, NOW + s.RETRO_EVERY))


class Lessons(unittest.TestCase):
    def test_planner_and_checker_get_the_lessons(self):
        from test_lanes import load_review
        r = load_review("demogame")
        out = mock.Mock(returncode=0, stdout="- Do not shrink spec numbers; write BLOCKED.")
        with mock.patch.object(r, "LESSONS_FILE", "docs/lessons.md"), mock.patch.object(r, "sh", return_value=out):
            self.assertIn("Do not shrink spec numbers", r.lessons_text())
            self.assertIn("Do not shrink spec numbers", r.plan_review_prompt("t", "d", "1. step"))
        with mock.patch.object(r, "LESSONS_FILE", ""):
            self.assertEqual(r.lessons_text(), "")


class TokenLean(unittest.TestCase):
    def test_agents_md_stays_small(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(s.__file__)))
        self.assertLess(len(open(os.path.join(here, "AGENTS.md")).read()), 1500)

    def test_planner_gets_only_its_sections(self):
        from test_lanes import load_review
        r = load_review("demogame")
        text = "# L\n\n## For card writers (Claude)\n- a\n\n## For planners\n- b\n\n## For builders\n- c\n\n## For reviewers\n- d\n"
        got = r.planner_lessons(text)
        self.assertIn("- b", got)
        self.assertIn("- c", got)
        self.assertNotIn("- a", got)
        self.assertNotIn("- d", got)
        self.assertEqual(r.planner_lessons("- plain"), "- plain")


class ReadyAgain(unittest.TestCase):
    def test_ready_card_in_done_list_runs_again(self):
        from test_lanes import load_review
        r = load_review("demogame")
        st = {"cl_done": ["DR-211"], "cl": None}
        i = {"identifier": "DR-211", "id": "x", "title": "t", "description": "d", "labels": ["fx:ready", "owner:claude"]}
        with mock.patch.object(r, "github_work_text", return_value="d"), mock.patch.object(r, "set_state"), \
             mock.patch.object(r, "start_agy") as start, mock.patch.object(r, "comment"), mock.patch.object(r, "doing"), \
             mock.patch.object(r, "is_blocked", return_value=False):
            r.start_github_work("claude", [i], st)
        start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
