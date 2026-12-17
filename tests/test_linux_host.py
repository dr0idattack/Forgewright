"""Linux host + GitHub backend upkeep (docs/archive/backends-plan.md step 4). Mac/Linear values stay as they were."""
import os
import unittest
from unittest import mock

import report
import review
from test_lanes import load_review


class MacLinearUnchanged(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual((review.HOST, review.BACKEND), ("mac", "linear"))
        self.assertEqual(review.REVIEWER_POOL, review.REVIEWERS)
        self.assertEqual(review.main_gate_command("/t", "/l", "/d"),
                         "cd /t && SIM_LOCK_PRIORITY=1 timeout 2400 scripts/gate.sh > /l 2>&1; echo $? > /d")

    def test_fallback_reviewer_unchanged(self):
        out = "You hit your usage limit"
        self.assertEqual(review.fallback_reviewer("codex", "claude", out), "antigravity")
        self.assertEqual(review.fallback_reviewer("codex", "claude", out, agy_up=False), "opencode")
        self.assertIsNone(review.fallback_reviewer("codex", "claude", "fine"))

    def test_mac_alarm_sends_no_desktop_notification(self):
        with mock.patch.object(review, "desktop_notify") as note:
            review.alarm({}, "k", "s", "b", send=lambda s, b: None)
        note.assert_not_called()


class NoPopupsInTests(unittest.TestCase):
    def test_tests_cannot_raise_popups(self):
        r = load_review("demogame")
        with mock.patch.object(r.subprocess, "Popen", side_effect=AssertionError("a test raised a real popup")):
            r.alarm({}, "probe-claude", "demogame factory: claude CLI is broken", "exit 0: no reply", send=lambda s, b: None)


class NoPhoneInTests(unittest.TestCase):
    def test_unittest_runs_cannot_push_the_phone(self):
        """2026-12-08: `python -m unittest` skips conftest.py, and two "PR #65 waits for you / b" pushes reached the owner."""
        import subprocess, sys
        code = ("import os; os.environ.pop('FORGEWRIGHT_NO_PHONE', None); import test_lanes; "
                "print(os.environ.get('FORGEWRIGHT_NO_PHONE'))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
        self.assertEqual(out.stdout.strip(), "1", out.stderr[-300:])


class GitHubOnLinux(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def test_settings(self):
        r = self.r
        self.assertEqual((r.HOST, r.GATE_COMMAND, r.REVIEWER_POOL), ("linux", "", ("claude", "antigravity")))

    def test_claude_reviews_both_builders(self):
        r = self.r
        self.assertEqual(r.reviewer_for("opencode", {"claude"}), "claude")
        self.assertEqual(r.reviewer_for("claude", {"claude"}), "claude")  # owner 2026-11-18: same vendor when nothing else is up

    def test_fallback_stays_in_pool(self):
        r = self.r
        self.assertEqual(r.fallback_reviewer("opencode", "claude", "You hit your usage limit"), "antigravity")
        self.assertIsNone(r.fallback_reviewer("opencode", "claude", "You hit your usage limit", agy_up=False))

    def test_alarm_notifies_desktop(self):
        r = self.r
        with mock.patch.object(r, "desktop_notify") as note:
            r.alarm({}, "k", "subject", "body", send=lambda s, b: None)
        note.assert_called_once_with("subject", "body")

    def test_mail_failure_does_not_stop_the_factory(self):
        r = self.r
        with mock.patch.object(r, "deliver", side_effect=FileNotFoundError("~/.cyrus/.env")), \
             mock.patch.object(r, "desktop_notify") as note:
            r.mail("PR #65 needs you", "listen to the sound")
        note.assert_called_once()

    def test_popup_text_and_link(self):
        r = self.r
        subject, body = r.github_owner_mail([{"number": 65, "title": "DR-18: sound", "headRefName": "opencode/dr-18"}],
                                            "This PR adds a sound; listen before it merges.")
        self.assertEqual(subject, "Demo Game: PR #65 waits for you")
        self.assertIn("comment `merge` on the issue", body)
        self.assertNotIn("linear.app", body)
        text, url = r.notify_text(subject, body)
        self.assertEqual(url, "https://github.com/example-owner/demogame/pull/65")
        self.assertTrue(text.startswith("This PR adds a sound"))
        self.assertEqual(r.notify_text("x", "no links")[1], r.DASH_URL)

    def test_same_popup_once_per_six_hours(self):
        r = self.r
        import os
        with mock.patch.object(r.subprocess, "Popen") as pop, mock.patch.dict(os.environ, {"FORGEWRIGHT_NO_POPUPS": ""}), \
             mock.patch.object(r.phone_push, "push") as push:
            r.desktop_notify("Demo Game: PR #65 waits for you", "b")
            r.desktop_notify("Demo Game: PR #65 waits for you", "b")
            r.desktop_notify("Demo Game: PR #66 waits for you", "b")
        self.assertEqual(pop.call_count, 2)
        self.assertIn("-A open=Open", pop.call_args.args[0][2])

    def test_sound_pr_gets_play_command(self):
        r = self.r
        calls = []
        with mock.patch.object(r, "changed_files", lambda pr: ["assets/audio/sfx/test_hit.wav", "tools/gen_audio.py"]), \
             mock.patch.object(r, "sh", lambda *a, **k: calls.append(a)):
            r.listen({"number": 65, "headRefName": "opencode/dr-18"})
        body = calls[-1][calls[-1].index("--body") + 1]
        self.assertIn("origin/opencode/dr-18:assets/audio/sfx/test_hit.wav", body)
        self.assertIn("aplay /tmp/test_hit.wav", body)

    def test_heal_skips_cyrus_care(self):
        r = self.r
        with mock.patch.object(r, "heal_cyrus", side_effect=AssertionError("no Cyrus on GitHub projects")), \
             mock.patch.object(r, "ask_owner_questions") as ask, mock.patch.object(r, "heal_prs") as prs:
            r.heal({}, [], [])
        ask.assert_called_once()
        prs.assert_called_once()

    def test_linear_heal_still_runs_cyrus_care(self):
        with mock.patch.object(review, "heal_cyrus", return_value=(0, set())) as cy, \
             mock.patch.object(review, "heal_prs") as prs:
            review.heal({}, [], [])
        cy.assert_called_once()
        prs.assert_called_once()


class LinuxMail(unittest.TestCase):
    def test_recipient_from_local_settings(self):
        with mock.patch.object(report, "get", lambda k, d="": "me@example.com" if k == "REPORT_EMAIL" else d):
            self.assertEqual(report.recipient(), "me@example.com")

    def test_smtp_password_from_local_settings_on_linux(self):
        with mock.patch.object(report.sys, "platform", "linux"), \
             mock.patch.object(report, "get", lambda k, d="": "app-pass" if k == "FACTORY_SMTP_PASSWORD" else d):
            self.assertEqual(report.smtp_password(), "app-pass")

    def test_no_password_on_linux_raises_so_mail_is_queued(self):
        with mock.patch.object(report.sys, "platform", "linux"), \
             mock.patch.object(report, "smtp_password", lambda: None), \
             mock.patch.object(report.subprocess, "run", side_effect=AssertionError("no osascript on Linux")):
            with self.assertRaises(RuntimeError):
                report.send("me@example.com", "s", "b")


class AgyBuildLane(unittest.TestCase):
    """Demo Game PRD v2 routing: owner:agy builds on Antigravity; local fails twice -> Antigravity -> Claude."""
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def test_lane_and_label(self):
        r = self.r
        self.assertIn("antigravity", r.GITHUB_LANES)
        self.assertEqual(r.github_lane({"labels": ["fx:ready", "owner:agy"]}), "antigravity")
        self.assertIn(r.LANE_MARK, "x " + r.LANE_MARK)
        self.assertEqual((r.LOCAL_ATTEMPTS, r.ESCALATE_TO), (2, "antigravity"))

    def test_mac_and_default_projects_have_no_agy_build_lane(self):
        self.assertFalse(review.AGY_BUILD_LANE)
        self.assertNotIn("owner:agy", review.LANE_FOR_OWNER)

    def _fail(self, fn, *args, desc="[agent=opencode]\n\nspec"):
        r, calls = self.r, []
        with mock.patch.object(r, "issue", lambda k: {"description": desc}), \
             mock.patch.object(r, "set_description", lambda i, d: calls.append(("desc", d))), \
             mock.patch.object(r, "swap_owner", lambda i, a, b: calls.append(("owner", a, b))), \
             mock.patch.object(r, "set_state", lambda i, s: calls.append(("state", s))), \
             mock.patch.object(r, "comment", lambda i, t: calls.append(("comment", t))):
            fn(*args)
        return calls

    def test_second_local_failure_goes_to_antigravity(self):
        st = {"local_attempts": {"DR-9": 2}}
        calls = self._fail(self.r.local_failed, st, "DR-9", "id9", "no commit")
        self.assertIn(("owner", "owner:local", "owner:agy"), calls)
        self.assertIn(("state", "fx:ready"), calls)
        self.assertIn("[agent=antigravity]", next(c[1] for c in calls if c[0] == "desc"))

    def test_first_local_failure_replans(self):
        st = {"local_attempts": {"DR-9": 1}}
        calls = self._fail(self.r.local_failed, st, "DR-9", "id9", "no commit")
        self.assertIn(("state", "fx:plan"), calls)

    def test_antigravity_failure_goes_to_claude(self):
        calls = self._fail(self.r.agy_failed, "DR-9", "id9", "no commit", desc="[agent=antigravity]\n\nspec")
        self.assertIn(("owner", "owner:agy", "owner:claude"), calls)
        self.assertIn("[agent=claude]", next(c[1] for c in calls if c[0] == "desc"))
        self.assertIn(("state", "fx:ready"), calls)

    def test_ready_agy_card_goes_to_claude_while_antigravity_is_out_of_quota(self):
        # demogame #335, Dec 8: the ladder set owner:agy while Antigravity was out for 4 days; the card sat ready
        r = self.r
        issues = [{"identifier": "DR-9", "id": "id9", "labels": ["fx:ready", "owner:agy"], "state": {"type": "unstarted"}},
                  {"identifier": "DR-8", "id": "id8", "labels": ["fx:ready", "owner:local"], "state": {"type": "unstarted"}},
                  {"identifier": "DR-7", "id": "id7", "labels": ["fx:review", "owner:agy"], "state": {"type": "started"}}]
        calls = self._fail(r.agy_out_to_claude, issues, {"agy_down_until": 10_000}, 1000, desc="[agent=antigravity]\n\nspec")
        self.assertEqual([c for c in calls if c[0] == "owner"], [("owner", "owner:agy", "owner:claude")])
        self.assertIn("[agent=claude]", next(c[1] for c in calls if c[0] == "desc"))
        self.assertEqual(issues[0]["labels"], ["fx:ready", "owner:claude"])

    def test_ready_agy_card_waits_out_a_short_or_unknown_outage(self):
        r = self.r
        issues = [{"identifier": "DR-9", "id": "id9", "labels": ["fx:ready", "owner:agy"], "state": {"type": "unstarted"}}]
        self.assertEqual(self._fail(r.agy_out_to_claude, issues, {"agy_down_until": 1600}, 1000), [])
        self.assertEqual(self._fail(r.agy_out_to_claude, issues, {}, 1000), [])

    def test_agy_lane_command_carries_the_lane_mark(self):
        r = self.r
        cmd = r.lane_command("antigravity", "m", r.builder_prompt("DR-9", "spec"))
        self.assertEqual(cmd[0], "agy")
        import re as _re
        self.assertTrue(_re.search(r.GITHUB_LANES["antigravity"]["pgrep"], " ".join(cmd)))


if __name__ == "__main__":
    unittest.main()


class ActiveFix(unittest.TestCase):
    def test_healing_leaves_active_fix_to_builder(self):
        r = load_review("demogame")
        pr = {"headRefOid": "abc"}
        with mock.patch.object(r, "pr_key", return_value="T-1"), \
             mock.patch.object(r, "read_cyrus_log", return_value=""), \
             mock.patch.object(r, "statuses", return_value=[]) as statuses, \
             mock.patch.object(r, "commit_age", return_value=0), \
             mock.patch.object(r, "ready_due", return_value=False):
            r.heal_prs({"cl": {"key": "T-1"}}, [pr], [], set(), 10000)
            statuses.assert_not_called()
            r.heal_prs({}, [pr], [], set(), 10000)
            statuses.assert_called_once_with("abc")
