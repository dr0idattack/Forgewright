"""ghstatus.py: the :1234/dash Factory tab's data (read-only)."""
import unittest
from unittest import mock

import ghstatus


class IssueGrouping(unittest.TestCase):
    def test_stages_owner_and_gate(self):
        open_ = [{"number": 12, "title": "M0-03", "updatedAt": "t", "labels": [{"name": "fx:building"}, {"name": "owner:claude"}]},
                 {"number": 14, "title": "M0-05", "updatedAt": "t", "labels": [{"name": "fx:needs-owner"}, {"name": "owner:local"}]},
                 {"number": 11, "title": "M0-02", "updatedAt": "t", "labels": [{"name": "fx:backlog"}, {"name": "gate:owner"}]},
                 {"number": 30, "title": "no state", "updatedAt": "t", "labels": []}]
        with mock.patch.object(ghstatus, "gh_json", lambda *a, **k: open_ if "open" in a else []):
            d = ghstatus.issues("o/r")
        self.assertEqual((d["counts"]["fx:building"], d["counts"]["fx:needs-owner"], d["counts"]["fx:backlog"]), (1, 1, 2))
        self.assertEqual(list(d["active"]), ["fx:building", "fx:needs-owner"])
        self.assertEqual(d["active"]["fx:building"][0]["owner"], "claude")

    def test_github_projects_only(self):
        self.assertIn("demogame", ghstatus.projects())

    def test_gh_cache_keeps_last_good_answer(self):
        ghstatus._cache.clear()
        with mock.patch.object(ghstatus, "run", return_value='[1]'):
            self.assertEqual(ghstatus.gh_json("x", ttl=0), [1])
        with mock.patch.object(ghstatus, "run", return_value=""):
            self.assertEqual(ghstatus.gh_json("x", ttl=0), [1])





class StatusExtras(unittest.TestCase):
    def test_reviews_from_log_keeps_latest(self):
        lines = ["12-03 13:28:57 review PR #60 (DR-12): fail by claude", "12-03 13:45:54 review PR #60 (DR-12): pass by claude",
                 "12-03 13:52:44 review PR #61 (DR-15): pass by antigravity"]
        self.assertEqual(ghstatus.reviews_from_log(lines), {"DR-12": "pass by claude", "DR-15": "pass by antigravity"})

    def test_ansi_is_stripped_from_logs(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("\x1b[0m$ \x1b[0mgodot --quit\n[0m\nok\n")
        try:
            self.assertEqual(ghstatus.tail(f.name), ["$ godot --quit", "ok"])
        finally:
            os.unlink(f.name)

    def test_roles_name_every_model(self):
        r = {x["role"]: (x["who"], x["model"]) for x in ghstatus.roles(ghstatus.project_file("demogame"))}
        self.assertEqual(r["Builder (default)"], ("OpenCode", "linuxbox/qwen4-35b-a3b"))
        self.assertEqual(r["Plan review"], ("Claude", "opus"))
        self.assertIn("antigravity", r["PR review (cross-vendor)"][0])

    def test_lanes_reports_extra_concurrent_slots(self):
        st = {
            "oc": None,
            "cl": None,
            "agy": {"pid": 111, "key": "DR-1", "model": "gemini-4-neon", "branch": "antigravity/dr-1", "tree": "/nonexistent", "log": "/nonexistent"},
            "agy_extra": [
                {"pid": 222, "key": "DR-2", "model": "gemini-helium", "branch": "antigravity/dr-2", "tree": "/nonexistent", "log": "/nonexistent"},
            ],
        }
        with mock.patch.object(ghstatus, "alive", return_value=True):
            rows = ghstatus.lanes(st, 1000.0)
        agy_rows = [row for row in rows if row["lane"].startswith("Antigravity")]
        self.assertEqual([(row["lane"], row["issue"], row["model"]) for row in agy_rows], [
            ("Antigravity", "DR-1", "gemini-4-neon"),
            ("Antigravity #2", "DR-2", "gemini-helium"),
        ])


class OwnerActions(unittest.TestCase):
    def fake_gh(self, calls, labels=("fx:needs-owner", "owner:local"), branch="opencode/dr-18", recent=()):
        import json
        def run(args, **k):
            calls.append((args[1:], k.get("input")))
            out = ""
            if args[1:3] == ["issue", "view"] and "labels,title,body" in args:
                out = json.dumps({"labels": [{"name": l} for l in labels], "title": "T", "body": "Card text"})
            elif args[1:3] == ["issue", "view"] and "comments" in args:
                out = json.dumps({"comments": recent})
            elif args[1:3] == ["issue", "view"] and "body" in args:
                out = json.dumps({"body": "Card text"})
            elif args[1:3] == ["issue", "view"] and "labels" in args:
                out = json.dumps({"labels": [{"name": l} for l in labels]})
            elif args[1:3] == ["pr", "view"]:
                out = json.dumps({"headRefName": branch})
            return mock.Mock(returncode=0, stdout=out, stderr="")
        return run

    def test_approve_comments_approved_on_the_issue(self):
        calls = []
        with mock.patch.object(ghstatus.subprocess, "run", self.fake_gh(calls)):
            r = ghstatus.act("demogame", "approve", 18, "sounds fine")
        self.assertTrue(r["ok"])
        self.assertEqual(calls[1][0][:3], ["issue", "comment", "18"])
        self.assertIn("approved: sounds fine", calls[1][0])

    def test_second_approval_within_ten_minutes_is_ignored(self):
        import time
        calls = []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with mock.patch.object(ghstatus.subprocess, "run", self.fake_gh(calls, recent=[{"body": "approved", "createdAt": now}])):
            r = ghstatus.act("demogame", "approve", 18)
        self.assertIn("already approved", r["message"])
        self.assertFalse(any(a[:2] == ["issue", "comment"] for a, _ in calls))

    def test_answer_goes_into_the_body_and_back_to_plan(self):
        calls = []
        with mock.patch.object(ghstatus.subprocess, "run", self.fake_gh(calls)):
            r = ghstatus.act("demogame", "answer", 14, "Use LB as the modifier.")
        self.assertTrue(r["ok"])
        body = next(i for a, i in calls if a[:2] == ["issue", "edit"] and i)
        self.assertIn("## Owner answer", body)
        self.assertIn("Use LB as the modifier.", body)
        edit = next(a for a, i in calls if a[:2] == ["issue", "edit"] and "--add-label" in a)
        self.assertIn("fx:plan", edit)
        self.assertIn("fx:needs-owner", edit)

    def test_answer_releases_human_hold_for_planning(self):
        calls = []
        fake = self.fake_gh(calls, labels=("fx:needs-owner", "owner:human"))
        with mock.patch.object(ghstatus.subprocess, "run", fake):
            self.assertTrue(ghstatus.act("demogame", "answer", 14, "Measured 12 minutes.")["ok"])
        edit = next(a for a, _ in calls if "--add-label" in a)
        pairs = list(zip(edit, edit[1:]))
        self.assertIn(("--add-label", "fx:plan"), pairs)
        self.assertIn(("--add-label", "owner:local"), pairs)
        self.assertIn(("--remove-label", "owner:human"), pairs)

    def test_answer_routes_to_requested_builder_and_model(self):
        calls = []
        fake = self.fake_gh(calls, labels=("fx:needs-owner", "owner:human"))
        with mock.patch.object(ghstatus.subprocess, "run", fake):
            self.assertTrue(ghstatus.act("demogame", "answer", 14, "have antigravity Neon resolve")["ok"])
        body = next(i for a, i in calls if a[:2] == ["issue", "edit"] and i)
        self.assertIn("[model=gemini-4-neon]", body)
        edit = next(a for a, _ in calls if "--add-label" in a)
        pairs = list(zip(edit, edit[1:]))
        self.assertIn(("--add-label", "owner:agy"), pairs)
        self.assertIn(("--remove-label", "owner:human"), pairs)

        calls.clear()
        fake2 = self.fake_gh(calls, labels=("fx:needs-owner", "owner:local"))
        with mock.patch.object(ghstatus.subprocess, "run", fake2):
            self.assertTrue(ghstatus.act("demogame", "answer", 14, "have claude opus fix this")["ok"])
        body2 = next(i for a, i in calls if a[:2] == ["issue", "edit"] and i)
        self.assertIn("[model=opus]", body2)
        edit2 = next(a for a, _ in calls if "--add-label" in a)
        pairs2 = list(zip(edit2, edit2[1:]))
        self.assertIn(("--add-label", "owner:claude"), pairs2)
        self.assertIn(("--remove-label", "owner:local"), pairs2)

    def test_empty_answer_is_refused(self):
        self.assertFalse(ghstatus.act("demogame", "answer", 14, "  ")["ok"])

    def test_reject_closes_pr_and_replans_issue(self):
        calls = []
        with mock.patch.object(ghstatus.subprocess, "run", self.fake_gh(calls, labels=("fx:review",))):
            r = ghstatus.act("demogame", "reject", 65, "too loud")
        self.assertTrue(r["ok"])
        self.assertEqual(calls[1][0][:3], ["pr", "close", "65"])
        body = next(i for a, i in calls if a[:2] == ["issue", "edit"] and i)
        self.assertIn("Owner rejected PR #65", body)
        self.assertIn("too loud", body)

    def test_file_route_only_serves_asset_audio(self):
        self.assertEqual(ghstatus.pr_file("demogame", "x", "../../etc/passwd"), (None, None))
        self.assertEqual(ghstatus.pr_file("demogame", "x;rm", "assets/a.wav"), (None, None))
        self.assertEqual(ghstatus.pr_file("demogame", "x", "tools/gen.py"), (None, None))
        self.assertEqual(ghstatus.pr_file("demogame", "opencode/dr-1", "docs/review/a.png"), (None, None))  # images: main only
        self.assertEqual(ghstatus.pr_file("demogame", "main", "docs/../x.png"), (None, None))

class GateInbox(unittest.TestCase):
    def test_gate_shows_its_body_and_images(self):
        body = "**M0-12** · M0 · Owner: `O`\n\n## Task\nCheck `docs/review/gate.png`.\n\nDepends on: #20"
        rows = [{"number": 21, "title": "Art gate", "url": "u", "comments": [], "labels": [{"name": "gate:owner"}], "body": body}]
        with mock.patch.object(ghstatus, "gh_json", lambda *a, **k: rows if "issue" in a and "fx:needs-owner" in a else []):
            it = ghstatus.inbox("o/r")[0]
        self.assertTrue(it["gate"])
        self.assertEqual(it["images"], ["docs/review/gate.png"])
        self.assertIn("Check", it["why"])
        self.assertNotIn("Depends on", it["why"])
        self.assertNotIn("**M0-12**", it["why"])

    def test_inbox_hides_issue_already_covered_by_needs_owner_pr(self):
        pr_rows = [{"number": 1226, "title": "DR-1165: boost swing SFX", "url": "u-pr",
                    "headRefName": "antigravity/dr-1165",
                    "comments": [{"body": "waits for the owner to listen\n```bash\norigin/antigravity/dr-1165:assets/a.wav\n```"}]}]
        iss_rows = [
            {"number": 1165, "title": "Boost swing SFX", "url": "u-iss", "comments": [],
             "labels": [{"name": "fx:needs-owner"}], "body": ""},
            {"number": 1166, "title": "Unrelated question", "url": "u-iss2", "comments": [],
             "labels": [{"name": "fx:needs-owner"}], "body": ""},
        ]
        def fake_gh(*a, **k):
            if "pr" in a:
                return pr_rows
            return iss_rows if "fx:needs-owner" in a else []
        with mock.patch.object(ghstatus, "gh_json", fake_gh):
            items = ghstatus.inbox("o/r")
        self.assertEqual([(it["kind"], it["number"]) for it in items], [("pr", 1226), ("issue", 1166)])


if __name__ == "__main__":
    unittest.main()
