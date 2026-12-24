"""Tracker seam (docs/archive/backends-plan.md step 2): Linear queries unchanged, GitHub tracker on a fake gh."""
import json
import unittest
from unittest import mock

import gh_issues
import review


class LinearSeamTests(unittest.TestCase):
    """With no TRACKER every operation sends the exact query the inline code sent before."""

    def setUp(self):
        self.calls = []
        self.p = [mock.patch.object(review, "TRACKER", None),
                  mock.patch.object(review, "linear", lambda q, v, as_owner=False: self.calls.append((q, v, as_owner)) or
                                    {"issue": {"comments": {"nodes": [{"id": "c"}]}, "state": {"type": "started"}},
                                     "teams": {"nodes": [{"id": "T", "states": {"nodes": [{"id": "TODO"}]}}]},
                                     "projects": {"nodes": [{"id": "P"}]}})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_set_description(self):
        review.set_description("I", "d")
        self.assertEqual(self.calls, [("mutation($id:String!,$d:String!){issueUpdate(id:$id,input:{description:$d}){success}}",
                                       {"id": "I", "d": "d"}, True)])

    def test_set_description_unassign_and_todo_match_old_reroute_query(self):
        review.set_description("I", "d", unassign=True, to_todo=True)
        q, v, owner = self.calls[-1]
        self.assertEqual(q, 'mutation($id:String!,$d:String!){issueUpdate(id:$id,input:{description:$d,delegateId:null,stateId:"TODO"}){success}}')
        self.assertEqual((v, owner), ({"id": "I", "d": "d"}, True))

    def test_delegate_to_factory(self):
        with mock.patch.object(review, "FACTORY_ID", "BOT"):
            review.delegate_to_factory("I", "d")
        self.assertEqual(self.calls[-1][1:], ({"id": "I", "d": "d", "g": "BOT"}, True))
        self.assertIn("delegateId:$g", self.calls[-1][0])

    def test_remove_relation(self):
        review.remove_relation("R")
        self.assertEqual(self.calls, [("mutation($id:String!){issueRelationDelete(id:$id){success}}", {"id": "R"}, True)])

    def test_issue_comments_with_and_without_user(self):
        self.assertEqual(review.issue_comments("I"), [{"id": "c"}])
        self.assertEqual(self.calls[-1][0], "query($id:String!){issue(id:$id){comments(last:50){nodes{id body createdAt}}}}")
        review.issue_comments("I", with_user=True)
        self.assertEqual(self.calls[-1][0], "query($id:String!){issue(id:$id){comments(last:50){nodes{id body createdAt user{name}}}}}")

    def test_issue_state(self):
        self.assertEqual(review.issue_state("PLA-1"), "started")


class FakeGh:
    def __init__(self, issues):
        self.issues = {i["number"]: i for i in issues}
        self.calls = []

    def __call__(self, *args, input=None):
        self.calls.append((args, input))
        a = list(args)
        if a[:2] == ["issue", "list"]:
            return json.dumps(list(self.issues.values()))
        if a[:2] == ["issue", "view"]:
            return json.dumps(self.issues[int(a[2])])
        if a[:2] == ["issue", "create"]:
            return "https://github.com/o/r/issues/77\n"
        if a[:2] == ["issue", "edit"]:
            i = self.issues[int(a[2])]
            names = [lb["name"] for lb in i["labels"]]
            for flag, val in zip(a, a[1:]):
                if flag == "--add-label":
                    names.append(val)
                if flag == "--remove-label":
                    names.remove(val)
            i["labels"] = [{"name": n} for n in names]
            if "--body-file" in a:
                i["body"] = input
        return ""


def raw(n, labels, body="", state="OPEN", comments=()):
    return {"number": n, "title": f"T{n}: x", "body": body, "labels": [{"name": lb} for lb in labels], "state": state,
            "stateReason": None, "createdAt": "2026-12-03T00:00:00Z", "updatedAt": "2026-12-03T00:00:00Z",
            "comments": list(comments)}


class GitHubTrackerTests(unittest.TestCase):
    def tracker(self, *issues):
        self.gh = FakeGh(issues)
        return gh_issues.GitHubTracker("o/r", "DR", bot_id="factory", owner_id="me", gh_run=self.gh)

    def test_state_types(self):
        st = gh_issues.state_type
        self.assertEqual([st(["fx:backlog"]), st(["fx:plan"]), st(["fx:ready"]), st(["fx:review"]), st(["fx:needs-owner"]),
                          st([]), st(["fx:ready"], "CLOSED"), st([], "CLOSED", "NOT_PLANNED")],
                         ["backlog", "unstarted", "unstarted", "started", "started", "backlog", "completed", "canceled"])

    def test_factory_issues_have_the_linear_shape(self):
        t = self.tracker(raw(3, ["fx:building"]), raw(5, ["fx:ready", "priority:2", "m1"], "Depends on: #3, #4"),
                         raw(6, ["fx:backlog"]), raw(7, ["fx:ready", "owner:human"]))
        by = {i["identifier"]: i for i in t.factory_issues()}
        i = by["DR-5"]
        self.assertEqual((i["id"], i["state"], i["delegate"], i["priority"]), ("DR-5", {"type": "unstarted"}, {"id": "factory"}, 2))
        self.assertEqual([(n["issue"]["identifier"], n["issue"]["state"]["type"]) for n in i["inverseRelations"]["nodes"]],
                         [("DR-3", "started"), ("DR-4", "completed")])
        self.assertTrue(review.is_blocked(i))
        self.assertIsNone(by["DR-6"]["delegate"])
        self.assertIsNone(by["DR-7"]["delegate"])

    def test_comment_authors(self):
        t = self.tracker(raw(1, ["fx:review"], comments=[
            {"id": "a", "body": "please fix", "createdAt": "t", "author": {"login": "me"}},
            {"id": "b", "body": "<!-- factory -->\nreview failed", "createdAt": "t", "author": {"login": "me"}}]))
        nodes = t.issue_comments("DR-1")
        self.assertEqual([n["user"]["id"] for n in nodes], ["me", "factory"])

    def test_supervisor_merge_decision_counts_as_owner(self):
        # the supervisor must mark every comment, yet its `merge` decision has to reach handle_owner_comments
        t = self.tracker(raw(1, ["fx:needs-owner"], comments=[
            {"id": "a", "body": "<!-- factory -->\nmerge\n\nonly a minor finding left", "createdAt": "t", "author": {"login": "me"}},
            {"id": "b", "body": "<!-- factory -->\nMerge conflict on main", "createdAt": "t", "author": {"login": "me"}}]))
        nodes = t.issue_comments("DR-1")
        self.assertEqual([n["user"]["id"] for n in nodes], ["me", "factory"])
        self.assertEqual(review.owner_intent(nodes[0]["body"]), "merge")

    def test_comment_adds_factory_mark(self):
        t = self.tracker(raw(1, ["fx:ready"]))
        t.comment("DR-1", "hello")
        self.assertEqual(self.gh.calls[-1][1], "<!-- factory -->\nhello")

    def test_delegate_moves_to_building(self):
        t = self.tracker(raw(1, ["fx:ready", "m0"]))
        t.delegate_to_factory("DR-1", "new body")
        i = self.gh.issues[1]
        self.assertEqual((i["body"], sorted(lb["name"] for lb in i["labels"])), ("new body", ["fx:building", "m0"]))

    def test_set_description_to_todo(self):
        t = self.tracker(raw(1, ["fx:building"]))
        t.set_description("DR-1", "b", to_todo=True)
        self.assertEqual([lb["name"] for lb in self.gh.issues[1]["labels"]], ["fx:ready"])

    def test_remove_relation_edits_depends_line(self):
        t = self.tracker(raw(5, ["fx:ready"], "Goal\nDepends on: #3, #4\n"), raw(3, ["fx:building"]))
        t.remove_relation("DR-5<-#3")
        self.assertEqual(self.gh.issues[5]["body"], "Goal\nDepends on: #4\n")
        self.assertEqual(gh_issues.remove_dependency("a\nDepends on: #4\nb", 4), "a\nb")

    def test_create_and_close(self):
        t = self.tracker(raw(77, ["fx:ready"]))
        self.assertEqual(t.create_issue("t", "d", priority=1), "DR-77")
        create = self.gh.calls[-1][0]
        self.assertIn("priority:1", create)
        self.assertIn("fx:ready", create)
        t.create_issue("followup", "details")
        followup_create = self.gh.calls[-1][0]
        self.assertIn("fx:plan", followup_create)
        self.assertNotIn("fx:ready", followup_create)
        t.close_issue("DR-77", "done")
        self.assertEqual(self.gh.calls[-1][0][:3], ("issue", "close", "77"))
        self.assertEqual([lb["name"] for lb in self.gh.issues[77]["labels"]], ["fx:merged"])

    def test_keys(self):
        t = self.tracker()
        self.assertEqual((t.number("DR-12"), t.number("#12"), t.number(12)), ("12", "12", "12"))
        with self.assertRaises(ValueError):
            t.number("PLA-12")


def fresh_review():
    """A separate copy of review.py: test_review.py replaces review.comment and review.linear with guards."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("review_fresh", review.__file__)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class GitHubRoutingTests(unittest.TestCase):
    def test_review_operations_go_to_the_tracker(self):
        r = fresh_review()
        fake = mock.Mock()
        with mock.patch.object(r, "TRACKER", fake), \
             mock.patch.object(r, "linear", side_effect=AssertionError("no Linear on GitHub projects")):
            r.comment("DR-1", "hi")
            r.set_description("DR-1", "d")
            r.delegate_to_factory("DR-1", "d")
            r.issue("DR-1")
            r.create_issue("t", "d", 2)
            r.close_issue("DR-1", "b")
            r.file_issue("t", "d")
            r.archive_closed({})
            r.update_linear_stats({}, [])
        self.assertEqual([c[0] for c in fake.method_calls],
                         ["comment", "set_description", "delegate_to_factory", "issue", "create_issue", "close_issue", "create_issue"])


if __name__ == "__main__":
    unittest.main()
