"""Tests for learned builder routing (success, speed, subscription cost, quota pressure, and trials)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "mac"))
os.environ["FORGEWRIGHT_NO_POPUPS"] = "1"
os.environ["FORGEWRIGHT_NO_PHONE"] = "1"

import review  # noqa: E402
import routing  # noqa: E402
import status  # noqa: E402


class LearnedRoutingTests(unittest.TestCase):
    def test_default_pool_includes_antigravity_and_cold_start_prefers_opencode_twice(self):
        self.assertIn("antigravity", routing.DEFAULT_POOL)
        # Cold start (no outcomes): opencode (free, 0.60), then antigravity (Ultra, 0.495),
        # then codex (0.4075), then opencode takes its 2nd concurrent slot (0.35) before paid subs.
        self.assertEqual(routing.balance("codex", art=False, codex_ok=True, loads={}), "opencode")
        self.assertEqual(routing.balance("codex", art=False, codex_ok=True, loads={"opencode": 1}), "antigravity")
        self.assertEqual(
            routing.balance("codex", art=False, codex_ok=True, loads={"opencode": 1, "antigravity": 1}),
            "codex",
        )
        self.assertEqual(
            routing.balance("codex", art=False, codex_ok=True, loads={"opencode": 1, "antigravity": 1, "codex": 1}),
            "opencode",
        )

    def test_24h_pacing_prevents_burning_antigravity_ultra_too_early(self):
        now = 1_800_000_000
        # Antigravity already ran 8 builds in the last 24h (all passing), while codex has 0 runs in 24h
        outcomes = [
            *[[now - 1800 * (i + 1), "antigravity", "gemini-helium", "code", "medium", "pass_1st", 300] for i in range(8)],
            *[[now - 3 * 86400 - 1800 * i, "codex", "gpt-6.1-terra", "code", "medium", "pass_1st", 300] for i in range(5)],
            *[[now - 1800 * (i + 1), "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 300] for i in range(5)],
        ]
        models = {"antigravity": "gemini-helium", "codex": "gpt-6.1-terra", "opencode": "brainiac/brainiac-model"}
        picked = routing.balance(
            "codex", art=False, codex_ok=True, loads={"opencode": 2},
            outcomes=outcomes, models=models, kind="code", difficulty="medium", now=now,
        )
        self.assertEqual(picked, "codex")

    def test_strong_antigravity_outcomes_win_general_pool(self):
        now = 1_800_000_000
        outcomes = [
            # Antigravity: 6/6 fast 1st-try passes on current model
            *[
                [now - 3600 * (i + 1), "antigravity", "gemini-helium", "code", "medium", "pass_1st", 180]
                for i in range(6)
            ],
            # Codex: 2/6 passes, slower
            *[
                [now - 3600 * (i + 1), "codex", "gpt-6.1-terra", "code", "medium", "pass_1st" if i < 2 else "fail_1st", 1200]
                for i in range(6)
            ],
            # OpenCode: busy (load=2)
            *[
                [now - 3600 * (i + 1), "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 300]
                for i in range(6)
            ],
        ]
        models = {"antigravity": "gemini-helium", "codex": "gpt-6.1-terra", "opencode": "brainiac/brainiac-model"}
        picked = routing.balance(
            "codex", art=False, codex_ok=True, loads={"opencode": 2},
            outcomes=outcomes, models=models, kind="code", difficulty="medium", now=now,
        )
        self.assertEqual(picked, "antigravity")

    def test_poor_antigravity_with_hangs_loses_to_codex(self):
        now = 1_800_000_000
        outcomes = [
            *[
                [now - 3600 * (i + 1), "antigravity", "gemini-helium", "code", "medium", "hang" if i < 3 else "fail_1st", 2400]
                for i in range(6)
            ],
            *[
                [now - 3600 * (i + 1), "codex", "gpt-6.1-terra", "code", "medium", "pass_1st", 300]
                for i in range(6)
            ],
            *[
                [now - 3600 * (i + 1), "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 300]
                for i in range(6)
            ],
        ]
        models = {"antigravity": "gemini-helium", "codex": "gpt-6.1-terra", "opencode": "brainiac/brainiac-model"}
        picked = routing.balance(
            "codex", art=False, codex_ok=True, loads={"opencode": 2},
            outcomes=outcomes, models=models, kind="code", difficulty="medium", now=now,
        )
        self.assertEqual(picked, "codex")

    def test_speed_and_quota_pressure_shift_routing(self):
        now = 1_800_000_000
        # Equal pass rates for codex and antigravity, but codex is slow and hit quota 3 times in 7d
        outcomes = [
            *[[now - 1000 * (i + 1), "codex", "gpt-6.1-terra", "code", "medium", "pass_1st", 3000] for i in range(5)],
            *[[now - 1000 * (i + 1), "antigravity", "gemini-helium", "code", "medium", "pass_1st", 240] for i in range(5)],
            *[[now - 1000 * (i + 1), "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 300] for i in range(5)],
        ]
        models = {"antigravity": "gemini-helium", "codex": "gpt-6.1-terra", "opencode": "brainiac/brainiac-model"}
        quota_hits = {"codex": [now - 600, now - 1200, now - 1800]}
        picked = routing.balance(
            "codex", art=False, codex_ok=True, loads={"opencode": 2},
            outcomes=outcomes, models=models, quota_hits=quota_hits, kind="code", difficulty="medium", now=now,
        )
        self.assertEqual(picked, "antigravity")

    def test_model_upgrade_resets_history_and_grants_trial(self):
        now = 1_800_000_000
        # Old model failed badly, but configured model upgraded to gemini-helium-v2 -> fresh prior + trial bonus
        outcomes = [
            *[[now - 3600 * (i + 1), "antigravity", "gemini-helium-v1", "code", "medium", "hang", 3000] for i in range(6)],
            *[[now - 3600 * (i + 1), "codex", "gpt-6.1-terra", "code", "medium", "pass_1st", 400] for i in range(6)],
            *[[now - 3600 * (i + 1), "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 300] for i in range(6)],
        ]
        models = {"antigravity": "gemini-helium-v2", "codex": "gpt-6.1-terra", "opencode": "brainiac/brainiac-model"}
        stats = routing.vendor_stats("antigravity", outcomes, model="gemini-helium-v2", now=now)
        self.assertEqual(stats["n"], 0)
        score_agy = routing.builder_score(
            "antigravity", outcomes=outcomes, model="gemini-helium-v2", load=0, now=now
        )
        score_codex = routing.builder_score(
            "codex", outcomes=outcomes, model="gpt-6.1-terra", load=0, now=now
        )
        # New model gets trial exploration bonus so it can compete for a trial card
        self.assertGreater(score_agy, score_codex - 0.10)

    def test_cost_weights_override_from_config(self):
        now = 1_800_000_000
        # Make codex very expensive (low sub) and antigravity cheap -> antigravity wins over codex
        weights = {"opencode": 0.0, "antigravity": 0.1, "codex": 1.2}
        picked = routing.balance(
            "codex", art=False, codex_ok=True, loads={"opencode": 2},
            cost_weights=weights, now=now,
        )
        self.assertEqual(picked, "antigravity")

    def test_record_outcome_and_quota_hit_prune_old_entries(self):
        now = 1_800_000_000
        st = {
            "builder_outcomes": [
                [now - 40 * 86400, "antigravity", "gemini-helium", "code", "medium", "fail_1st", 600],
            ],
            "quota_hits": {
                "codex": [now - 10 * 86400],
            },
        }
        review.record_outcome(st, "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 240, now=now)
        review.record_quota_hit(st, "codex", now=now)
        self.assertEqual(len(st["builder_outcomes"]), 1)
        self.assertEqual(st["builder_outcomes"][0][1], "opencode")
        self.assertEqual(st["builder_outcomes"][0][5], "pass_1st")
        self.assertEqual(st["quota_hits"]["codex"], [int(now)])

    def test_status_routing_health_formats_scores(self):
        now = 1_800_000_000
        lanes = [
            {
                "builder_outcomes": [
                    [now - 1000, "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 240],
                    [now - 2000, "opencode", "brainiac/brainiac-model", "code", "medium", "pass_1st", 300],
                    [now - 3000, "antigravity", "gemini-helium", "code", "medium", "fail_1st", 900],
                ],
                "quota_hits": {"codex": [now - 500]},
            }
        ]
        parts = status.routing_health(lanes, now)
        joined = " | ".join(parts)
        self.assertIn("opencode", joined)
        self.assertIn("100%", joined)
        self.assertIn("antigravity", joined)


if __name__ == "__main__":
    unittest.main()
