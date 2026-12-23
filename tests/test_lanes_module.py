"""Unit tests for shared work-channel / lane module (lanes.py)."""
import unittest

import lanes


class LanesRegistryAndSlotsTests(unittest.TestCase):
    def test_build_lanes_returns_consistent_registries(self):
        lin, gh, side, lfo, ofl = lanes.build_lanes(
            backend="github",
            home="/tmp/fw",
            project="DemoGame",
            agy_dir="/tmp/agy",
            grok_dir="/tmp/grok",
            agy_build_lane=True,
            opencode_model="linuxbox/qwen",
            claude_model="sonnet",
            agy_model="gemini-4-neon",
        )
        self.assertIn("antigravity", lin)
        self.assertIn("grok", lin)
        self.assertEqual(set(gh), {"opencode", "claude", "antigravity"})
        self.assertIs(side, gh)
        self.assertEqual(lfo["owner:agy"], "antigravity")
        self.assertEqual(ofl["antigravity"], "owner:agy")

        lin2, gh2, side2, lfo2, ofl2 = lanes.build_lanes(
            backend="linear",
            home="/tmp/fw",
            project="Appone",
            agy_dir="/tmp/agy",
            grok_dir="/tmp/grok",
            agy_build_lane=False,
            opencode_model="linuxbox/qwen",
            claude_model="sonnet",
            agy_model="gemini-4-neon",
        )
        self.assertIs(side2, lin2)
        self.assertNotIn("antigravity", gh2)
        self.assertNotIn("owner:agy", lfo2)
        self.assertEqual(ofl2["claude"], "owner:claude")

    def test_lane_jobs_preserves_single_slot_and_extra_invariant(self):
        st = {}
        j1 = {"key": "DR-1", "pid": 101}
        j2 = {"key": "DR-2", "pid": 102}
        lanes.set_lane_jobs(st, "agy", [j1, j2])
        self.assertEqual(st["agy"], j1)
        self.assertEqual(st["agy_extra"], [j2])
        self.assertEqual(lanes.lane_jobs(st, "agy"), [j1, j2])
        self.assertEqual(lanes.active_lane_keys(st, {"antigravity": {"job": "agy"}}), {"DR-1", "DR-2"})

        lanes.set_lane_jobs(st, "agy", [j2])
        self.assertEqual(st["agy"], j2)
        self.assertNotIn("agy_extra", st)

        lanes.set_lane_jobs(st, "agy", [])
        self.assertIsNone(st["agy"])
        self.assertNotIn("agy_extra", st)

    def test_lane_concurrency_aliases_and_linear_default(self):
        cfg = {"agy": 2, "local": "3", "cl": 0}
        self.assertEqual(lanes.lane_concurrency("antigravity", "github", cfg), 2)
        self.assertEqual(lanes.lane_concurrency("opencode", "github", cfg), 3)
        self.assertEqual(lanes.lane_concurrency("claude", "github", cfg), 1)
        self.assertEqual(lanes.lane_concurrency("antigravity", "linear", cfg), 1)


class LanesLifecycleTests(unittest.TestCase):
    def test_no_commit_escalation_ladder(self):
        self.assertEqual(lanes.no_commit_escalation("github", "opencode", True), "local_replan")
        self.assertEqual(lanes.no_commit_escalation("github", "antigravity", True), "agy_to_claude")
        self.assertEqual(lanes.no_commit_escalation("github", "opencode", False), "fix_to_claude")
        self.assertEqual(lanes.no_commit_escalation("github", "antigravity", False), "fix_to_claude")
        self.assertEqual(lanes.no_commit_escalation("github", "claude", True), "needs_owner")
        self.assertEqual(lanes.no_commit_escalation("linear", "antigravity", True), "needs_owner")

    def test_agy_round_due_and_finish_action(self):
        pr = {"headRefOid": "abc", "isDraft": True, "mergeable": "MERGEABLE"}
        self.assertEqual(lanes.agy_round_due(pr, "failure", "antigravity", [], fails=1, lane="antigravity"), "fix")
        self.assertEqual(
            lanes.agy_round_due({"headRefOid": "abc", "isDraft": False, "mergeable": "CONFLICTING"},
                                "success", "antigravity", [], fails=0, lane="antigravity"),
            "conflict",
        )
        self.assertEqual(lanes.agy_finish_action({"base": "origin/main"}, None), "create")
        self.assertEqual(lanes.agy_finish_action({"base": "origin/branch"}, None), "drop")
        self.assertEqual(lanes.agy_finish_action({"base": "origin/branch"}, {"number": 5}), "ready")

    def test_agy_elsewhere_handles_single_and_set_own_pids(self):
        out = "100\n200\n300\n"
        self.assertTrue(lanes.agy_elsewhere(out, 100, limit=2))
        self.assertFalse(lanes.agy_elsewhere(out, {100, 200}, limit=2))
        self.assertTrue(lanes.agy_elsewhere(out, {100, 200}, limit=1))
