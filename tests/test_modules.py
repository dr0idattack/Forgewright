"""Unit tests for extracted Forgewright modules (leases.py, gate_logic.py)."""
import tempfile
import unittest

import gate_logic
import leases


class LeasesModuleTests(unittest.TestCase):
    def test_claim_and_expire_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(leases.lease_active(tmp, "PLA-7", now=1000))
            self.assertTrue(leases.claim_lease(tmp, "PLA-7", "review", ttl=60, now=1000))
            self.assertTrue(leases.lease_active(tmp, "PLA-7", now=1030))
            self.assertFalse(leases.claim_lease(tmp, "PLA-7", "heal", ttl=60, now=1030))
            self.assertTrue(leases.claim_lease(tmp, "PLA-7", "heal", ttl=60, now=1061))

    def test_sync_agent_tags_replaces_agent_and_model(self):
        desc = "[agent=codex] [model=gpt-6.1-terra]\n\nBody"
        out = leases.sync_agent_tags(desc, "@bot [agent=claude] [model=opus] Retry")
        self.assertIn("[agent=claude]", out)
        self.assertIn("[model=opus]", out)
        self.assertNotIn("codex", out)
        self.assertIsNone(leases.sync_agent_tags(out, "@bot [agent=claude] [model=opus] Same"))


class GateLogicModuleTests(unittest.TestCase):
    def test_gate_superseded_and_testflight_due(self):
        self.assertTrue(gate_logic.gate_superseded({"sha": "a", "started": 900}, "b", 1000, main_red=False))
        self.assertFalse(gate_logic.gate_superseded({"sha": "a", "started": 500}, "b", 1000, main_red=False))
        self.assertTrue(gate_logic.testflight_due({}, "abc", ["App/X.swift"], 20000, cmd="scripts/tf.sh"))
        self.assertFalse(gate_logic.testflight_due({}, "abc", ["docs/a.md"], 20000, cmd="scripts/tf.sh"))

    def test_needs_prebuild_plan(self):
        self.assertTrue(gate_logic.needs_prebuild_plan("Fix bug", "hard", "opus", enabled=True, plan_mark="Step plan"))
        self.assertFalse(gate_logic.needs_prebuild_plan("Fix bug", "easy", "haiku", enabled=True, plan_mark="Step plan"))
        self.assertTrue(gate_logic.needs_prebuild_plan("Fix bug", "easy", "local", is_local=True, enabled=False, plan_mark="Step plan"))
