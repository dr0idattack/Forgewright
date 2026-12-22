"""Backlog promotion and owner gates (owner 2026-12-04: "never stop")."""
import json
import unittest
from unittest import mock

import ghstatus
from test_lanes import gh_issue, load_review


def blocked(i, n=99):
    i["inverseRelations"] = {"nodes": [{"type": "blocks", "issue": {"identifier": f"DR-{n}", "state": {"type": "unstarted"}}}]}
    return i


class PromoteBacklog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def run_it(self, issues):
        moves, notes = [], []
        with mock.patch.object(self.r, "set_state", lambda k, s: moves.append((k, s))), \
             mock.patch.object(self.r, "comment", lambda k, b: notes.append((k, b))):
            out = self.r.promote_backlog(issues)
        return out, moves, notes

    def test_next_milestone_starts_when_nothing_can_move(self):
        issues = [gh_issue(37, ["fx:backlog", "owner:local", "m2"]), gh_issue(38, ["fx:backlog", "owner:local", "m2"]),
                  gh_issue(52, ["fx:backlog", "owner:local", "m3"]), blocked(gh_issue(50, ["fx:plan", "owner:local", "m2"]))]
        out, moves, _ = self.run_it(issues)
        self.assertEqual(moves, [("DR-37", "fx:plan"), ("DR-38", "fx:plan")])
        self.assertEqual(out, ["DR-37", "DR-38"])

    def test_followups_without_milestone_do_not_hold_back_unblocked_backlog(self):
        issues = [gh_issue(136, ["fx:backlog", "owner:local", "m2"]), gh_issue(52, ["fx:backlog", "owner:local", "m3"]),
                  gh_issue(145, ["fx:review", "owner:local"])]
        self.assertEqual(self.run_it(issues)[1], [("DR-136", "fx:plan")])

    def test_next_milestone_waits_while_work_can_move(self):
        issues = [gh_issue(52, ["fx:backlog", "owner:local", "m3"]), gh_issue(40, ["fx:building", "owner:local", "m2"])]
        self.assertEqual(self.run_it(issues)[1], [])

    def test_promote_idle_lanes_feeds_starved_lane_from_next_milestone_when_enabled(self):
        # m6 still has active owner:claude work (#882, #899), while owner:local has zero active m6 work and unblocked m7 cards.
        issues = [
            gh_issue(882, ["fx:building", "owner:claude", "m6"]),
            gh_issue(899, ["fx:ready", "owner:claude", "m6"]),
            gh_issue(856, ["fx:backlog", "owner:local", "m7"]),
            gh_issue(867, ["fx:backlog", "owner:local", "m7"]),
            blocked(gh_issue(862, ["fx:backlog", "owner:local", "m7"])),
            gh_issue(863, ["fx:backlog", "owner:claude", "m7"]),  # claude still busy in m6 -> waits
            gh_issue(900, ["fx:backlog", "owner:local", "m8"]),   # only earliest ready milestone m7 promotes
        ]
        with mock.patch.object(self.r, "PROMOTE_IDLE_LANES", False):
            self.assertEqual(self.run_it(issues)[1], [])
        with mock.patch.object(self.r, "PROMOTE_IDLE_LANES", True):
            out, moves, _ = self.run_it(issues)
        self.assertEqual(moves, [("DR-856", "fx:plan"), ("DR-867", "fx:plan")])
        self.assertEqual(out, ["DR-856", "DR-867"])

    def test_unblocked_backlog_joins_its_milestone_under_way(self):
        issues = [gh_issue(136, ["fx:backlog", "owner:local", "m2"]), blocked(gh_issue(137, ["fx:backlog", "owner:local", "m2"])),
                  gh_issue(52, ["fx:backlog", "owner:local", "m3"]), gh_issue(145, ["fx:building", "owner:local", "m2"])]
        out, moves, _ = self.run_it(issues)
        self.assertEqual(moves, [("DR-136", "fx:plan")])

    def test_gates_and_human_work_stay_out_of_promotion(self):
        issues = [blocked(gh_issue(21, ["fx:backlog", "gate:owner", "m0"])), gh_issue(11, ["fx:backlog", "owner:human", "m0"]),
                  gh_issue(37, ["fx:backlog", "owner:local", "m2"])]
        self.assertEqual(self.run_it(issues)[1], [("DR-37", "fx:plan")])

    def test_ready_gate_goes_to_the_owner_inbox(self):
        out, moves, notes = self.run_it([gh_issue(21, ["fx:backlog", "gate:owner", "m0"]),
                                         gh_issue(40, ["fx:building", "owner:local", "m2"])])
        self.assertEqual(moves, [("DR-21", "fx:needs-owner")])
        self.assertTrue(notes[0][1].startswith("**Question:**"))

    def test_blocked_gate_waits(self):
        self.assertEqual(self.run_it([blocked(gh_issue(21, ["fx:backlog", "gate:owner", "m0"])),
                                      gh_issue(40, ["fx:building", "owner:local", "m2"])])[1], [])

    def test_gate_waits_for_work_carried_over_from_a_dependency(self):
        # demogame #278, 2026-12-08: #335 closed with only a tool option merged; the rebuild moved to #360,
        # "Ravager rebuild, carried over from DR-335", and the owner was told the gate was ready.
        gate = gh_issue(278, ["fx:backlog", "gate:owner", "m5"], "Depends on: #335, #336")
        carried = gh_issue(360, ["fx:ready", "owner:claude"])
        carried["title"] = "Ravager rebuild, carried over from DR-335 (#299 still open)"
        self.assertEqual(self.run_it([gate, carried])[1], [])
        carried["title"] = "Ravager rebuild"
        self.assertEqual(self.run_it([gate, carried])[1], [("DR-278", "fx:needs-owner")])


class GateApproval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def test_owner_approval_closes_a_gate_with_no_pr(self):
        r = self.r
        i = gh_issue(21, ["fx:needs-owner", "gate:owner", "m0"])
        i["delegate"] = None
        i["comments"] = {"nodes": [{"id": "c1", "createdAt": "2026-12-04T12:00:00Z", "user": {"id": r.OWNER_ID}, "body": "approved"}]}
        st = {"done": [], "since": "2026-12-01T00:00:00Z"}
        with mock.patch.object(r, "open_pr_for", lambda k: None), mock.patch.object(r, "close_issue") as close, \
             mock.patch.object(r, "comment") as note:
            r.handle_owner_comments([i], st)
        close.assert_called_once()
        note.assert_not_called()


class GateAnswer(unittest.TestCase):
    def test_notes_on_a_gate_file_a_fix_and_park_the_gate(self):
        calls = []

        def run(args, **k):
            calls.append((args[1:], k.get("input")))
            out = ""
            if args[1:3] == ["issue", "view"]:
                out = json.dumps({"labels": [{"name": l} for l in ("fx:needs-owner", "gate:owner", "m0")],
                                  "title": "M0-12: Art gate", "body": "Check the Dwarf.\n\nDepends on: #20, #22"})
            elif args[1:3] == ["issue", "create"]:
                out = "https://github.com/example-owner/demogame/issues/120\n"
            return mock.Mock(returncode=0, stdout=out, stderr="")
        with mock.patch.object(ghstatus.subprocess, "run", run):
            r = ghstatus.act("demogame", "answer", 21, "Make the beard longer.")
        self.assertTrue(r["ok"], r)
        create = next((a, i) for a, i in calls if a[:2] == ["issue", "create"])
        self.assertIn("fx:plan", create[0])
        self.assertIn("m0", create[0])
        self.assertIn("Make the beard longer.", create[1])
        body = next(i for a, i in calls if a[:2] == ["issue", "edit"] and i)
        self.assertIn("Depends on: #20, #22, #120", body)
        labels = next(a for a, i in calls if a[:2] == ["issue", "edit"] and "--add-label" in a)
        self.assertEqual(labels[labels.index("--add-label") + 1], "fx:backlog")
        self.assertIn("fx:needs-owner", labels)


class OwnerOverridesFailedReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def approve(self, review_state):
        r = self.r
        i = gh_issue(40, ["fx:review", "owner:local", "m2"])
        i["comments"] = {"nodes": [{"id": "c9", "createdAt": "2026-12-04T15:52:43Z", "user": {"id": r.OWNER_ID}, "body": "approved"}]}
        st = {"done": [], "since": "2026-12-01T00:00:00Z"}
        pr = {"number": 111, "headRefName": "opencode/dr-40", "headRefOid": "abc"}
        with mock.patch.object(r, "open_pr_for", lambda k: pr), \
             mock.patch.object(r, "statuses", lambda sha: [{"state": review_state}]), \
             mock.patch.object(r, "merge") as merge, mock.patch.object(r, "comment") as note:
            r.handle_owner_comments([i], st)
        return merge, note, st

    def test_approval_merges_a_pr_whose_review_failed(self):
        merge, note, _ = self.approve("failure")
        merge.assert_called_once()
        self.assertIn("over the failed review", merge.call_args.args[2])

    def queued(self, review_state):
        r = self.r
        st = {"approved": ["DR-40"]}
        pr = {"number": 111, "headRefName": "opencode/dr-40", "headRefOid": "abc"}
        with mock.patch.object(r, "open_pr_for", lambda k: pr), mock.patch.object(r, "issue", lambda k: {"id": k}), \
             mock.patch.object(r, "statuses", lambda sha: [{"state": review_state}]), \
             mock.patch.object(r, "merge", return_value=True) as merge:
            r.merge_owner_approved(st)
        return merge, st

    def test_queued_approval_does_not_merge_a_failed_review(self):
        merge, st = self.queued("failure")
        merge.assert_not_called()
        self.assertEqual(st["approved"], ["DR-40"])

    def test_queued_approval_merges_a_passed_review(self):
        merge, st = self.queued("success")
        merge.assert_called_once()
        self.assertEqual(st["approved"], [])

    def test_approval_while_review_runs_still_waits(self):
        merge, note, st = self.approve("pending")
        merge.assert_not_called()
        self.assertIn("DR-40", st["approved"])


if __name__ == "__main__":
    unittest.main()
