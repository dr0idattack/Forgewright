"""Review and merge for GitHub projects (docs/archive/backends-plan.md step 6)."""
import unittest
from unittest import mock

import review
from test_lanes import Done, load_review


class LinearReviewUnchanged(unittest.TestCase):
    def test_appone_prompt(self):
        p = review.prompt("PLA-1", "spec", 5, "body", "title")
        self.assertIn("for Linear issue PLA-1. Try to break it.", p)
        self.assertIn("Creatures (owner 2026-11-29)", p)

    def test_pr_body_has_no_closes_line(self):
        _, body = review.agy_pr_text("PLA-7", "Title", ["PLA-7: add thing here"], "summary", "m")
        self.assertTrue(body.startswith("Issue: PLA-7 Title"))


class GitHubReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def test_prompt_is_generic_with_project_notes(self):
        p = self.r.prompt("DR-14", "SPEC", 9, "BODY", "M0-05: input")
        self.assertIn("GitHub PR #9\nfor GitHub issue DR-14 (example-owner/demogame)", p)
        self.assertIn("PRD v2", p)
        for appone in ("iPhone", "ReactionTimingTests", "Linear"):  # "Appone" is in DR's own notes since PRD v2
            self.assertNotIn(appone, p)
        self.assertIn('"verdict": "pass" or "fail"', p)

    def test_pr_body_closes_the_issue(self):
        _, body = self.r.agy_pr_text("DR-14", "M0-05: input", ["DR-14: add actions"], "done", "m")
        self.assertTrue(body.startswith("Closes #14\n\n**In short:** M0-05: input"))
        self.assertIn("Issue: DR-14", body)

    def test_pr_lint_skips_appone_body_rules(self):
        r = self.r
        with mock.patch.object(r, "sh", lambda *a, **k: Done("")), \
             mock.patch.object(r.pr_lint, "lint", lambda body, *a, **k: [] if body is None else ["body rule"]):
            self.assertEqual(r.pre_check({"headRefOid": "abc"}, "/t", "TODO later"), [])

    def test_local_evidence_directory(self):
        r = self.r
        with mock.patch.object(r, "sh", lambda *a, **k: Done("")):
            def check(body):
                return r.pre_check({"headRefOid": "abc"}, "/t", body)
            self.assertEqual(check("/tmp/run.log:PASS"), [])
            self.assertEqual(check("Evidence directory: https://example.org/tmp/run"), [])
            self.assertEqual(check("Evidence directory: /tmp/run (published at https://example.org/run)"), [])
            self.assertTrue(check("**Evidence directory:** `/tmp/run/` with logs"))

    def test_commands_in_a_folder_get_its_pwd(self):
        r = self.r
        with mock.patch.object(r.subprocess, "run") as run:
            r.sh("agy", "-p", "x", cwd="/tmp")
        self.assertEqual(run.call_args.kwargs["env"]["PWD"], "/tmp")

    def test_antigravity_reviews_claude_builds(self):
        r = self.r
        self.assertIn("antigravity", r.REVIEWER_POOL)
        self.assertEqual(r.reviewer_for("claude", {"claude", "antigravity"}), "antigravity")
        self.assertEqual(r.reviewer_for("opencode", {"claude", "antigravity"}, {"antigravity": 3}), "claude")

    def test_merge_closes_the_issue(self):
        r = self.r
        tracker = mock.Mock()
        def sh(*a, **k):
            return Done("Closes #14\n\nIssue: DR-14") if a[:3] == ("gh", "pr", "view") else Done("[]")
        with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "sh", sh):
            self.assertTrue(r.merge(9, "DR-14", "merged it", branch="opencode/dr-14"))
        tracker.close_issue.assert_called_once_with("DR-14", "merged it")

    def merge_with_body(self, body):
        r = self.r
        tracker = mock.Mock()
        def sh(*a, **k):
            return Done(body) if a[:3] == ("gh", "pr", "view") else Done("[]")
        with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "sh", sh):
            self.assertTrue(r.merge(9, "DR-14", "merged it"))
        return tracker

    def test_merge_of_a_refs_pr_keeps_the_issue_open(self):
        t = self.merge_with_body("Refs #14\n\nIssue: DR-14")
        t.close_issue.assert_not_called()
        t.set_state.assert_called_once_with("DR-14", "fx:needs-owner")
        t.comment.assert_called_once_with("DR-14", "merged it")

    def test_merge_of_a_blocked_pr_keeps_the_issue_open(self):
        t = self.merge_with_body("BLOCKED: no key\n\nIssue: DR-14")
        t.close_issue.assert_not_called()
        t.set_state.assert_called_once_with("DR-14", "fx:needs-owner")

    def test_merge_of_a_fixes_pr_closes_the_issue(self):
        self.merge_with_body("Fixes #14").close_issue.assert_called_once_with("DR-14", "merged it")

    def test_failed_merge_only_comments(self):
        r = self.r
        tracker = mock.Mock()
        def sh(*a, **k):
            return Done(returncode=1, stderr="not mergeable") if a[:3] == ("gh", "pr", "merge") else Done("[]")
        with mock.patch.object(r, "TRACKER", tracker), mock.patch.object(r, "sh", sh):
            self.assertFalse(r.merge(9, "DR-14", "merged it"))
        tracker.close_issue.assert_not_called()
        tracker.set_state.assert_not_called()
        self.assertIn("Merge of PR #9 failed", tracker.comment.call_args.args[1])

    def test_passing_risky_pr_moves_issue_to_needs_owner(self):
        import contextlib
        r = self.r
        tracker = mock.Mock()
        pr = {"number": 42, "headRefName": "opencode/dr-14", "headRefOid": "abc1234", "title": "DR-14: add sound", "labels": []}
        iss = {"id": "DR-14", "title": "DR-14: add sound", "description": "Spec"}
        verdict = {"verdict": "pass", "criteria": [], "findings": []}
        tree_ctx = mock.MagicMock()
        tree_ctx.__enter__.return_value = "/tmp"
        with contextlib.ExitStack() as stack:
            for attr, kw in (
                ("TRACKER", {"new": tracker}),
                ("issue", {"return_value": iss}),
                ("fast_track_issue", {"return_value": False}),
                ("set_status", {}),
                ("doing", {}),
                ("pr_tree", {"return_value": tree_ctx}),
                ("sh", {"side_effect": lambda *a, **k: Done("")}),
                ("scan_pr", {"return_value": {"block": [], "warn": [], "missing": ()}}),
                ("self_check", {"return_value": ([], "body")}),
                ("acceptance_gate", {"return_value": []}),
                ("make_previews", {"return_value": ""}),
                ("screenshot_previews", {"return_value": ""}),
                ("run_reviewer", {"return_value": "ok"}),
                ("fallback_reviewer", {"return_value": None}),
                ("parse_verdict", {"return_value": verdict}),
                ("ui_guard", {"side_effect": lambda names, shots, v, diff_text: v}),
                ("sound_guard", {"side_effect": lambda iss, names, v: v}),
                ("motion_guard", {"side_effect": lambda diff_text, shots, v: v}),
                ("pr_open", {"return_value": True}),
                ("pr_fail_rounds", {"return_value": 0}),
                ("pr_files", {"return_value": [{"path": "assets/audio/hit.wav", "changeType": "ADDED"}]}),
                ("auto_merge_ok", {"return_value": False}),
                ("comment", {}),
            ):
                stack.enter_context(mock.patch.object(r, attr, **kw))
            asked = stack.enter_context(mock.patch.object(r, "ask_owner"))
            r.review(pr)
        asked.assert_called_once()
        tracker.set_state.assert_called_once_with("DR-14", "fx:needs-owner")


if __name__ == "__main__":
    unittest.main()


class FollowupDedupe(unittest.TestCase):
    def test_same_failure_is_not_filed_twice(self):
        from test_lanes import load_review
        r = load_review("demogame")
        made = []
        open_titles = ["view3dtest 'sparks idle before hit' fails after merging main"]
        with mock.patch.object(r, "open_issue_titles", return_value=open_titles), \
             mock.patch.object(r, "create_issue", lambda t, d, priority=None: made.append(t)):
            r.file_followups([{"title": "`--view3dtest` fails with 'sparks idle before hit'", "text": "x"},
                              {"title": "Finish the arbiter's fix", "text": "y"},
                              {"title": "Finish the arbiter's fix", "text": "y"},
                              {"title": "Ravager model: clean up back texture", "text": "z"}], 286)
        self.assertEqual(made, ["Finish the arbiter's fix for PR #286", "Ravager model: clean up back texture"])

    def test_arbiter_fix_for_another_pr_is_not_a_duplicate(self):
        from test_lanes import load_review
        r = load_review("demogame")
        made = []
        with mock.patch.object(r, "open_issue_titles", return_value=["Finish the arbiter's fix for PR #638"]), \
             mock.patch.object(r, "create_issue", lambda t, d, priority=None: made.append(t)):
            r.file_followups([{"title": "Finish the arbiter's fix", "text": "y"}], 700)
            r.file_followups([{"title": "Finish the arbiter's fix", "text": "y"}], 638)
        self.assertEqual(made, ["Finish the arbiter's fix for PR #700"], "PR #700's fix was lost to PR #638's issue")


class FollowupWaitsForTheMerge(unittest.TestCase):
    def setUp(self):
        from test_lanes import load_review
        self.r = load_review("demogame")

    def escalate(self, st):
        r, out = self.r, mock.Mock(stdout='{"files": [], "state": "OPEN"}')
        verdict = {"decision": "merge", "reason": "ok", "fix": "", "followups": [{"title": "Guard x", "text": "y"}]}
        pr = {"number": 26, "headRefOid": "abc", "headRefName": "examplefactory/pla-5-x", "mergeable": "MERGEABLE"}
        with mock.patch.object(r, "sh", return_value=out), mock.patch.object(r, "arbiter_due", return_value=True), \
             mock.patch.object(r, "pr_tree", mock.MagicMock()), mock.patch.object(r, "run_arbiter", return_value=""), \
             mock.patch.object(r, "arbiter_prompt", return_value=""), mock.patch.object(r, "parse_arbiter", return_value=verdict), \
             mock.patch.object(r, "final_decision", return_value=verdict), mock.patch.object(r, "auto_merge_ok", return_value=True), \
             mock.patch.object(r, "set_status"), mock.patch.object(r, "comment"), mock.patch.object(r, "merge", return_value=True), \
             mock.patch.object(r, "file_followups") as filed:
            r.escalate(pr, {"id": "i", "description": ""}, st, "body", 3)
        return filed

    def test_a_merge_that_waits_for_green_main_holds_its_followups(self):
        # PR #26 was approved while main was red. Its follow-ups said "PR #26 is merged" and three builders found nothing.
        st = {"main_red": {"issue": "PLA-9"}}
        self.escalate(st).assert_not_called()
        self.assertEqual(st["held_followups"], {"26": [{"title": "Guard x", "text": "y"}]})

    def test_a_real_merge_files_them_at_once(self):
        st = {}
        self.escalate(st).assert_called_once()
        self.assertFalse(st.get("held_followups"))

    def test_followups_are_held_before_an_arbiter_merge_that_fails(self):
        st = {}
        r = self.r
        out = mock.Mock(stdout='{"files": [], "state": "OPEN"}')
        verdict = {"decision": "merge", "reason": "ok", "fix": "", "followups": [{"title": "Guard x", "text": "y"}]}
        pr = {"number": 26, "headRefOid": "abc", "headRefName": "examplefactory/pla-5-x", "mergeable": "MERGEABLE"}
        with mock.patch.object(r, "sh", return_value=out), mock.patch.object(r, "arbiter_due", return_value=True), \
             mock.patch.object(r, "pr_tree", mock.MagicMock()), mock.patch.object(r, "run_arbiter", return_value=""), \
             mock.patch.object(r, "arbiter_prompt", return_value=""), mock.patch.object(r, "parse_arbiter", return_value=verdict), \
             mock.patch.object(r, "final_decision", return_value=verdict), mock.patch.object(r, "auto_merge_ok", return_value=True), \
             mock.patch.object(r, "set_status"), mock.patch.object(r, "comment"), mock.patch.object(r, "to_owner"), \
             mock.patch.object(r, "merge", return_value=False), mock.patch.object(r, "file_followups") as filed:
            r.escalate(pr, {"id": "i", "description": ""}, st, "body", 3)
        filed.assert_not_called()
        self.assertEqual(st["held_followups"], {"26": [{"title": "Guard x", "text": "y"}]})

    def test_held_followups_are_filed_after_the_merge_and_dropped_after_a_close(self):
        st = {"held_followups": {"26": ["a"], "27": ["b"], "28": ["c"], "29": ["d"]}}
        states = {"27": "MERGED", "28": "CLOSED", "29": ""}  # 29: GitHub gave no answer
        with mock.patch.object(self.r, "sh", lambda *a, **k: mock.Mock(stdout=states[a[3]])), \
             mock.patch.object(self.r, "file_followups") as filed:
            self.r.file_held_followups(st, open_numbers={26})
        filed.assert_called_once_with(["b"], 27)
        self.assertEqual(st["held_followups"], {"26": ["a"], "29": ["d"]})


class FactoryFollowupStaysOut(unittest.TestCase):
    def test_a_followup_about_the_factory_is_not_a_product_card(self):
        # Two arbiter follow-ups about the pre-check became product cards; builders there cannot reach the factory
        # code and ended with no PR (permission denied).
        from test_lanes import load_review
        r = load_review("demogame")
        made = []
        with mock.patch.object(r, "open_issue_titles", return_value=[]), \
             mock.patch.object(r, "create_issue", lambda t, d, priority=None: made.append(t)):
            r.file_followups([{"title": "Factory pre-check: accept an unchecked item with a reason", "text": "x"},
                              {"title": "Loosen the check", "text": "Change the adversarial pre-check to allow it."},
                              {"title": "Change pr_lint.py to allow the phrase", "text": "y"},
                              {"title": "Ravager model: clean up back texture", "text": "z"}], 7)
        self.assertEqual(made, ["Ravager model: clean up back texture"])

    def test_a_followup_that_only_merges_or_runs_the_gate_is_not_filed(self):
        # Seven such cards each became a docs-only PR that failed review: the factory merges and gates main itself.
        from test_lanes import load_review
        r = load_review("demogame")
        made = []
        with mock.patch.object(r, "open_issue_titles", return_value=[]), \
             mock.patch.object(r, "create_issue", lambda t, d, priority=None: made.append(t)):
            r.file_followups([{"title": "Merge PR #15 and verify the main diff of the icon work", "text": "x"},
                              {"title": "Run scripts/gate.sh (full) on main for the app icon work", "text": "x"},
                              {"title": "Run and report scripts/gate.sh --fast for the bench fix", "text": "x"},
                              {"title": "Record that PR #15 was closed and its work reached main", "text": "x"},
                              {"title": "Fix PR #4 body: replace 'pending'", "text": "x"},
                              {"title": "Run full gate with GUI session to confirm main is green after PR #16", "text": "x"},
                              {"title": "Run full scripts/gate.sh on main after the merge", "text": "x"},
                              {"title": "Run fast gate app smoke with unlocked screen after PLA-15", "text": "x"},
                              {"title": "PLA-15: run the full gate on main with the screen unlocked", "text": "x"},
                              {"title": "Run packaged smoke for PLA-15 checks when GUI session is unlocked", "text": "x"},
                              {"title": "Run the PLA-15 packaged smoke checks in a GUI session", "text": "x"},
                              {"title": "Confirm the gate ran for the PR #15 icon change", "text": "x"},
                              {"title": "Close PR #15 if it is still open", "text": "x"},
                              {"title": "Extend the gate's winner check beyond seed 1", "text": "z"},
                              {"title": "Verify the forecast HUD in packaged smoke", "text": "z"},
                              {"title": "Run the bench on a quiet machine", "text": "z"}], 19)
        self.assertEqual(made, ["Extend the gate's winner check beyond seed 1", "Verify the forecast HUD in packaged smoke",
                                "Run the bench on a quiet machine"])

    def test_an_owner_check_followup_pushes_the_owner_and_is_not_a_builder_card(self):
        # "Owner: check bar-toy feel in play" went to a builder: no builder can play on a device, so it took
        # 4 failed reviews and a hand merge. The owner's phone gets it instead.
        from test_lanes import load_review
        r = load_review("demogame")
        made, pushed = [], []
        with mock.patch.object(r, "open_issue_titles", return_value=[]), \
             mock.patch.object(r, "create_issue", lambda t, d, priority=None: made.append(t)), \
             mock.patch.object(r.phone_push, "push", lambda s, t, u="": pushed.append(s)):
            r.file_followups([{"title": "Owner: check bar-toy feel in play", "text": "Play a few boards on a device."},
                              {"title": "Check the kick feel", "text": "Play a few boards on a device and confirm."},
                              {"title": "Ravager model: clean up back texture", "text": "z"}], 926)
        self.assertEqual(made, ["Ravager model: clean up back texture"])
        self.assertEqual(len(pushed), 2)
