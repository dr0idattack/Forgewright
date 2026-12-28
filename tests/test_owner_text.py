"""Short GitHub text and owner requests that say how to review (owner 2026-12-28: "clearer about HOW I review it",
"PRs and tickets are getting too wordy")."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owner_text
from test_lanes import load_review

REVIEW = ("**Adversarial review (codex): FAIL**\n\n- [x] Range is 52: yes\n- [ ] Strikes alternate: they reset\n\nFindings:\n"
          "- **major** `scripts/a.gd:272` A ranged attack resets the order. For example, one, two, three.")


class FoldTest(unittest.TestCase):
    def test_short_text_stays_as_it_is(self):
        self.assertEqual(owner_text.fold("Claude is fixing PR #5."), "Claude is fixing PR #5.")

    def test_long_text_shows_the_first_and_last_words_and_loses_nothing(self):
        body = REVIEW + "\n" + "x" * 600 + "\n\nReview passed, so the factory merged PR #5."
        out = owner_text.fold(body)
        visible = out.split("<details>")[0]
        self.assertTrue(out.startswith("**Adversarial review (codex): FAIL**"))
        self.assertIn("merged PR #5", visible)
        self.assertLess(len(visible), 300)
        self.assertIn("x" * 600, out)
        self.assertIn("\n- [ ] Strikes alternate", out)  # fix rounds still find each open point

    def test_a_log_block_is_folded_whole(self):
        out = owner_text.fold("Claude pushed fixes.\n\n```\n" + "log\n\n" * 200 + "```")
        self.assertEqual(out.split("<details>")[0].strip(), "Claude pushed fixes.")
        self.assertEqual(out.count("```"), 2)

    def test_a_long_first_paragraph_is_cut_but_kept_in_the_details(self):
        body = "Fix this. " + "word " * 300
        out = owner_text.fold(body)
        self.assertLess(len(out.split("<details>")[0]), 330)
        self.assertIn(body.strip(), out)

    def test_folded_text_is_not_folded_again(self):
        once = owner_text.fold(REVIEW + "y" * 900)
        self.assertEqual(owner_text.fold(once), once)


class AskTest(unittest.TestCase):
    def ask(self, **k):
        args = dict(repo="o/r", sha="abc123", reason="The review failed 4 times.", review=REVIEW,
                    files=["docs/screenshots/a.png", "assets/audio/hit.ogg", "scripts/a.gd"], body="[Watch](https://x/y.gif)")
        return owner_text.ask(**{**args, **k})

    def test_it_shows_what_to_look_at_and_how_to_answer(self):
        out = self.ask()
        self.assertIn("The review failed 4 times.", out)
        self.assertIn("![a.png](https://github.com/o/r/raw/abc123/docs/screenshots/a.png)", out)
        self.assertIn("[hit.ogg](https://github.com/o/r/raw/abc123/assets/audio/hit.ogg)", out)
        self.assertIn("https://x/y.gif", out)
        self.assertIn("A ranged attack resets the order.", out)
        self.assertNotIn("For example", out)
        self.assertIn("`merge`", out)
        self.assertIn("what to change", out)
        self.assertIn(owner_text.ASK_MARK, out)
        self.assertLess(len(out), 1600)

    def test_it_says_when_there_is_nothing_to_see(self):
        self.assertIn("no picture, sound or video", self.ask(files=["a.py"], body=""))

    def test_risky_files_are_linked(self):
        self.assertIn("https://github.com/o/r/blob/abc123/AGENTS.md", self.ask(risky=["AGENTS.md"]))

    def test_the_old_review_text_in_a_reason_is_dropped(self):
        self.assertNotIn("Strikes alternate: they reset", self.ask(reason="It failed.\n\n" + REVIEW).split("Reviewer")[0])


class PrBodyTest(unittest.TestCase):
    def setUp(self):
        self.r = load_review("demogame")

    def test_the_body_starts_short_and_folds_the_rest(self):
        checks = ("## Acceptance (run by the factory at abc1234)\n\n**PASS** `a` (exit 0)\n\n**FAIL** `b` (exit 1)\n\n"
                  "## Images in this PR\n\n![x](https://x/y.png)\n\n## Playtest video\n\n[Watch](https://x/y.gif)")
        log = "BEGIN PR REPORT\nIn short: The staff now swings in three ways.\n\nLong technical text.\nEND PR REPORT"
        _, body = self.r.agy_pr_text("DR-5", "Staff", ["DR-5: swing the staff now"], log, "m", checks=checks)
        visible, details = body.split("<details>")
        self.assertIn("Closes #5", visible)
        self.assertIn("The staff now swings in three ways.", visible)
        self.assertIn("1 passed, 1 failed", visible)
        self.assertIn("https://x/y.png", visible)
        self.assertIn("https://x/y.gif", visible)
        self.assertNotIn("Long technical", visible)
        self.assertIn("Long technical", details)
        self.assertEqual(self.r.ACCEPTANCE_HEAD.search(body).group(1), "abc1234")

    def test_no_report_line_uses_the_card_title(self):
        _, body = self.r.agy_pr_text("DR-5", "Staff swings", ["DR-5: x y z"], "done", "m")
        self.assertIn("**In short:** Staff swings", body.split("<details>")[0])

    def test_the_builder_is_asked_for_the_short_line(self):
        import prompts
        self.assertIn("In short:", prompts.builder_prompt("github", "DR-5", "x", "o/r", "m", "", "", ""))
        self.assertNotIn("In short:", prompts.builder_prompt("linear", "PLA-5", "x", "o/r", "m", "", "", ""))

    def test_the_step_plan_is_folded_under_its_heading(self):
        d = self.r.with_local_plan("Do it.", "x/y-30b", "1. step")
        self.assertIn("## Local model plan\n\n<details>", d)
        self.assertTrue(d.rstrip().endswith("</details>"))


class OwnerAnswerTest(unittest.TestCase):
    def setUp(self):
        self.r = load_review("demogame")

    def answer(self, rows, issue_comments=(), merged=True, labels=("needs-owner",), mergeable="MERGEABLE", st=None):
        r, st = self.r, {} if st is None else st
        pr = {"number": 9, "headRefOid": "abc", "headRefName": "opencode/dr-5", "isDraft": False, "mergeable": mergeable,
              "labels": [{"name": x} for x in labels]}
        i = {"id": "DR-5", "identifier": "DR-5", "description": "[agent=opencode]\n\nx", "labels": ["fx:needs-owner"],
             "comments": {"nodes": list(issue_comments)}}
        ask = {"id": "0", "author": r.OWNER_LOGIN, "body": r.FACTORY_MARK + owner_text.ASK_MARK, "createdAt": "2026-12-28T10:00:00Z"}
        out = mock.Mock(returncode=0, stdout=json.dumps([ask, *rows]), stderr="")
        with mock.patch.object(r, "sh", return_value=out) as sh, mock.patch.object(r, "merge", return_value=merged) as merge, \
             mock.patch.object(r, "set_status") as status, mock.patch.object(r, "set_state") as state, \
             mock.patch.object(r, "set_description"), mock.patch.object(r, "swap_owner"), \
             mock.patch.object(r, "fresh_mergeable", return_value=mergeable):
            r.github_owner_answers([pr], [i], st)
        self.calls = [c.args for c in sh.call_args_list]
        return st, merge, status, state, pr

    def row(self, body, at="2026-12-28T11:00:00Z", who=None):
        return {"id": "1", "author": who or self.r.OWNER_LOGIN, "body": body, "createdAt": at}

    def test_merge_on_the_pr_page_merges(self):
        _, merge, *_ = self.answer([self.row("merge")])
        merge.assert_called_once()

    def test_a_failed_merge_is_not_repeated_each_pass(self):
        st, *_ = self.answer([self.row("merge")], merged=False)
        _, merge, *_ = self.answer([self.row("merge")], merged=False, st=st)
        merge.assert_not_called()

    def test_other_words_go_to_claude_as_a_fix_round(self):
        st, merge, status, state, pr = self.answer([self.row("Make the swing slower")], st={"cl_fixed": ["abc"]})
        merge.assert_not_called()
        self.assertIn("Make the swing slower", self.r.arbiter_fix_text(st, "abc"))
        self.assertNotIn("abc", st["cl_fixed"])
        self.assertEqual(status.call_args.args[:2], ("abc", "failure"))
        self.assertFalse(self.r.owner_labeled(pr))
        self.assertTrue(pr["isDraft"])
        self.assertTrue(self.r.agy_round_due(pr, "failure", "claude", st["cl_fixed"], 9, "claude", arbiter=True))

    def test_words_on_the_card_count_too(self):
        c = {"id": "7", "body": "Too fast", "createdAt": "2026-12-28T12:00:00Z", "user": {"id": self.r.OWNER_ID}}
        st, *_ = self.answer([], [c])
        self.assertIn("Too fast", self.r.arbiter_fix_text(st, "abc"))

    def test_old_words_other_people_and_factory_comments_are_no_answer(self):
        for row in (self.row("merge", at="2026-12-28T09:00:00Z"), self.row("merge", who="stranger"),
                    self.row("<!-- factory -->\nmerge")):
            st, merge, *_ = self.answer([row])
            merge.assert_not_called()
            self.assertFalse(st.get("arbiter_fix_text"))

    def test_a_pr_that_does_not_wait_is_left_alone(self):
        _, merge, *_ = self.answer([self.row("merge")], labels=())
        merge.assert_not_called()

    def test_approval_with_a_conflict_becomes_a_conflict_round(self):
        st, merge, *_ = self.answer([self.row("merge")], mergeable="CONFLICTING")
        merge.assert_not_called()
        self.assertIn("conflict", self.r.arbiter_fix_text(st, "abc"))
        self.assertEqual(st["approved"], ["DR-5"])


class ConflictIsNotForTheOwner(unittest.TestCase):
    def setUp(self):
        self.r = load_review("demogame")

    def test_an_arbiter_merge_reads_the_conflict_now(self):
        """The pass read "UNKNOWN" minutes earlier, the merge failed and the owner got a request about a conflict."""
        r, st = self.r, {}
        verdict = {"decision": "merge", "reason": "ok", "fix": "", "followups": []}
        pr = {"number": 26, "headRefOid": "abc", "headRefName": "claude/dr-5", "mergeable": "UNKNOWN"}
        out = mock.Mock(returncode=0, stdout='{"files": [], "state": "OPEN", "mergeable": "CONFLICTING"}')
        with mock.patch.object(r, "sh", return_value=out), mock.patch.object(r, "arbiter_due", return_value=True), \
             mock.patch.object(r, "pr_tree", mock.MagicMock()), mock.patch.object(r, "run_arbiter", return_value=""), \
             mock.patch.object(r, "arbiter_prompt", return_value=""), mock.patch.object(r, "parse_arbiter", return_value=verdict), \
             mock.patch.object(r, "comment"), mock.patch.object(r, "merge") as merge, mock.patch.object(r, "to_owner") as owner, \
             mock.patch.object(r, "set_description"), mock.patch.object(r, "swap_owner"):
            r.escalate(pr, {"id": "DR-5", "description": ""}, st, "body", 4)
        merge.assert_not_called()
        owner.assert_not_called()
        self.assertIn("conflicts with main", r.arbiter_fix_text(st, "abc"))

    def test_an_unknown_state_is_read_again(self):
        r = self.r
        outs = [mock.Mock(stdout='{"mergeable": "UNKNOWN"}'), mock.Mock(stdout='{"mergeable": "CONFLICTING"}')]
        with mock.patch.object(r, "sh", side_effect=outs), mock.patch.object(r.time, "sleep"):
            self.assertEqual(r.fresh_mergeable({"number": 1, "mergeable": "UNKNOWN"}), "CONFLICTING")

    def test_asking_posts_one_request_on_the_pr(self):
        r = self.r
        pr = {"number": 9, "headRefOid": "abc", "headRefName": "claude/dr-5", "title": "t", "labels": []}
        out = mock.Mock(returncode=0, stdout="docs/review/a.png\n", stderr="")
        with mock.patch.object(r, "sh", return_value=out) as sh, mock.patch.object(r, "desktop_notify"):
            r.ask_owner(pr, "Look at it.")
            r.ask_owner(pr, "Look at it.")
        posts = [c.args[-1] for c in sh.call_args_list if c.args[:3] == ("gh", "pr", "comment")]
        self.assertEqual(len(posts), 1)
        self.assertIn(owner_text.ASK_MARK, posts[0])
        self.assertIn(r.FACTORY_MARK, posts[0])



class ApprovalClosesTheCard(unittest.TestCase):
    """A PR blocked only on the owner's approval was merged on that approval, and its card still asked for the owner."""
    LISTEN = "Refs #5\n\nBLOCKED: the new sounds are not in the inbox; the owner needs to listen to them before merge."

    def setUp(self):
        self.r = load_review("demogame")

    def merged(self, body, **k):
        r = self.r
        with mock.patch.object(r, "sh", return_value=mock.Mock(returncode=0, stdout="[]", stderr="")), \
             mock.patch.object(r, "pr_body_text", return_value=body), mock.patch.object(r, "TRACKER", mock.Mock()), \
             mock.patch.object(r, "close_issue") as close, mock.patch.object(r, "set_state"), mock.patch.object(r, "comment"):
            r.merge(9, "DR-5", "note", **k)
        return close.called

    def test_owner_approval_closes_a_card_that_waited_only_for_it(self):
        self.assertTrue(self.merged(self.LISTEN, approved=True))

    def test_without_the_owner_it_stays_open(self):
        self.assertFalse(self.merged(self.LISTEN))

    def test_unfinished_work_stays_open(self):
        for text in ("Refs #5", "Refs #5\n\nBLOCKED: the model was not built.",
                     "Refs #5\n\nBLOCKED: 3 tests fail; the owner must review them.",
                     self.LISTEN + "\n\nBLOCKED: the loader cannot place characters."):
            self.assertFalse(self.merged(text, approved=True), text)

    def test_a_second_approval_is_not_kept_for_a_merged_pr(self):
        r = self.r
        c = [{"id": x, "body": b, "createdAt": "2026-12-28T12:00:00Z", "user": {"id": r.OWNER_ID}}
             for x, b in (("1", "merge"), ("2", "approved"))]
        i = {"id": "DR-5", "identifier": "DR-5", "delegate": None, "description": "", "comments": {"nodes": c}}
        pr = {"number": 9, "headRefOid": "abc", "headRefName": "b"}
        st = {"done": [], "since": "2026-12-01T00:00:00Z"}
        with mock.patch.object(r, "open_pr_for", side_effect=[pr, None]), mock.patch.object(r, "comment") as said, \
             mock.patch.object(r, "statuses", return_value=[{"state": "failure"}]), \
             mock.patch.object(r, "merge", return_value=True) as merge:
            r.handle_owner_comments([i], st)
        said.assert_not_called()
        self.assertTrue(merge.call_args.kwargs["approved"])
        self.assertFalse(st.get("approved"))
        self.assertEqual(sorted(st["done"]), ["1", "2"])


if __name__ == "__main__":
    unittest.main()
