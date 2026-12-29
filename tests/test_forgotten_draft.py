"""The pass's PR list has no commits (31 GraphQL points per pass); one commit date is read only when it decides."""
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import review  # noqa: E402

NOW = 1_797_800_000  # 2026-12-20T20:53:20Z


def answer(text):
    return mock.patch.object(review, "sh", return_value=subprocess.CompletedProcess([], 0, text, ""))


class ForgottenDraftTest(unittest.TestCase):
    pr = {"number": 62, "isDraft": True, "headRefName": "examplefactory/pla-72-x", "headRefOid": "abc", "labels": []}

    def test_an_old_draft_is_ready_and_costs_one_rest_call(self):
        with answer("2026-12-20T20:43:20Z\n") as sh:
            self.assertTrue(review.forgotten_draft(self.pr, False, [], False, NOW))
        sh.assert_called_once()
        self.assertEqual(sh.call_args.args[:2], ("gh", "api"))
        self.assertIn("/commits/abc", sh.call_args.args[2])

    def test_a_fresh_commit_or_a_running_agent_waits(self):
        with answer("2026-12-20T20:51:20Z\n"):
            self.assertFalse(review.forgotten_draft(self.pr, False, [], False, NOW))
        with answer("2026-12-20T20:43:20Z\n"):
            self.assertFalse(review.forgotten_draft(self.pr, False, [], True, NOW))

    def test_no_call_when_another_rule_already_says_no(self):
        with answer("2026-12-20T20:43:20Z\n") as sh:
            self.assertFalse(review.forgotten_draft(dict(self.pr, isDraft=False), False, [], False, NOW))
            self.assertFalse(review.forgotten_draft(self.pr, True, [], False, NOW))
            self.assertFalse(review.forgotten_draft(self.pr, False, ["abc"], False, NOW))
        sh.assert_not_called()

    def test_an_unknown_date_readies_nothing(self):
        for text in ("", "null\n", '{"message":"Not Found"}'):
            with answer(text):
                self.assertFalse(review.forgotten_draft(self.pr, False, [], False, NOW))


class PartialDraftTest(unittest.TestCase):
    """2026-12-21: a builder ran out mid-issue and wrote "This is a partial implementation ... Keep this PR in draft."
    Heal marked the draft ready anyway, and the half-built PR failed three reviews in a row."""
    pr = {"number": 62, "isDraft": True, "headRefName": "examplefactory/pla-72-x", "headRefOid": "abc", "labels": [],
          "body": "## Summary\n\nThis is a partial implementation; the playable flow remains incomplete. Keep this PR in draft."}

    def heal(self, pr):
        with mock.patch.object(review, "pr_key", return_value="PLA-72"), \
             mock.patch.object(review, "read_cyrus_log", return_value=""), \
             mock.patch.object(review, "statuses", return_value=[]), \
             mock.patch.object(review, "forgotten_draft", side_effect=lambda pr, _s, done, _r, _n: pr["headRefOid"] not in done), \
             mock.patch.object(review, "issue", return_value={"id": "i1", "description": "[agent=codex]\n\nB-sides."}), \
             mock.patch.object(review, "comment") as comment, \
             mock.patch.object(review, "sh") as sh:
            st = {}
            review.heal_prs(st, [pr], [], set(), NOW)
            review.heal_prs(st, [pr], [], set(), NOW)
        return comment, sh

    def test_a_partial_draft_goes_back_to_its_builder_once(self):
        comment, sh = self.heal(self.pr)
        self.assertNotIn(("gh", "pr", "ready"), [c.args[:3] for c in sh.call_args_list])
        comment.assert_called_once()
        self.assertIn("finish", comment.call_args.args[1].lower())

    def test_a_finished_draft_is_still_marked_ready(self):
        comment, sh = self.heal(dict(self.pr, body="## Summary\n\nAdds B-sides."))
        self.assertIn(("gh", "pr", "ready"), [c.args[:3] for c in sh.call_args_list])
        comment.assert_not_called()


class PendingMarkDraftTest(unittest.TestCase):
    """2026-12-29: a builder opened its PR ready, the factory put the waiting mark on the head, then the PR went back
    to draft. The waiting mark is not a review, but heal read it as one and left the finished draft for 37 minutes."""
    pr = {"number": 64, "isDraft": True, "headRefName": "examplefactory/pla-74-x", "headRefOid": "def", "labels": [],
          "body": "## Summary\n\nAdds an elite."}

    def test_a_draft_with_only_the_waiting_mark_is_marked_ready(self):
        mark = [{"state": "pending", "description": review.PENDING_MARK, "updated_at": "2026-12-20T20:00:00Z"}]
        with mock.patch.object(review, "pr_key", return_value="PLA-74"), \
             mock.patch.object(review, "read_cyrus_log", return_value=""), \
             mock.patch.object(review, "statuses", return_value=mark), \
             mock.patch.object(review, "commit_age", return_value=3600), \
             mock.patch.object(review, "sh") as sh:
            review.heal_prs({}, [self.pr], [], set(), NOW)
        self.assertIn(("gh", "pr", "ready", "64"), [c.args[:4] for c in sh.call_args_list])


if __name__ == "__main__":
    unittest.main()
