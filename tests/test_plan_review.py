"""Plan stage and Claude plan review for GitHub projects (docs/archive/backends-plan.md step 5)."""
import unittest
from unittest import mock

import review
from test_lanes import gh_issue, load_review

PLAN = "1. Edit `project.godot` lines 10-20: add actions. Check: `~/tools/godot --headless --path . --quit` exits 0."


class ParsePlanReview(unittest.TestCase):
    p = staticmethod(review.parse_plan_review)

    def test_verdicts(self):
        self.assertEqual(self.p('noise {"verdict": "approve", "reason": "fine"}')["verdict"], "approve")
        v = self.p('{"verdict": "revise", "reason": "step 2 names a missing file", "plan": "1. new"}')
        self.assertEqual((v["verdict"], v["plan"]), ("revise", "1. new"))
        v = self.p('{"verdict": "owner", "reason": "r", "question": "Which scene?"}')
        self.assertEqual((v["verdict"], v["question"]), ("owner", "Which scene?"))

    def test_last_valid_object_wins(self):
        self.assertEqual(self.p('{"verdict": "approve"} then {"verdict": "owner", "question": "q"}')["verdict"], "owner")

    def test_unreadable_or_empty_revision_builds_nothing(self):
        self.assertIsNone(self.p("I think it is fine."))
        self.assertIsNone(self.p('{"verdict": "maybe"}'))
        self.assertIsNone(self.p('{"verdict": "revise", "plan": "  "}'))

    def test_prompt_names_the_checks(self):
        t = review.plan_review_prompt("T", "ISSUE BODY", PLAN)
        for part in ("assume it is wrong", "Acceptance commands", "AGENTS.md", "ISSUE BODY", PLAN, '"verdict"'):
            self.assertIn(part, t)

    def test_strip_plan_tree_removes_temp_worktree_prefixes(self):
        raw = (
            "1. Edit `/tmp/work/plan-ti70mr12/src/app.py` lines 10-20.\n"
            "2. See [util.py](file:///tmp/work/plan-9nca2are/src/util.py#L4) and "
            "`/tmp/work/planreview-abc123/tests/test_app.py`.\n"
            "3. Keep `/usr/bin/python3` intact."
        )
        got = review.strip_plan_tree(raw)
        self.assertEqual(
            got,
            "1. Edit `src/app.py` lines 10-20.\n"
            "2. See [util.py](src/util.py#L4) and `tests/test_app.py`.\n"
            "3. Keep `/usr/bin/python3` intact.",
        )


class PlanStage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def run_stage(self, issues, verdict, plan=PLAN):
        r, tracker = self.r, mock.Mock()
        with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "local_plan", lambda t, d, key="": plan), \
             mock.patch.object(r, "review_plan", lambda t, d, p, key="": verdict):
            r.plan_github(issues, {})
        return tracker

    def states(self, tracker):
        return [c.args for c in tracker.set_state.call_args_list]

    def test_approved_plan_goes_to_ready(self):
        t = self.run_stage([gh_issue(5, ["fx:plan", "owner:local"])],
                           {"verdict": "approve", "reason": "Matches the card.", "plan": "", "question": ""})
        self.assertEqual(self.states(t), [("DR-5", "fx:plan-review"), ("DR-5", "fx:ready")])
        desc = t.set_description.call_args.args[1]
        self.assertTrue(desc.startswith("[agent=opencode]"))
        self.assertIn(self.r.PLAN_MARK, desc)
        self.assertIn(PLAN, desc)
        self.assertIn("Plan review: approved. Matches the card.", t.comment.call_args.args[1])

    def test_a_planner_crash_restores_fx_plan(self):
        r, tracker = self.r, mock.Mock()
        def boom(t, d, key=""):
            raise TimeoutError("planner timed out")
        with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "local_plan", boom):
            r.plan_github([gh_issue(5, ["fx:plan", "owner:local"])], {})
        self.assertEqual(self.states(tracker), [("DR-5", "fx:plan-review"), ("DR-5", "fx:plan")])

    def test_revised_plan_replaces_the_draft(self):
        t = self.run_stage([gh_issue(5, ["fx:plan", "owner:local"])],
                           {"verdict": "revise", "reason": "Step 1 names the wrong file.", "plan": "1. FIXED PLAN", "question": ""})
        desc = t.set_description.call_args.args[1]
        self.assertIn("1. FIXED PLAN", desc)
        self.assertNotIn(PLAN, desc)
        self.assertEqual(self.states(t)[-1], ("DR-5", "fx:ready"))

    def test_owner_question_parks_the_issue(self):
        t = self.run_stage([gh_issue(5, ["fx:plan", "owner:local"])],
                           {"verdict": "owner", "reason": "Open design choice.", "plan": "", "question": "Which input layout?"})
        self.assertEqual(self.states(t)[-1], ("DR-5", "fx:needs-owner"))
        self.assertIn("**Question:** Which input layout?", t.comment.call_args.args[1])
        self.assertNotIn(self.r.PLAN_MARK, t.set_description.call_args.args[1])

    def test_claude_unavailable_leaves_it_in_plan(self):
        t = self.run_stage([gh_issue(5, ["fx:plan", "owner:local"])], None)
        self.assertEqual(self.states(t), [("DR-5", "fx:plan-review"), ("DR-5", "fx:plan")])
        t.set_description.assert_not_called()

    def test_claude_lane_needs_no_step_plan(self):
        r = self.r
        tracker = mock.Mock()
        with mock.patch.object(r, "TRACKER", tracker), \
             mock.patch.object(r, "local_plan", side_effect=AssertionError("Claude builds without a step plan")):
            r.plan_github([gh_issue(6, ["fx:plan", "owner:claude"])], {})
        self.assertEqual(self.states(tracker), [("DR-6", "fx:ready")])
        self.assertTrue(tracker.set_description.call_args.args[1].startswith("[agent=claude]"))

    def test_one_issue_per_pass_and_human_tasks_skipped(self):
        t = self.run_stage([gh_issue(4, ["fx:plan", "owner:human"]), gh_issue(5, ["fx:plan", "owner:local"]),
                            gh_issue(7, ["fx:plan", "owner:local"])],
                           {"verdict": "approve", "reason": "", "plan": "", "question": ""})
        self.assertEqual({a[0] for a in self.states(t)}, {"DR-5"})

    def test_ready_issue_without_plan_is_planned_before_the_build(self):
        r = self.r
        tracker = mock.Mock()
        with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "local_plan", lambda t, d, key="": PLAN), \
             mock.patch.object(r, "review_plan", lambda t, d, p, key="": {"verdict": "owner", "reason": "", "plan": "", "question": "q"}), \
             mock.patch.object(r, "start_agy", side_effect=AssertionError("no build without a reviewed plan")):
            r.start_github_work("opencode", [gh_issue(8, ["fx:ready", "owner:local"])], {})
        self.assertIn(mock.call("DR-8", "fx:needs-owner"), tracker.set_state.call_args_list)


if __name__ == "__main__":
    unittest.main()
