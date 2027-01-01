"""Tests for shared routing and tier selection (routing.py) across Linear and GitHub backends."""
import unittest
from unittest.mock import patch

import review
import routing


class SharedRoutingModuleTests(unittest.TestCase):
    def test_balance_respects_custom_pool(self):
        # GitHub-style pool without codex/grok
        pool = ("antigravity", "opencode", "claude")
        # General non-art code balances across enabled lanes
        self.assertEqual(
            routing.balance("codex", False, True, {"antigravity": 1, "opencode": 0, "claude": 0}, pool=pool),
            "opencode",
        )
        # Art/hard excludes opencode even when in custom pool
        self.assertEqual(
            routing.balance("codex", True, True, {"antigravity": 2, "opencode": 0, "claude": 0}, pool=pool),
            "claude",
        )
        # When antigravity is down, falls back within pool
        self.assertEqual(
            routing.balance("codex", True, True, {"antigravity": 0, "claude": 1}, agy_ok=False, pool=pool),
            "claude",
        )

    def test_route_github_issue_uses_shared_router_and_pool(self):
        lanes = ("opencode", "antigravity", "claude")
        ok = {"opencode": True, "antigravity": True, "claude": True}

        # Design/sound goes to antigravity when enabled
        iss = {"title": "Add tavern music loop", "description": "Play ambient audio.", "labels": ["fx:plan"]}
        self.assertEqual(
            routing.route_github_issue(iss, {"kind": "sound", "difficulty": "medium"}, lanes, {}, ok),
            "antigravity",
        )
        # Hard code skips opencode (no_opencode) and balances between antigravity and claude
        hard = {"title": "Refactor combat state", "description": "Multi-system rewrite.", "labels": ["fx:plan"]}
        self.assertEqual(
            routing.route_github_issue(hard, {"kind": "code", "difficulty": "hard"}, lanes, {"antigravity": 1, "claude": 0}, ok),
            "claude",
        )
        # Writing (non-hard) goes to opencode when up
        copy = {"title": "NPC bark lines", "description": "Write 10 tavern quips.", "labels": ["fx:plan"]}
        self.assertEqual(
            routing.route_github_issue(copy, {"kind": "writing", "difficulty": "easy"}, lanes, {}, ok),
            "opencode",
        )
        # Explicit [agent=claude] tag wins over classifier
        tagged = {"title": "Tweak button text", "description": "[agent=claude]\n\nSmall tweak.", "labels": ["fx:plan"]}
        self.assertEqual(
            routing.route_github_issue(tagged, {"kind": "writing", "difficulty": "easy"}, lanes, {}, ok),
            "claude",
        )
        # Antigravity down falls back to claude for sound/design
        self.assertEqual(
            routing.route_github_issue(iss, {"kind": "sound", "difficulty": "medium"}, lanes, {},
                                       {"opencode": True, "antigravity": False, "claude": True}),
            "claude",
        )

    def test_agent_config_helium_neon_shared(self):
        tiers = review.TIERS
        easy = routing.agent_config("antigravity", "Fix typo", "Small tweak", tiers, difficulty="easy")
        med = routing.agent_config("antigravity", "Add toggle", "Add settings toggle", tiers, difficulty="medium")
        hard = routing.agent_config("antigravity", "Redesign sync", "Multi-system sync", tiers, difficulty="hard")
        plan_med = routing.agent_config("antigravity", "Design inventory architecture", "Design only, no code", tiers, difficulty="medium")
        self.assertEqual(easy["model"], "gemini-helium")
        self.assertEqual(med["model"], "gemini-helium")
        self.assertEqual(hard["model"], "gemini-4-neon")
        self.assertEqual(plan_med["model"], "gemini-4-neon")

    def test_merge_tiers_and_configurable_specialists_and_pool(self):
        base = {
            "claude": {"plan": "opus", "exec": "sonnet", "easy": "haiku"},
            "antigravity": {"plan": ("gemini-4-neon", "medium"), "exec": ("gemini-helium", "medium")},
        }
        merged = routing.merge_tiers(base, {
            "claude": {"exec": "claude-custom"},
            "antigravity": {"exec": ["gemini-next", "high"]},
            "xyz": {"exec": "xyz-1"},
        })
        self.assertEqual(merged["claude"]["exec"], "claude-custom")
        self.assertEqual(merged["claude"]["plan"], "opus")
        self.assertEqual(merged["antigravity"]["exec"], ("gemini-next", "high"))
        self.assertEqual(merged["xyz"]["exec"], "xyz-1")
        # Original base untouched
        self.assertEqual(base["claude"]["exec"], "sonnet")

        # Configurable specialists override hardcoded design/sound/writing routing
        specs = {"design": "codex", "sound": "claude"}
        self.assertEqual(
            routing.route_agent("Design level flow", "Open question", {"kind": "design", "difficulty": "medium"}, specialists=specs),
            "codex",
        )
        self.assertEqual(
            routing.route_agent("Add chime", "Audio cue", {"kind": "sound", "difficulty": "easy"}, specialists=specs),
            "claude",
        )
        # Configurable tie-break pool (at equal cost weights, pool order breaks ties)
        self.assertEqual(
            routing.balance("codex", False, True, {"codex": 0, "antigravity": 0}, pool=("codex", "antigravity"),
                            cost_weights={"codex": 0.5, "antigravity": 0.5}),
            "codex",
        )

    def test_string_tier_override_for_tuple_vendor_preserves_effort(self):
        base = {"antigravity": {"plan": ("gemini-4-neon", "medium"), "exec": ("gemini-helium", "medium")}}
        merged = routing.merge_tiers(base, {"antigravity": {"exec": "gemini-next"}})
        self.assertEqual(merged["antigravity"]["exec"], ("gemini-next", "medium"))
        # 1-element list and new tier key on tuple-typed vendor also normalize to 2-tuples
        merged2 = routing.merge_tiers(base, {"antigravity": {"exec": ["gemini-one"], "easy": "gemini-easy"}})
        self.assertEqual(merged2["antigravity"]["exec"], ("gemini-one", "medium"))
        self.assertEqual(merged2["antigravity"]["easy"], ("gemini-easy", "medium"))

    def test_codex_specialist_is_not_rebalanced_away(self):
        # Specialist mapped to "codex" must stay on codex, not get sent to antigravity by balance()
        specs = {"sound": "codex"}
        label = {"kind": "sound", "difficulty": "medium"}
        self.assertTrue(routing.is_specialist(label, specialists=specs))
        self.assertEqual(
            routing.route_github_issue(
                {"title": "Add chime", "description": "Sound cue", "labels": ["fx:plan"]},
                label, ("antigravity", "codex", "claude"), {"antigravity": 0, "codex": 2},
                {"antigravity": True, "codex": True, "claude": True},
                specialists=specs,
            ),
            "codex",
        )

    def test_route_github_issue_honors_specialists_and_pool(self):
        lanes = ("opencode", "antigravity", "claude")
        ok = {"opencode": True, "antigravity": True, "claude": True}
        iss = {"title": "Design menu", "description": "Open question.", "labels": ["fx:plan"]}
        self.assertEqual(
            routing.route_github_issue(iss, {"kind": "design", "difficulty": "medium"}, lanes, {}, ok,
                                       specialists={"design": "claude"}),
            "claude",
        )
        code = {"title": "Add helper", "description": "Small helper.", "labels": ["fx:plan"]}
        # Explicit pool=("claude",) restricts to claude even when claude is busier (matches Linear)
        self.assertEqual(
            routing.route_github_issue(code, {"kind": "code", "difficulty": "medium"}, lanes,
                                       {"claude": 5, "antigravity": 0}, ok,
                                       pool=("claude",)),
            "claude",
        )

    def test_env_parsers_handle_json_and_csv_safely(self):
        self.assertEqual(routing.parse_dict_setting('{"claude": 3}'), {"claude": 3})
        self.assertEqual(routing.parse_dict_setting("not-json"), {})
        self.assertEqual(routing.parse_list_setting("agy,claude"), ("antigravity", "claude"))
        self.assertEqual(routing.parse_list_setting(["oc", "cl"]), ("opencode", "claude"))


class PlanGithubAutoRouteTests(unittest.TestCase):
    def test_plan_github_auto_route_picks_shared_lane_when_enabled(self):
        issue = {
            "id": "42",
            "identifier": "DR-42",
            "title": "Design boss audio system",
            "description": "Add boss sound effects and music cue.",
            "labels": ["fx:plan"],
            "state": {"type": "unstarted"},
            "priority": 2,
        }
        swapped, states, descs = [], [], []
        gh_lanes = {
            "opencode": {"job": "oc", "model": "linuxbox/qwen4-35b-a3b"},
            "claude": {"job": "cl", "model": "sonnet"},
            "antigravity": {"job": "agy", "model": "gemini-4-neon"},
        }
        owner_map = {"owner:local": "opencode", "owner:claude": "claude", "owner:agy": "antigravity"}
        lane_owner = {v: k for k, v in owner_map.items()}
        with patch.object(review, "AUTO_ROUTE", True), \
             patch.object(review, "GITHUB_LANES", gh_lanes), \
             patch.object(review, "LANE_FOR_OWNER", owner_map), \
             patch.object(review, "OWNER_FOR_LANE", lane_owner), \
             patch.object(review, "label_for", return_value={"kind": "sound", "difficulty": "medium", "source": "test", "reason": "audio"}), \
             patch.object(review, "lane_ok", return_value=True), \
             patch.object(review, "swap_owner", side_effect=lambda iid, old, new: swapped.append((iid, old, new))), \
             patch.object(review, "set_description", side_effect=lambda iid, d: descs.append((iid, d))), \
             patch.object(review, "set_state", side_effect=lambda iid, s: states.append((iid, s))):
            review.plan_github([issue], {})
        self.assertEqual(swapped, [("42", "", "owner:agy")])
        self.assertEqual(states, [("42", "fx:ready")])
        self.assertIn("owner:agy", issue["labels"])

    def test_plan_github_auto_route_replaces_stale_agent_tag(self):
        issue = {
            "id": "44",
            "identifier": "DR-44",
            "title": "Fix crash",
            "description": "[agent=codex]\n\nFix crash in parser.",
            "labels": ["fx:plan"],
            "state": {"type": "unstarted"},
            "priority": 2,
        }
        swapped, descs = [], []
        gh_lanes = {
            "opencode": {"job": "oc", "model": "linuxbox/qwen4-35b-a3b"},
            "claude": {"job": "cl", "model": "sonnet"},
            "antigravity": {"job": "agy", "model": "gemini-4-neon"},
        }
        owner_map = {"owner:local": "opencode", "owner:claude": "claude", "owner:agy": "antigravity"}
        lane_owner = {v: k for k, v in owner_map.items()}
        with patch.object(review, "AUTO_ROUTE", True), \
             patch.object(review, "GITHUB_LANES", gh_lanes), \
             patch.object(review, "LANE_FOR_OWNER", owner_map), \
             patch.object(review, "OWNER_FOR_LANE", lane_owner), \
             patch.object(review, "label_for", return_value={"kind": "code", "difficulty": "hard", "source": "test", "reason": "hard"}), \
             patch.object(review, "lane_ok", return_value=True), \
             patch.object(review, "swap_owner", side_effect=lambda iid, old, new: swapped.append((iid, old, new))), \
             patch.object(review, "set_description", side_effect=lambda iid, d: descs.append((iid, d))), \
             patch.object(review, "set_state"):
            review.plan_github([issue], {})
        self.assertEqual(swapped, [("44", "", "owner:claude")])
        self.assertTrue(descs and "[agent=claude]" in descs[-1][1] and "[agent=codex]" not in descs[-1][1])

    def test_plan_github_auto_route_does_not_rewrite_quoted_agent_tag_in_body(self):
        issue = {
            "id": "45",
            "identifier": "DR-45",
            "title": "Fix bug",
            "description": "Bug: `[agent=codex]` in a spec must not be rewritten.",
            "labels": ["fx:plan"],
            "state": {"type": "unstarted"},
            "priority": 2,
        }
        descs = []
        gh_lanes = {"opencode": {"job": "oc", "model": "linuxbox/qwen"}, "claude": {"job": "cl", "model": "sonnet"},
                    "antigravity": {"job": "agy", "model": "gemini-4-neon"}}
        owner_map = {"owner:local": "opencode", "owner:claude": "claude", "owner:agy": "antigravity"}
        lane_owner = {v: k for k, v in owner_map.items()}
        with patch.object(review, "AUTO_ROUTE", True), \
             patch.object(review, "GITHUB_LANES", gh_lanes), \
             patch.object(review, "LANE_FOR_OWNER", owner_map), \
             patch.object(review, "OWNER_FOR_LANE", lane_owner), \
             patch.object(review, "label_for", return_value={"kind": "code", "difficulty": "hard", "source": "test", "reason": "hard"}), \
             patch.object(review, "lane_ok", return_value=True), \
             patch.object(review, "swap_owner"), \
             patch.object(review, "set_description", side_effect=lambda iid, d: descs.append((iid, d))), \
             patch.object(review, "set_state"):
            review.plan_github([issue], {})
        # Body prose quoting `[agent=codex]` is preserved untouched
        self.assertTrue(descs and "`[agent=codex]`" in descs[-1][1])

    def test_plan_github_default_auto_route_off_keeps_owner_local(self):
        issue = {
            "id": "43",
            "identifier": "DR-43",
            "title": "Design boss audio system",
            "description": "Add boss sound effects.",
            "labels": ["fx:plan"],
            "state": {"type": "unstarted"},
            "priority": 2,
        }
        swapped = []
        gh_lanes = {
            "opencode": {"job": "oc", "model": "linuxbox/qwen4-35b-a3b"},
            "claude": {"job": "cl", "model": "sonnet"},
            "antigravity": {"job": "agy", "model": "gemini-4-neon"},
        }
        owner_map = {"owner:local": "opencode", "owner:claude": "claude", "owner:agy": "antigravity"}
        with patch.object(review, "AUTO_ROUTE", False), \
             patch.object(review, "GITHUB_LANES", gh_lanes), \
             patch.object(review, "LANE_FOR_OWNER", owner_map), \
             patch.object(review, "swap_owner", side_effect=lambda iid, old, new: swapped.append((iid, old, new))), \
             patch.object(review, "is_local_model", return_value=False), \
             patch.object(review, "set_description"), \
             patch.object(review, "set_state"):
            review.plan_github([issue], {})
        self.assertEqual(swapped, [("43", "", "owner:local")])
