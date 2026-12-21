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


if __name__ == "__main__":
    unittest.main()
