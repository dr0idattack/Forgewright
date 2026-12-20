import json
import shutil
import subprocess
import unittest
from unittest import mock

import pr_lint
import review

PRE = "**Adversarial review (pre-check): FAIL**\n\nNo checklist."
LLM = "**Adversarial review (claude): FAIL**\n\nBug."


class PreCheckRoundsTests(unittest.TestCase):
    # Redgrain PR #60: three pre-check fails (paperwork only) used up the review rounds and went to the owner.
    def test_pre_check_fails_do_not_use_review_rounds(self):
        self.assertEqual(review.fail_rounds([PRE, PRE, PRE, LLM]), 1)
        self.assertLessEqual(review.fail_rounds([PRE] * review.PRECHECK_MAX), review.MAX_ROUNDS)

    def test_too_many_pre_check_fails_still_end_the_rounds(self):
        self.assertGreater(review.fail_rounds([PRE] * (review.PRECHECK_MAX + 1)), review.MAX_ROUNDS)

    def test_pr_fail_rounds_reads_the_failed_review_comments(self):
        out = mock.Mock(stdout=json.dumps([PRE, PRE, PRE]), returncode=0)
        with mock.patch.object(review, "sh", return_value=out) as sh:
            self.assertEqual(review.pr_fail_rounds(60), 0)
        self.assertIn(review.FAILS_JQ, sh.call_args[0])

    def test_fails_jq_keeps_only_failed_reviews(self):
        if not shutil.which("jq"):
            self.skipTest("jq is not installed: the FAILS_JQ filter was not run")
        doc = {"comments": [{"body": PRE}, {"body": LLM}, {"body": "**Adversarial review (claude): PASS**"},
                            {"body": "a note"}]}
        out = subprocess.run(["jq", "-c", review.FAILS_JQ], input=json.dumps(doc), capture_output=True, text=True, check=True)
        self.assertEqual(review.fail_rounds(json.loads(out.stdout)), 1)


class FirstDispatchRulesTests(unittest.TestCase):
    def dispatched(self, desc):
        calls = []
        with mock.patch.object(review, "linear", lambda q, v, **k: calls.append(v) or {}), \
                mock.patch.object(review, "issue_label", lambda i, st: None):
            issue = {"identifier": "PLA-3", "id": "z", "title": "Android flow", "delegate": None,
                     "description": desc, "state": {"type": "unstarted"}}
            review.dispatch([issue], {})
        return calls[-1]["d"]

    def test_first_dispatch_has_the_pr_rules_and_lessons_pointer(self):
        d = self.dispatched("[agent=claude]\n\nMake the run flow work.")
        self.assertIn(review.PR_LINT_RULE, d)
        self.assertIn(".factory/ISSUE.md", d)

    def test_dispatch_again_adds_the_rules_once(self):
        d = self.dispatched(self.dispatched("[agent=claude]\n\nMake the run flow work."))
        self.assertEqual(d.count(review.PR_LINT_RULE), 1)

    def test_dispatch_again_after_linear_escapes_adds_the_rules_once(self):
        d = self.dispatched("[agent=claude]\n\nMake the run flow work.").replace("[", "\\[").replace("]", "\\]")
        self.assertEqual(self.dispatched(d).count(review.DISPATCH_MARK), 1)

    def test_fix_round_text_has_the_rules_once(self):
        d = self.dispatched("[agent=claude]\n\nMake the run flow work.")
        self.assertEqual(review.with_spec("Fix it.", d).count(review.PR_LINT_RULE), 1)


class NestedBulletTests(unittest.TestCase):
    def test_nested_acceptance_bullets_are_not_items(self):
        spec = "## Acceptance\n\n- A works.\n  - detail one\n  - detail two\n- B works.\n"
        body = "## Acceptance checklist\n- [x] A works — evidence: `TestA`\n- [x] B works — evidence: `TestB`\n"
        self.assertEqual(pr_lint.acceptance_findings(spec, body), [])


if __name__ == "__main__":
    unittest.main()
