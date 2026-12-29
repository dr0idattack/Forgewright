"""Keep Antigravity out of default general builds, last in review ties, and stop tag edits from busting router cache."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["FORGEWRIGHT_NO_POPUPS"] = "1"
os.environ["FORGEWRIGHT_NO_PHONE"] = "1"
import review  # noqa: E402
import routing  # noqa: E402


class AgyQuotaGuardTests(unittest.TestCase):
    def test_default_pool_excludes_antigravity(self):
        self.assertNotIn("antigravity", routing.DEFAULT_POOL)
        self.assertEqual(review.balance("codex", art=False, codex_ok=True, loads={}, agy_ok=True), "opencode")
        self.assertEqual(review.balance("codex", art=True, codex_ok=False, loads={}, agy_ok=True), "claude")
        # Explicit project opt-in via pool still works.
        self.assertEqual(
            review.balance("codex", art=False, codex_ok=True, loads={}, agy_ok=True, pool=("antigravity", "codex")),
            "antigravity",
        )

    def test_github_default_order_excludes_antigravity(self):
        issue = {"title": "Fix crash", "description": "Fix startup crash"}
        label = {"kind": "code", "difficulty": "medium", "reason": "bug"}
        picked = routing.route_github_issue(
            issue,
            label,
            available_lanes=("antigravity", "opencode", "codex"),
            loads={},
            lane_ok_map={"antigravity": True, "opencode": True, "codex": True},
        )
        self.assertEqual(picked, "opencode")
        # Even when opencode and codex are busy/down, default general routing falls back to claude over antigravity.
        picked2 = routing.route_github_issue(
            issue,
            label,
            available_lanes=("antigravity", "claude"),
            loads={},
            lane_ok_map={"antigravity": True, "claude": True},
        )
        self.assertEqual(picked2, "claude")

    def test_reviewers_demote_antigravity_behind_codex_and_claude(self):
        self.assertEqual(review.REVIEWERS, ("codex", "claude", "antigravity"))
        self.assertEqual(review.reviewer_for("opencode", counts={}), "codex")
        self.assertEqual(review.reviewer_for("codex", counts={"antigravity": 2, "claude": 2}), "claude")

    def test_issue_label_cache_ignores_factory_tags_and_escapes(self):
        st = {}
        issue = {"identifier": "PLA-99", "id": "u99", "title": "Fix bug", "description": "Real spec text"}
        ans = '{"kind":"code","difficulty":"medium","reason":"bug"}'
        with mock.patch.object(review, "CLASSIFIER", "haiku,keywords"), \
             mock.patch.object(review, "ask_haiku", return_value=ans) as h:
            review.issue_label(issue, st)
            # Factory adds [agent=...] tag
            issue["description"] = "[agent=antigravity]\n\nReal spec text"
            review.issue_label(issue, st)
            # Linear escapes brackets and factory appends dispatch rules
            issue["description"] = f"\\[agent=antigravity\\]\n\nReal spec text\n\n---\n{review.DISPATCH_MARK}\nrules"
            review.issue_label(issue, st)
            self.assertEqual(h.call_count, 1)
            # A real change to the spec text still invalidates the cache
            issue["description"] = "[agent=antigravity]\n\nDifferent spec text"
            review.issue_label(issue, st)
            self.assertEqual(h.call_count, 2)


if __name__ == "__main__":
    unittest.main()
