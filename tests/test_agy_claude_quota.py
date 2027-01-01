"""Tests for tapping Antigravity Ultra's separate weekly Claude Opus/Sonnet quota bucket."""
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


class AgyClaudeQuotaTests(unittest.TestCase):
    def test_agent_config_parses_spaced_model_tag_and_clears_effort(self):
        desc = "[agent=antigravity] [model=Claude Sonnet 5.5 (Medium)]\n\nFix bug."
        cfg = routing.agent_config("antigravity", "Fix bug", desc, review.TIERS)
        self.assertEqual(cfg["model"], "Claude Sonnet 5.5 (Medium)")
        self.assertEqual(cfg["effort"], "")

    def test_agy_live_model_falls_back_to_claude_when_both_gemini_models_down(self):
        now = 1_800_000_000
        ex = review.TIERS["antigravity"]["exec"][0]
        plan = review.TIERS["antigravity"]["plan"][0]
        st = {"agy_model_down": {ex: now + 3600, plan: now + 3600}}
        self.assertEqual(review.agy_live_model(st, ex, now=now), review.TIERS["antigravity"]["claude_exec"][0])
        self.assertEqual(review.agy_live_model(st, plan, now=now), review.TIERS["antigravity"]["claude_plan"][0])

    def test_agy_claude_offload_paces_daily_and_falls_back_when_claude_down(self):
        now = 1_800_000_000
        st = {}
        with mock.patch.object(review, "claude_ok", return_value=True), \
             mock.patch.object(review, "agy_claude_ok", return_value=True):
            # First two Claude cards in 24h offload to Antigravity's separate Claude quota
            res1 = review.agy_claude_offload(st, "claude", "[agent=claude] [model=opus] Hard task", art=False, difficulty="hard", now=now)
            self.assertEqual(res1, ("antigravity", review.TIERS["antigravity"]["claude_plan"][0]))
            res2 = review.agy_claude_offload(st, "claude", "[agent=claude] Medium task", art=False, difficulty="medium", now=now + 60)
            self.assertEqual(res2, ("antigravity", review.TIERS["antigravity"]["claude_exec"][0]))
            # Third card in 24h stays on standalone Claude while standalone Claude is up (paces Ultra weekly quota)
            res3 = review.agy_claude_offload(st, "claude", "[agent=claude] Third task", art=False, difficulty="medium", now=now + 120)
            self.assertIsNone(res3)
        # When standalone Claude is out of quota, bypass daily cap and use Antigravity's Claude quota
        with mock.patch.object(review, "claude_ok", return_value=False), \
             mock.patch.object(review, "agy_claude_ok", return_value=True):
            res4 = review.agy_claude_offload(st, "claude", "[agent=claude] Fourth task", art=False, difficulty="medium", now=now + 180)
            self.assertEqual(res4, ("antigravity", review.TIERS["antigravity"]["claude_exec"][0]))

    def test_agy_claude_offload_respects_model_down_and_agy_off(self):
        now = 1_800_000_000
        sonnet = review.TIERS["antigravity"]["claude_exec"][0]
        st = {"agy_model_down": {sonnet: now + 7200}}
        with mock.patch.object(review, "claude_ok", return_value=False):
            self.assertIsNone(review.agy_claude_offload(st, "claude", "Task", art=False, difficulty="medium", now=now))

    def test_run_reviewer_falls_back_to_agy_claude_on_claude_quota_error(self):
        calls = []

        def fake_sh(*args, **kwargs):
            calls.append(args)
            if args[0].endswith("claude"):
                return mock.Mock(stdout="", stderr="You have hit your 5-hour limit", returncode=1)
            return mock.Mock(stdout="VERDICT: PASS", stderr="", returncode=0)

        with mock.patch.object(review, "sh", side_effect=fake_sh), \
             mock.patch.object(review, "agy_off_until", return_value=0):
            out = review.run_reviewer("claude", "/tmp", "review prompt", builder="codex")
        self.assertIn("VERDICT: PASS", out)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0], "agy")
        self.assertIn(review.TIERS["antigravity"]["claude_exec"][0], calls[1])

    def test_dispatch_with_empty_state_does_not_probe_claude_or_agy(self):
        delegated = []

        def fake_delegate(issue_id, desc):
            delegated.append((issue_id, desc))

        with mock.patch.object(review, "delegate_to_factory", side_effect=fake_delegate), \
             mock.patch.object(review, "issue_label", return_value=None), \
             mock.patch.object(review, "claude_ok", side_effect=AssertionError("must not probe")), \
             mock.patch.object(review, "agy_claude_ok", side_effect=AssertionError("must not probe")):
            review.dispatch([{"identifier": "PLA-1", "id": "1", "title": "Fix bug", "delegate": None,
                              "description": "[agent=claude]\n\nFix it.", "state": {"type": "unstarted"}}], {})
        self.assertTrue(delegated)
        self.assertIn("agent=claude", delegated[0][1])

    def test_dispatch_offloads_when_claude_checked_and_down(self):
        st = {"claude_checked": 1_800_000_000, "claude_ok": False}
        updated = []

        def fake_set_description(issue_id, desc, **kwargs):
            updated.append((issue_id, desc))

        issue = {"identifier": "PLA-1", "id": "1", "title": "Fix bug", "delegate": None,
                 "description": "[agent=claude]\n\nFix it.", "state": {"type": "unstarted"}}
        with mock.patch.object(review, "set_description", side_effect=fake_set_description), \
             mock.patch.object(review, "issue_label", return_value=None), \
             mock.patch.object(review, "claude_ok", return_value=False), \
             mock.patch.object(review, "agy_claude_ok", return_value=True):
            review.dispatch([issue], st)
        self.assertTrue(updated)
        self.assertIn("[agent=antigravity]", updated[0][1])
        self.assertIn(review.TIERS["antigravity"]["claude_exec"][0], updated[0][1])


if __name__ == "__main__":
    unittest.main()
