import calendar
import contextlib
import datetime
import io
import json
import re
import shutil
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import zoneinfo
from review import (prompt, owner_due, owner_mail, OWNER_QUEUE_URL, idle_delegated, rereview_due, reroute_due, to_claude, apply_tokens, builder_for, reviewer_for, issue_key, parse_verdict, needs_review, route_agent,
                    owner_intent, agy_command, rebase_needed, fallback_reviewer, balance,
                    needs_agy_fix, reviewed_recently, hung_tests, is_planning_task, agent_config,
                    tagged_description, TIERS, is_blocked, ready_due, session_running, limit_reset, limit_retry_due,
                    to_codex, desc_model)
from review import with_spec



import review as _review


class NoRealGateTest(unittest.TestCase):
    # 2026-12-19: test_gate_that_gives_up_stops_its_session reached the real Popen after #46 and started the real
    # Riveting gate (Pegforge simulator tests at 100%+ CPU) on each suite run. A test run must never start a gate.
    def test_a_test_run_cannot_start_a_real_gate(self):
        self.assertFalse(_review.MAIN_GATE_DIR.startswith(_review.HOME), _review.MAIN_GATE_DIR)
        self.assertFalse(_review.MAIN_GATE_LOG.startswith(_review.HOME), _review.MAIN_GATE_LOG)
from localcfg import get


def _no_side_effects(*a, **k):
    raise AssertionError("unit tests must not mail, run shell commands or call Linear/GitHub")


_real_sh = _review.sh


def _local_sh(*args, **kw):
    if args and os.path.basename(str(args[0])) in ("gh", "claude", "codex", "agy", "opencode", "git"):
        _no_side_effects()
    return _real_sh(*args, **kw)


_real_linear = _review.linear  # LinearRetry5xxTests calls it with urlopen mocked
_real_mail = _review.mail  # LinuxMailTests calls it with its parts mocked
_review.mail = _review.linear = _review.comment = _no_side_effects
_review.sh = _local_sh
_review.STATE = os.path.join(tempfile.mkdtemp(), "state.json")  # never the live state file


def _model_down(*a, **k):
    raise OSError("model tiers are down in unit tests")


_real_ask_linuxbox = _review.ask_linuxbox
_review.ask_decide = _review.ask_haiku = _review.ask_linuxbox = _model_down  # tests never run the CLI or touch the network

class ReviewRulesTests(unittest.TestCase):
    def test_issue_key_from_branch(self):
        self.assertEqual(issue_key("examplefactory/pla-7-the-teleport"), "PLA-7")
        self.assertIsNone(issue_key("main"))

    def test_builder_from_description(self):
        self.assertEqual(builder_for("\\[agent=codex\\]\n\nArt."), "codex")
        self.assertEqual(builder_for("[agent=opencode] x"), "opencode")
        self.assertEqual(builder_for("No selector."), "claude")

    def test_reviewer_is_other_provider(self):
        # 2026-11-18: Antigravity reviewed every PR, its own builds too, one at a time.
        for b in ("codex", "claude", "antigravity", "opencode"):
            self.assertNotEqual(reviewer_for(b), b)
        self.assertEqual(reviewer_for("antigravity"), "codex")

    def test_reviews_spread_to_the_least_used_reviewer(self):
        self.assertEqual(reviewer_for("opencode", counts={"antigravity": 3, "codex": 1, "claude": 2}), "codex")
        self.assertEqual(reviewer_for("codex", counts={"antigravity": 2, "claude": 2}), "claude")  # tie: order

    def test_review_counts_reset_each_day(self):
        from review import note_review, todays_reviews
        st = {}
        note_review(st, "codex", day="2026-11-18"); note_review(st, "codex", day="2026-11-18")
        self.assertEqual(todays_reviews(st, day="2026-11-18")["codex"], 2)
        self.assertEqual(todays_reviews(st, day="2026-11-19"), {})

    def test_own_vendor_reviews_only_when_nothing_else_is_up(self):
        # Owner 2026-11-18: never the builder's own vendor, except when it would block progress.
        self.assertEqual(reviewer_for("codex", up={"codex"}), "codex")
        self.assertEqual(reviewer_for("codex", up={"codex", "claude"}), "claude")
        self.assertEqual(reviewer_for("opencode", up=set()), "claude")

    def test_same_vendor_claude_review_runs_on_opus(self):
        # Owner 2026-12-09: Sonnet reviewed Sonnet's own builds all day (Codex, Antigravity and Kimi down).
        from review import review_model, TIERS
        self.assertEqual(review_model("claude", "claude"), "opus")
        self.assertEqual(review_model("claude", "codex"), TIERS["claude"]["exec"])

    def test_linuxbox_reviews_sometimes(self):
        # Owner 2026-12-09: "try to get Linuxbox to review sometimes". A few a day, never its own builds.
        from review import linuxbox_may_review, LINUXBOX_REVIEWS_PER_DAY
        self.assertEqual(reviewer_for("claude", up={"claude", "linuxbox"}), "linuxbox")
        self.assertEqual(reviewer_for("opencode", up={"claude", "linuxbox"}), "claude")
        self.assertTrue(linuxbox_may_review("claude", {}))
        self.assertFalse(linuxbox_may_review("opencode", {}))
        self.assertFalse(linuxbox_may_review("claude", {"linuxbox": LINUXBOX_REVIEWS_PER_DAY}))

    def test_parse_verdict_takes_last_json_object(self):
        out = 'thinking...\n{"verdict": "fail", "findings": [{"severity": "major", "text": "x"}]}\n'
        v = parse_verdict(out)
        self.assertEqual(v["verdict"], "fail")
        self.assertEqual(len(v["findings"]), 1)

    def test_minor_findings_alone_do_not_fail_a_pr(self):
        minor = '"findings": [{"severity": "minor", "text": "a stale line in a report"}]'
        met = '{"verdict": "fail", "criteria": [{"text": "a", "met": true}], ' + minor + '}'
        self.assertEqual(parse_verdict(met)["verdict"], "pass")
        unmet = '{"verdict": "fail", "criteria": [{"text": "a", "met": false}], ' + minor + '}'
        self.assertEqual(parse_verdict(unmet)["verdict"], "fail")
        self.assertEqual(parse_verdict('{"verdict": "fail", "findings": []}')["verdict"], "fail")

    def test_both_review_prompts_say_what_a_fail_needs(self):
        import review
        for text in (review.github_prompt("K-1", "spec", 1), prompt("K-1", "spec", 1)):
            self.assertIn(review.VERDICT_RULE, text)

    def test_parse_verdict_ignores_braces_in_echoed_prompt(self):
        out = ('user\nEnd with {"verdict": "pass" or "fail", "findings": [{...}]}\n'
               'codex\n{"verdict": "pass", "findings": []}\ntokens used\n')
        self.assertEqual(parse_verdict(out)["verdict"], "pass")

    def test_unreadable_verdict_fails_closed(self):
        self.assertEqual(parse_verdict("no json here")["verdict"], "error")

    def test_blocker_or_major_forces_fail(self):
        v = parse_verdict('{"verdict": "pass", "findings": [{"severity": "blocker", "text": "x"}]}')
        self.assertEqual(v["verdict"], "fail")

    def test_needs_review_only_ready_cyrus_prs_without_status(self):
        pr = {"isDraft": False, "body": "x <!-- generated-by-cyrus -->"}
        self.assertTrue(needs_review(pr, reviewed=False))
        self.assertFalse(needs_review(pr, reviewed=True))
        self.assertFalse(needs_review({**pr, "isDraft": True}, reviewed=False))
        self.assertFalse(needs_review({"isDraft": False, "body": "human PR", "headRefName": "fix/x"}, reviewed=False))
        # opencode names its own branch after the issue, with no prefix and no Cyrus marker (PR #241, PLA-271)
        self.assertTrue(needs_review({"isDraft": False, "body": "", "headRefName": "pla-271-smile-quote"}, reviewed=False))

    def test_no_review_while_the_builder_session_still_runs(self):
        # PR #466, 2026-11-21: a fix round marked the PR ready and kept running; the review failed and sent the next
        # round, so two sessions edited one worktree. Wait for the builder to exit before reviewing.
        pr = {"isDraft": False, "body": "x <!-- generated-by-cyrus -->", "headRefName": "examplefactory/pla-489-x"}
        self.assertFalse(needs_review(pr, reviewed=False, busy=True))
        self.assertTrue(needs_review(pr, reviewed=False, busy=False))

    def test_needs_review_factory_branch_without_marker(self):
        pr = {"isDraft": False, "body": "opencode PR", "headRefName": "examplefactory/pla-12-quips"}
        self.assertTrue(needs_review(pr, reviewed=False))


class FactoryRulesTests(unittest.TestCase):
    def test_route_art_to_codex(self):
        self.assertEqual(route_agent("need better graphic for the magnet", ""), "codex")
        self.assertEqual(route_agent("Teleport toy looks jenky", "make the sprite steampunk"), "codex")

    def test_route_design_questions_to_claude(self):
        self.assertEqual(route_agent("needs to be a benefit or bonus to fighting an elite", ""), "antigravity")
        self.assertEqual(route_agent("not sure the point of the Hall of Schematics", ""), "antigravity")

    def test_route_claude_model_tag_to_claude(self):
        # PLA-1052: "[model=opus]" with no builder tag was balanced to Antigravity, which cannot run Opus.
        self.assertEqual(route_agent("these builds were overpowered", "\\[model=opus\\]\n\nTune it."), "claude")
        self.assertEqual(route_agent("these builds were overpowered", "[model=sonnet] fix"), "claude")
        self.assertEqual(route_agent("these builds were overpowered", "[model=gpt-6-luna] fix"), "codex")

    def test_route_build_work_to_codex(self):
        self.assertEqual(route_agent("these are too close and the ball gets stuck often", ""), "codex")
        self.assertEqual(route_agent("these builds were overpowered", ""), "codex")

    def test_route_writing_to_opencode(self):
        self.assertEqual(route_agent("some of the hero quips are obvious slop", ""), "opencode")
        self.assertEqual(route_agent("rewrite the boss dialogue", ""), "opencode")

    def test_existing_selector_wins(self):
        self.assertEqual(route_agent("new art", "[agent=claude] plan only"), "claude")

    def test_owner_intent(self):
        self.assertEqual(owner_intent("Approved "), "merge")
        self.assertEqual(owner_intent("lgtm, ship it"), "merge")
        self.assertEqual(owner_intent("option A"), "forward")
        self.assertIsNone(owner_intent("@examplefactory do it"))
        self.assertEqual(owner_intent("@examplefactory Approved "), "merge")  # a mention does not hide an approval

    def test_antigravity_tag_cyrus_cannot_route(self):
        # Cyrus has no Antigravity runner and maps [agent=]/[model=gemini] tags to its broken Gemini runner,
        # so Antigravity issues carry only [builder=antigravity]; owner comments then reach Cyrus's default (Claude).
        from review import tagged_description
        self.assertEqual(tagged_description("antigravity", "fight sounds", ""), "[builder=antigravity]")
        self.assertEqual(builder_for("[builder=antigravity] Make it"), "antigravity")
        self.assertEqual(route_agent("anything", "\\[builder=antigravity\\] Make it"), "antigravity")
        self.assertIsNone(owner_intent("**Adversarial review (claude): FAIL**"))


class AntigravityTests(unittest.TestCase):
    def test_route_audio_and_engine_to_antigravity(self):
        self.assertEqual(route_agent("the oil up sound is gone", ""), "antigravity")
        self.assertEqual(route_agent("physics engine: ball tunnels through rails", ""), "antigravity")

    def test_routing_weak_spots(self):
        # "engine" in a creature name is not sound or physics work.
        self.assertEqual(route_agent("Old Oak Engine slam animation is too slow", ""), "codex")
        # Design words in a build issue do not send it to Claude.
        self.assertEqual(route_agent("Fix reward screen layout", "make the cards fit"), "codex")
        self.assertEqual(route_agent("Twice as many creatures", "write the plan, then paint and add 5"), "codex")
        self.assertEqual(route_agent("Design new reward options for elites", ""), "antigravity")
        # UI words like names, text and lines are not writing work.
        self.assertEqual(route_agent("Hero names overlap in the Collection", ""), "codex")
        self.assertEqual(route_agent("Settings text is too small", ""), "codex")
        self.assertEqual(route_agent("Two lines of rivets overlap", ""), "codex")
        self.assertEqual(route_agent("Add flavor text for relics", ""), "opencode")
        self.assertEqual(route_agent("New voice lines for the King", ""), "opencode")

    def test_antigravity_review_gives_up_after_15_minutes(self):
        # PR #291's review ran 35 min and printed no verdict; reviews normally take 1-5 min.
        import review
        with mock.patch.object(review, "sh", return_value=mock.Mock(stdout="", stderr="")) as sh:
            review.run_reviewer("antigravity", "/tmp", "review it")
        args = sh.call_args[0]
        self.assertEqual(args[args.index("--print-timeout") + 1], "15m")

    def test_local_review_gives_up_after_20_minutes_and_falls_back(self):
        # A local-model review hit the 30-min shell limit, raised, and left the PR pending with no fallback.
        import review
        def hang(*a, **k):
            raise subprocess.TimeoutExpired(a, k.get("timeout"))
        with mock.patch.object(review, "sh", side_effect=hang) as sh:
            out = review.run_reviewer(review.localcfg.BOX, "/tmp", "review it")
        self.assertEqual(sh.call_args[1].get("timeout"), 1200)
        self.assertEqual(fallback_reviewer("claude", review.localcfg.BOX, out), "antigravity")

    def test_agy_command_is_headless_with_model(self):
        cmd = agy_command("gemini-4-argon-high", "do it")
        self.assertEqual(cmd[0], "agy")
        self.assertEqual(cmd[-2:], ["-p", "do it"])
        self.assertIn("--dangerously-skip-permissions", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-argon-high")


class ConflictTests(unittest.TestCase):
    def test_conflicting_pr_asks_once_per_head(self):
        pr = {"mergeable": "CONFLICTING", "headRefOid": "abc"}
        self.assertTrue(rebase_needed(pr, asked=[]))
        self.assertFalse(rebase_needed(pr, asked=["abc"]))
        self.assertFalse(rebase_needed({**pr, "mergeable": "MERGEABLE"}, asked=[]))

    def test_no_conflict_request_while_a_fix_round_is_due_or_running(self):
        pr = {"mergeable": "CONFLICTING", "headRefOid": "abc"}
        self.assertFalse(rebase_needed(pr, asked=[], running=True), "two sessions on one branch clash")


class QuotaTests(unittest.TestCase):
    def test_quota_error_picks_other_provider(self):
        out = "ERROR: You've hit your usage limit. Upgrade to Pro"
        self.assertEqual(fallback_reviewer("antigravity", "codex", out), "claude")
        self.assertEqual(fallback_reviewer("claude", "codex", out), "antigravity")
        self.assertEqual(fallback_reviewer("codex", "claude", "Claude AI usage limit reached"), "antigravity")
        self.assertIsNone(fallback_reviewer("codex", "claude", '{"verdict": "pass"}'))
        agy_out = "error: Individual quota reached. RESOURCE_EXHAUSTED (code 429)"
        self.assertEqual(fallback_reviewer("codex", "antigravity", agy_out), "claude")
        self.assertEqual(fallback_reviewer("antigravity", "antigravity", agy_out), "codex")
        self.assertEqual(fallback_reviewer("claude", "antigravity", agy_out), "codex")

    def test_skips_antigravity_when_out_of_quota(self):
        out = "ERROR: You've hit your usage limit."
        self.assertEqual(fallback_reviewer("opencode", "claude", out, agy_up=False), "codex")

    def test_builder_reviews_as_last_resort(self):
        # Codex out of quota and antigravity down: a Claude-built PR must not stall forever.
        out = "ERROR: You've hit your usage limit."
        self.assertEqual(fallback_reviewer("claude", "codex", out, agy_up=False), "opencode")
        self.assertEqual(fallback_reviewer("claude", "opencode", out, agy_up=False, tried={"codex"}), "claude")
        self.assertEqual(fallback_reviewer("codex", "claude", out, agy_up=False), "opencode")
        self.assertIsNone(fallback_reviewer("claude", "claude", out, agy_up=False, tried={"codex", "opencode"}))

    def test_antigravity_builder_reviews_as_last_resort_and_skips_down_providers(self):
        out = "ERROR: You've hit your usage limit."
        # On Mac/Linear, down codex is skipped when `up` is given -> opencode before self-review.
        self.assertEqual(
            fallback_reviewer("antigravity", "claude", out, agy_up=True, up={"antigravity", "claude"}),
            "opencode",
        )
        # On GitHub (no opencode reviewer), down codex is skipped and antigravity reviews last-resort.
        with mock.patch.object(_review, "BACKEND", "github"):
            self.assertEqual(
                fallback_reviewer("antigravity", "claude", out, agy_up=True, up={"antigravity", "claude"}),
                "antigravity",
            )
            self.assertEqual(
                fallback_reviewer("antigravity", "codex", out, agy_up=True, tried={"claude"}),
                "antigravity",
            )
            self.assertIsNone(
                fallback_reviewer("antigravity", "codex", out, agy_up=False, tried={"claude"}),
            )


class BalanceTests(unittest.TestCase):
    def test_least_busy_agent_gets_codex_work(self):
        # Learned routing cold start: opencode (free), then antigravity (Ultra), then codex.
        self.assertEqual(balance("codex", art=False, codex_ok=True, loads={}), "opencode")
        self.assertEqual(balance("codex", art=False, codex_ok=True, loads={"opencode": 1}), "antigravity")
        self.assertEqual(balance("codex", art=False, codex_ok=True, loads={"opencode": 1, "antigravity": 1}), "codex")
        self.assertEqual(balance("codex", art=False, codex_ok=True, loads={"codex": 2, "antigravity": 1, "opencode": 1}), "opencode")
        self.assertEqual(balance("codex", art=False, codex_ok=True, loads={"codex": 1, "antigravity": 1, "opencode": 1}), "opencode")

    def test_codex_out_of_quota_falls_back_to_opencode_and_claude(self):
        self.assertEqual(balance("codex", art=False, codex_ok=False, loads={}), "opencode")
        self.assertEqual(balance("codex", art=False, codex_ok=False, loads={"opencode": 1}), "antigravity")
        # Antigravity out of quota: never pick it.
        self.assertEqual(balance("codex", art=False, codex_ok=True, loads={"codex": 1, "opencode": 1}, agy_ok=False), "opencode")
        self.assertEqual(balance("codex", art=True, codex_ok=False, loads={}, agy_ok=False), "claude")  # linuxbox paints; Claude may run it

    def test_art_never_goes_to_opencode(self):
        self.assertEqual(balance("codex", art=True, codex_ok=False, loads={"antigravity": 5}, agy_ok=False), "claude")
        self.assertEqual(balance("codex", art=True, codex_ok=True, loads={"codex": 1, "antigravity": 2}), "codex")

    def test_animation_and_pose_issues_count_as_art(self):  # PLA-225 went to opencode
        from review import ART_WORDS
        self.assertTrue(ART_WORDS.search("The defeat of heroes is jenk. They just fall over backwards? They need to take a knee"))
        for text in ("hero animation is stiff", "new idle pose", "the rig wobbles", "walk motion"):
            self.assertTrue(ART_WORDS.search(text), text)

    def test_specialists_unchanged(self):
        for agent in ("claude", "antigravity", "opencode"):
            self.assertEqual(balance(agent, art=True, codex_ok=False, loads={agent: 9}), agent)

    def test_loads_count_open_work_per_agent(self):
        from review import agent_loads
        issues = [{"description": "[agent=codex] a", "state": {"type": "started"}},
                  {"description": "\\[agent=antigravity\\] b", "state": {"type": "backlog"}},
                  {"description": "[agent=antigravity] c", "state": {"type": "completed"}},
                  {"description": "no tag", "state": {"type": "started"}}]
        self.assertEqual(agent_loads(issues), {"codex": 1, "antigravity": 1})


class AgyFixTests(unittest.TestCase):
    def test_uncommitted_agy_work_is_committed_before_cleanup(self):
        # 2026-11-18: an Antigravity fix round on PR #302 edited tests but did not commit;
        # the worktree was removed with --force and the fix was lost.
        import review
        calls = []
        def fake(*a, **k):
            calls.append(a)
            out = " M ApponeTests/StringInflectionTests.swift\n" if a[:2] == ("git", "status") and len(calls) == 1 else ""
            return mock.Mock(stdout=out, stderr="", returncode=0)
        with mock.patch.object(review, "sh", side_effect=fake):
            self.assertTrue(review.commit_leftovers("/tree", "PLA-337"))
        self.assertIn(("git", "add", "-A"), [c[:3] for c in calls])
        self.assertTrue(any(c[:2] == ("git", "commit") for c in calls))

    def test_git_failures_keep_job_and_worktree(self):
        import review
        job = {"tree": "/tree", "key": "PLA-1612", "issue": "id", "pid": 123, "log": "/missing"}
        state = {review.SIDE_LANES["antigravity"]["job"]: job}
        calls = []

        for failure in ("status", "add", "commit", "dirty", "rev-list"):
            with self.subTest(failure=failure):
                calls.clear()
                state[review.SIDE_LANES["antigravity"]["job"]] = job

                def fake(*args, **kwargs):
                    calls.append(args)
                    command = args[1] if args[0] == "git" else ""
                    status_calls = sum(c[:2] == ("git", "status") for c in calls)
                    dirty = command == "status" and failure != "rev-list" and (status_calls == 1 or failure == "dirty")
                    return mock.Mock(stdout=" M file\n" if dirty else "", stderr="",
                                     returncode=1 if command == failure else 0)

                with mock.patch.object(review, "BACKEND", "linear"), mock.patch.object(review, "sh", side_effect=fake), \
                     mock.patch.object(review.subprocess, "run", return_value=mock.Mock(returncode=1)), \
                     mock.patch.object(review, "comment"), mock.patch.object(review, "set_state"), \
                     mock.patch.object(review, "side_auth_hit", return_value=False), \
                     mock.patch.object(review, "side_quota_hit", return_value=False):
                    review.run_side("antigravity", [], state, [])
                self.assertIs(state[review.SIDE_LANES["antigravity"]["job"]], job)
                self.assertFalse(any(args[:3] == ("git", "worktree", "remove") for args in calls))

    def run_finished_job(self, tree, action="create", upload=None):
        """Finish one Antigravity job that has commits; returns (comments, worktree removals)."""
        import review
        job = {"tree": tree, "key": "T-1", "issue": "id", "pid": 123, "log": "/missing", "branch": "b"}
        comments, removed = [], []

        def fake(*args, **kwargs):
            if args[:3] == ("git", "worktree", "remove"):
                removed.append(len(comments))
            return mock.Mock(stdout="1\n" if args[:2] == ("git", "rev-list") else "", stderr="", returncode=0)

        with mock.patch.object(review, "BACKEND", "linear"), mock.patch.object(review, "sh", side_effect=fake), \
             mock.patch.object(review.subprocess, "run", return_value=mock.Mock(returncode=1)), \
             mock.patch.object(review, "commit_leftovers", return_value=False), \
             mock.patch.object(review, "open_pr_for", return_value=None), \
             mock.patch.object(review, "agy_finish_action", return_value=action), \
             mock.patch.object(review, "push_branch", return_value=True), \
             mock.patch.object(review, "issue", return_value={"title": "T", "description": ""}), \
             mock.patch.object(review, "agy_pr_text", return_value=("t", "b")), \
             mock.patch.object(review, "pr_checks", return_value=""), \
             mock.patch.object(review, "set_state"), \
             mock.patch.object(review, "upload", side_effect=upload or (lambda p: "https://up/" + os.path.basename(p))), \
             mock.patch.object(review, "comment", side_effect=lambda i, b: comments.append(b)):
            review.run_side("antigravity", [], {review.SIDE_LANES["antigravity"]["job"]: job}, [])
        return comments, removed

    def clip_tree(self, tmp):
        out = os.path.join(tmp, ".factory", "out")
        os.makedirs(out)
        for name in ("era-one.m4a", "era-two.m4a", "raw.wav"):
            open(os.path.join(out, name), "w").close()
        return tmp

    def test_listening_clips_are_posted_before_the_worktree_goes(self):
        # 2026-12-21: a builder rendered the clips the issue asked for; the worktree was removed and they were lost.
        with tempfile.TemporaryDirectory() as tmp:
            comments, removed = self.run_finished_job(self.clip_tree(tmp))
        self.assertIn("[era-one.m4a](https://up/era-one.m4a)", comments[-1])
        self.assertIn("[era-two.m4a](https://up/era-two.m4a)", comments[-1])
        self.assertIn("Not sent: raw.wav", comments[-1])
        self.assertEqual(removed, [len(comments)])

    def test_failed_clip_upload_is_told_and_the_job_still_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            comments, removed = self.run_finished_job(self.clip_tree(tmp), upload=OSError("down"))
        self.assertIn("Not sent: era-one.m4a, era-two.m4a, raw.wav", comments[-1])
        self.assertEqual(len(removed), 1)

    def test_no_clip_comment_without_clips_or_for_dropped_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse([c for c in self.run_finished_job(tmp)[0] if "Listening clips" in c])
            self.assertFalse([c for c in self.run_finished_job(self.clip_tree(tmp), "drop")[0] if "Listening clips" in c])

    def test_clean_agy_tree_commits_nothing(self):
        import review
        with mock.patch.object(review, "sh", return_value=mock.Mock(stdout="", stderr="", returncode=0)) as sh:
            self.assertFalse(review.commit_leftovers("/tree", "PLA-337"))
        self.assertFalse(any(c[0][:2] == ("git", "commit") for c in sh.call_args_list))

    def test_commit_leftovers_drops_stray_sidecars_without_committing(self):
        import review
        calls = []
        def fake(*a, **k):
            calls.append(a)
            if a[:2] == ("git", "status"):
                return mock.Mock(stdout="?? scripts/unrelated.gd.uid\n?? shaders/other.gdshader.uid\n", stderr="", returncode=0)
            if a[:3] == ("git", "diff", "--name-only"):
                return mock.Mock(stdout="scripts/changed.gd\n", stderr="", returncode=0)
            return mock.Mock(stdout="", stderr="", returncode=0)
        with mock.patch.object(review, "sh", side_effect=fake):
            self.assertFalse(review.commit_leftovers("/tree", "PRJ-10"))
        self.assertIn(("git", "clean", "-f", "--", "scripts/unrelated.gd.uid", "shaders/other.gdshader.uid"), calls)
        self.assertFalse(any(c[:2] == ("git", "commit") for c in calls))

    def test_commit_leftovers_keeps_sidecar_for_changed_source_and_drops_stray(self):
        import review
        calls = []
        def fake(*a, **k):
            calls.append(a)
            if a[:2] == ("git", "status") and sum(c[:2] == ("git", "status") for c in calls) == 1:
                return mock.Mock(stdout=" M scripts/edited.gd\n?? scripts/edited.gd.uid\n?? scripts/committed.gd.uid\n?? scripts/stray.gd.uid\n",
                                 stderr="", returncode=0)
            if a[:3] == ("git", "diff", "--name-only"):
                return mock.Mock(stdout="scripts/committed.gd\n", stderr="", returncode=0)
            return mock.Mock(stdout="", stderr="", returncode=0)
        with mock.patch.object(review, "sh", side_effect=fake):
            self.assertTrue(review.commit_leftovers("/tree", "PRJ-11"))
        self.assertIn(("git", "clean", "-f", "--", "scripts/stray.gd.uid"), calls)
        self.assertTrue(any(c[:2] == ("git", "commit") for c in calls))

    def test_failed_antigravity_draft_needs_fix_once_per_head(self):
        pr = {"isDraft": True, "headRefOid": "abc"}
        self.assertTrue(needs_agy_fix(pr, "failure", "antigravity", fixed=[]))
        self.assertFalse(needs_agy_fix(pr, "failure", "antigravity", fixed=["abc"]))
        self.assertFalse(needs_agy_fix(pr, "failure", "codex", fixed=[]))
        self.assertFalse(needs_agy_fix(pr, "success", "antigravity", fixed=[]))

    def test_fix_rounds_are_limited(self):
        pr = {"isDraft": True, "headRefOid": "abc"}
        self.assertFalse(needs_agy_fix(pr, "failure", "antigravity", fixed=[], fails=3))

    def test_error_status_waits_5_minutes(self):
        # A review with no verdict retries after 5 min, not 30 (owner 2026-11-18: "10 or 15 or faster").
        self.assertTrue(reviewed_recently({"state": "error", "updated_at": "2026-11-09T12:00:00Z"}, now="2026-11-09T12:04:00Z"))
        self.assertFalse(reviewed_recently({"state": "error", "updated_at": "2026-11-09T12:00:00Z"}, now="2026-11-09T12:06:00Z"))
        self.assertTrue(reviewed_recently({"state": "failure", "updated_at": "2026-11-09T12:00:00Z"}, now="2026-11-10T12:00:00Z"))
        self.assertFalse(reviewed_recently(None, now="2026-11-09T12:00:00Z"))


class WatchdogTests(unittest.TestCase):
    def test_watchdog_stops_a_swiftpm_test_whose_run_ended(self):
        # Dec 21: `timeout` stopped `swift test`, but its xctest has a process group of its own and kept 5 cores busy.
        import review
        x = "/Applications/Xcode.app/Contents/Developer/usr/bin/xctest -XCTest JukeCoreTests.LevelDecodeTests/testA"
        ps = f"70794     1 {x}\n 5044  4854 {x}\n  881     1 /usr/sbin/cron\n  882     1 vim xctest -XCTest notes\n"
        ran = []
        with mock.patch.object(review, "sh", lambda *a, **k: ran.append(a) or mock.Mock(
                stdout=ps if a == ("ps", "-axo", "pid=,ppid=,command=") else "")):
            review.watchdog()
        self.assertEqual([a for a in ran if a[0] == "kill"], [("kill", "70794")])

    def test_failed_check_shows_the_lines_that_failed(self):
        # PR #288, Dec 22: the unit tests did not start; the report showed the last 15 lines, all of passed UI tests.
        import review
        out = ("Test Case '-[A b]' failed (0.1 seconds).\n/t/A.swift:3: error: -[A b] : no chain\n"
               + "".join(f"Test Case '-[U t{n}]' passed (1 seconds){'.' * 150}\n" for n in range(40)) + "Testing started\n")
        def text(exit_code):
            r = subprocess.CompletedProcess("c", exit_code, out, "")
            return "\n".join(review.run_check("c", lambda c: r, "/t")[1])
        self.assertIn("no chain", text(65))
        self.assertIn("'-[A b]' failed", text(65))
        self.assertIn("Testing started", text(65))
        self.assertNotIn("no chain", text(0))  # a pass keeps the short tail

    def test_lock_that_gave_up_is_no_turn(self):
        # PR #298, Dec 22: lockf stopped after its own 40 min with exit 75; the builder got a fix round for it.
        import review
        def code(out, exit_code):
            r = subprocess.CompletedProcess("c", exit_code, "", out)
            return review.run_check("c", lambda c: r, "/t")[0]
        wait = "Waiting for the simulator test lock (/tmp/x.lock)...\nlockf: /tmp/x.lock: already locked\n"
        self.assertEqual(code(wait, 75), review.NO_TURN)
        self.assertEqual(code("Test Suite 'A' started at 1\n" + wait, 75), 75)  # tests ran: a real result
        self.assertEqual(code("error: no such module\n", 75), 75)
        self.assertEqual(code(wait, 1), 1)

    def test_missing_xcode_stat_cache_is_no_turn(self):
        # Dec 27: another build pruned DerivedData's SDK stat cache mid-build; the pre-check failed the builder for it.
        import review
        def code(out, exit_code):
            r = subprocess.CompletedProcess("c", exit_code, out, "")
            return review.run_check("c", lambda c: r, "/t")[0]
        lost = ("<unknown>:0: error: stat cache file '/d/SDKStatCaches.noindex/x.sdkstatcache' not found\n"
                "Testing cancelled because the build failed.\n** TEST FAILED **\n")
        self.assertEqual(code(lost, 65), review.NO_TURN)
        self.assertEqual(code("A.swift:3: error: cannot find 'x' in scope\n** TEST FAILED **\n", 65), 65)

    def test_main_gate_limit_leaves_the_lock_wait_out(self):
        # Dec 21: two gates used 36 and 24 min of their limit in line for the Xcode lock; one gave up after 60 min.
        import review
        with mock.patch.object(review, "GATE_COMMAND", "SIM_LOCK_PRIORITY=1 timeout 3300 scripts/gate.sh"):
            self.assertIn("SIM_LOCK_PRIORITY=1 timeout 5700 scripts/gate.sh > /l", review.main_gate_command("/t", "/l", "/d"))
        with mock.patch.object(review, "GATE_COMMAND", "npm test"):
            self.assertIn("&& npm test > /l", review.main_gate_command("/t", "/l", "/d"))
        self.assertGreater(review.GATE_GIVE_UP, 3600 + review.GATE_LOCK_WAIT)  # the gate's own limit ends it first

    def test_hung_xcodebuild_found(self):
        ps = ("  101  31:05 /Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -project Appone.xcodeproj\n"
              "  102  05:00 /Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -project Appone.xcodeproj\n"
              "  103 1-02:00:00 /usr/bin/xcodebuild test -project Appone.xcodeproj\n"
              "  104  40:00 lockf -t 2400 /tmp/appone-sim-test.lock scripts/sim-test.sh\n")
        self.assertEqual(hung_tests(ps, max_minutes=25), [101, 103])


class ModelTierTests(unittest.TestCase):
    def test_codex_art_uses_terra_and_code_uses_luna(self):  # owner, Nov 15
        self.assertEqual(agent_config("codex", "Paint the bear", "", art=True)["model"], "gpt-6.1-terra")
        self.assertEqual(agent_config("codex", "Fix a crash", "")["model"], "gpt-6.1-terra")
        self.assertIn("[model=gpt-6.1-terra]", tagged_description("codex", "Paint the bear", "Paint it.", art=True))

    def test_configured_tiers(self):
        self.assertEqual(TIERS["claude"], {"plan": "opus", "exec": "sonnet", "easy": "haiku", "art": "opus"})  # owner 2026-11-19
        self.assertEqual(TIERS["antigravity"], {
            "plan": ("gemini-4-neon", "medium"),
            "exec": ("gemini-helium", "medium"),  # owner 2026-12-22: Helium for easy/medium exec, Neon for hard/plan
            "art": ("gemini-4-neon", "medium"),
            "easy": ("gemini-helium", "medium"),
            "claude_exec": ("Claude Sonnet 5.5 (Medium)", ""),
            "claude_plan": ("Claude Opus 5.5 (Medium)", ""),
        })
        self.assertEqual(TIERS["codex"], {"plan": "gpt-6.1-terra", "exec": "gpt-6.1-terra", "easy": "gpt-6-luna"})
        self.assertEqual(TIERS["opencode"], {
            "plan": "linuxbox/linuxbox-model",
            "exec": "opencode/muse-ember-1.1-free",  # owner 2026-12-18: Ember or brainiac more than Kimi
            "easy": "linuxbox/linuxbox-model",
            "free": "opencode/deepseek-v4.1-flash-free",  # free fallback (no OpenCode Go sub)
        })

    def test_argon_override_is_replaced_with_the_exec_model(self):  # owner 2026-11-27: never Argon
        cfg = agent_config("antigravity", "Fix audio", "model=gemini-4-argon-high effort=high")
        self.assertEqual(cfg["model"], "gemini-helium")

    def test_is_planning_detection(self):
        self.assertTrue(is_planning_task("Architecture RFC for perk engine", ""))
        self.assertTrue(is_planning_task("Investigate battery drain during simulation", ""))
        self.assertTrue(is_planning_task("Rivet rebalance proposal", "options for progression"))
        self.assertTrue(is_planning_task("New UI ideas", "design only, do not write code"))
        self.assertTrue(is_planning_task("Fix rivet sprite", "tier=plan investigate first"))
        self.assertFalse(is_planning_task("Fix ball sticking in left ramp", "tier=exec"))
        self.assertFalse(is_planning_task("Fix rivet collision mask bug", "restore bitmasks on exit"))
        self.assertFalse(is_planning_task("Add sfx trigger for bumper hit", "play audio on bounce"))

    def test_agent_config_defaults(self):
        claude_plan = agent_config("claude", "Plan out new pinball layout", "")
        self.assertEqual(claude_plan, {"agent": "claude", "tier": "plan", "model": "opus"})
        claude_easy = agent_config("claude", "Fix typo in settings menu", "")
        self.assertEqual(claude_easy, {"agent": "claude", "tier": "easy", "model": "haiku"})
        claude_exec = agent_config("claude", "Fix rivet collision mask bug", "restore bitmasks on exit")
        self.assertEqual(claude_exec, {"agent": "claude", "tier": "exec", "model": "sonnet"})

        agy_plan = agent_config("antigravity", "Investigate physics timestep drift", "")
        self.assertEqual(agy_plan, {
            "agent": "antigravity", "tier": "plan", "model": "gemini-4-neon", "effort": "medium"
        })
        agy_exec = agent_config("antigravity", "Wire up bumper sound effect", "")
        self.assertEqual(agy_exec, {
            "agent": "antigravity", "tier": "exec", "model": "gemini-helium", "effort": "medium"
        })
        self.assertEqual(agent_config("antigravity", "Wire up bumper sound effect", "", difficulty="easy")["model"], "gemini-helium")
        self.assertEqual(agent_config("antigravity", "Wire up bumper sound effect", "", difficulty="medium")["model"], "gemini-helium")
        self.assertEqual(agent_config("antigravity", "Wire up bumper sound effect", "", difficulty="hard")["model"], "gemini-4-neon")
        self.assertEqual(agent_config("antigravity", "Architecture RFC for audio", "", difficulty="medium")["model"], "gemini-4-neon")

        codex_plan = agent_config("codex", "RFC for save file schema migration", "")
        self.assertEqual(codex_plan, {"agent": "codex", "tier": "plan", "model": "gpt-6.1-terra"})
        codex_exec = agent_config("codex", "Add unit test for sap bead burst", "")
        self.assertEqual(codex_exec, {"agent": "codex", "tier": "exec", "model": "gpt-6.1-terra"})

    def test_codex_tiers_terra_plans_luna_builds(self):
        # Owner (Nov 14): never Sol or Astra; Terra 6.1 plans, Luna builds.
        self.assertEqual(agent_config("codex", "Twice as many creatures", "Write the plan doc, then paint and add 5 creatures")["model"], "gpt-6.1-terra")
        self.assertEqual(agent_config("codex", "Rivet rebalance proposal", "options for progression")["model"], "gpt-6.1-terra")
        easy = agent_config("codex", "Fix typo in settings menu", "")
        self.assertEqual((easy["tier"], easy["model"]), ("easy", "gpt-6-luna"))
        self.assertEqual(agent_config("codex", "Fix rivet collision mask bug", "restore bitmasks on exit")["model"], "gpt-6.1-terra")
        self.assertEqual(agent_config("codex", "Anything", "tier=easy")["model"], "gpt-6-luna")

    def test_planned_work_is_easy(self):
        # A factory local plan or an explicit tier=easy means the work is already planned: cheapest builder.
        from review import PLAN_MARK
        self.assertEqual(agent_config("claude", "Fix rivet collision mask bug", f"{PLAN_MARK}\n1. edit X")["model"], "haiku")

    def test_opencode_easy_is_local_qwen_ud(self):
        self.assertEqual(agent_config("opencode", "Fix typo in hero quip", "")["model"], "linuxbox/linuxbox-model")
        self.assertEqual(agent_config("opencode", "Write new boss dialogue lines", "")["model"], "opencode/muse-ember-1.1-free")

    def test_never_astra(self):
        self.assertEqual(agent_config("codex", "Add unit test", "[model=gpt-6-astra]")["model"], "gpt-6.1-terra")
        self.assertEqual(agent_config("codex", "Add unit test", "[model=gpt-6.1-sol]")["model"], "gpt-6.1-terra")

        opencode_plan = agent_config("opencode", "Spec dialogue flow for boss intro", "")
        self.assertEqual(opencode_plan, {"agent": "opencode", "tier": "plan", "model": "linuxbox/linuxbox-model"})
        opencode_exec = agent_config("opencode", "Rewrite dialogue quips for rivet vendor", "")
        self.assertEqual(opencode_exec, {"agent": "opencode", "tier": "exec", "model": "opencode/muse-ember-1.1-free"})

    def test_agent_config_overrides(self):
        cfg = agent_config("antigravity", "Fix audio", "model=gemini-4-neon effort=high")
        self.assertEqual(cfg["model"], "gemini-4-neon")
        self.assertEqual(cfg["effort"], "high")

        cfg_codex = agent_config("codex", "Small tweak", "model=gpt-6.1-terra tier=plan")
        self.assertEqual(cfg_codex["model"], "gpt-6.1-terra")
        self.assertEqual(cfg_codex["tier"], "plan")

    def test_tagged_description(self):
        # Fresh planning issue routed to codex gets both tags
        t1 = tagged_description("codex", "RFC for physics engine rewrite", "Details here")
        self.assertEqual(t1, "[agent=codex] [model=gpt-6.1-terra]\n\nDetails here")

        # Fresh execution issue routed to codex gets exec model
        t2 = tagged_description("codex", "Fix collider bounce", "Details here")
        self.assertEqual(t2, "[agent=codex] [model=gpt-6.1-terra]\n\nDetails here")

        # Existing agent tag only gets model tag added
        t3 = tagged_description("claude", "Plan boss fight", "[agent=claude]\n\nDetails")
        self.assertEqual(t3, "[model=opus]\n\n[agent=claude]\n\nDetails")

        # Existing agent and model tags remain unchanged
        t4 = tagged_description("claude", "Plan boss fight", "[agent=claude] [model=opus]\n\nDetails")
        self.assertEqual(t4, "[agent=claude] [model=opus]\n\nDetails")

    def test_codex_never_keeps_a_claude_model_tag(self):
        """PLA-833 (2026-11-28): an art issue tagged [model=opus] went to Codex as "codex (opus)"; no session started."""
        t = tagged_description("codex", "Creature art", "\\[model=opus\\]\n\nPaint them.", art=True)
        self.assertNotIn("model=opus", t.replace("\\", ""))
        self.assertIn("[model=gpt-6.1-terra]", t)

    def test_opencode_never_keeps_a_claude_model_tag(self):
        """2026-11-28: an issue tagged [model=opus] went to OpenCode; it probed "opus" and mailed a broken-model alarm."""
        t = tagged_description("opencode", "Fix test", "\\[model=opus\\]\n\nFix it.")
        self.assertNotIn("model=opus", t.replace("\\", ""))

    def test_agy_command_effort_flag(self):
        cmd = agy_command("gemini-4-argon-medium", "prompt", effort="high")
        self.assertIn("--effort", cmd)
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
        cmd_def = agy_command("gemini-3.8-flash-medium", "prompt")
        self.assertIn("--effort", cmd_def)
        self.assertEqual(cmd_def[cmd_def.index("--effort") + 1], "medium")




class TokenRefreshTests(unittest.TestCase):
    def test_apply_tokens_replaces_both_tokens_in_the_first_workspace(self):
        cfg = {"linearWorkspaces": {"w1": {"linearToken": "old", "linearRefreshToken": "oldr", "linearWorkspaceName": "x"}}}
        out = apply_tokens(cfg, {"access_token": "new", "refresh_token": "newr"})
        self.assertEqual(out["linearWorkspaces"]["w1"],
                         {"linearToken": "new", "linearRefreshToken": "newr", "linearWorkspaceName": "x"})


class AgyPrTextTests(unittest.TestCase):
    def test_title_from_first_commit_and_body_has_summary(self):
        from review import agy_pr_text
        title, body = agy_pr_text("PLA-42", "When I click a monster in collection …",
                                  ["PLA-42: play creature key sound on collection tap", "fix test"],
                                  "noise\nSummary: tapping a caught creature plays its sound.\nTested: gate.", "gemini-x")
        self.assertEqual(title, "PLA-42: play creature key sound on collection tap")
        self.assertIn("Issue: PLA-42 When I click a monster in collection …", body)
        self.assertIn("tapping a caught creature plays its sound", body)
        self.assertIn("- fix test", body)
        self.assertNotIn("Built by", body, "no agent attribution in PR bodies (AGENTS.md)")

    def test_fix_round_push_rewrites_the_pr_body(self):
        """PR #615: the factory pushed Antigravity's fix but kept the old body, so pr_lint failed it as stale."""
        import review
        calls = []
        def fake_sh(*a, **k):
            calls.append(a)
            return mock.Mock(stdout="PLA-7: fix bees\n", returncode=0)
        with mock.patch.object(review, "sh", side_effect=fake_sh), \
             mock.patch.object(review, "issue", return_value={"title": "Bees"}), \
             mock.patch("builtins.open", mock.mock_open(read_data="GATE PASS at e4987163")):
            review.agy_refresh_pr(615, "PLA-7", "/t", {"log": "/l", "base": "origin/antigravity/pla-7"})
        edit = [c for c in calls if c[:3] == ("gh", "pr", "edit")]
        self.assertTrue(edit, calls)
        self.assertIn("GATE PASS at e4987163", edit[0][edit[0].index("--body") + 1])

    def test_summary_local_file_links_become_repo_paths(self):
        from review import agy_pr_text
        _, body = agy_pr_text("PLA-7", "Bees", ["x"],
                              "Video: [mp4](file:///Users/u/.cyrus/agy-worktrees/PLA-7/docs/pr-evidence/a.mp4) and file:///tmp/x.log", "m")
        self.assertNotIn("file://", body)
        self.assertIn("docs/pr-evidence/a.mp4", body)

    def test_summary_drops_agy_wait_lines_and_stale_not_pushed_claim(self):
        """PR #852: agy status lines and "Not pushed and no PR opened" leaked into the PR body."""
        from review import agy_pr_text
        _, body = agy_pr_text("PLA-1174", "Bat", ["x"],
                              "root agent idle; waiting up to 1h30m0s for 1 background task(s)\n"
                              "Waiting for the red-phase test run (`task-63`) to finish.\n"
                              "Running `pr_lint.py` and checking `git status` (`task-97`).\n"
                              "**What changed:**\n- Added bat sounds.\n"
                              "**What is not done:**\n- Not pushed and no PR opened (left for the factory).\n- gate not run.", "m")
        for junk in ("root agent idle", "task-63", "task-97", "Not pushed"):
            self.assertNotIn(junk, body)
        self.assertIn("- Added bat sounds.", body)
        self.assertIn("- gate not run.", body)

    def test_title_falls_back_to_issue_title(self):
        from review import agy_pr_text
        title, _ = agy_pr_text("PLA-9", "Spinner sound too loud", ["wip"], "", "m")
        self.assertEqual(title, "PLA-9: Spinner sound too loud")

    def test_balance_skips_opencode_when_out_of_quota(self):
        self.assertEqual(balance("codex", art=False, codex_ok=True, loads={"codex": 3}, opencode_ok=False, agy_ok=False), "codex")
        self.assertEqual(balance("codex", art=False, codex_ok=False, loads={"antigravity": 3}, opencode_ok=False, agy_ok=False), "claude")

    def test_open_blocker_holds_issue(self):
        def issue(state):
            return {"inverseRelations": {"nodes": [{"type": "blocks", "issue": {"state": {"type": state}}}]}}
        self.assertTrue(is_blocked(issue("started")))
        self.assertFalse(is_blocked(issue("completed")))
        self.assertFalse(is_blocked({"inverseRelations": {"nodes": [{"type": "related", "issue": {"state": {"type": "started"}}}]}}))
        self.assertFalse(is_blocked({}))



class FixStatusTest(unittest.TestCase):
    def test_head_status_wins(self):
        from review import fix_status
        self.assertEqual(fix_status([{"state": "success"}], "**Adversarial review (x): FAIL**"), "success")

    def test_merge_from_main_keeps_last_failed_review(self):
        from review import fix_status
        self.assertEqual(fix_status([], "**Adversarial review (x): FAIL**\n- a"), "failure")

    def test_pending_mark_keeps_last_failed_review(self):
        """A merge from main pushed while the review ran: the FAIL landed on the old head and the new head holds
        only the factory pending mark, so no fix round started (PR #308, 2026-12-22)."""
        from review import fix_status, PENDING_MARK
        self.assertEqual(fix_status([{"state": "pending", "description": PENDING_MARK}],
                                    "**Adversarial review (x): FAIL**\n- a"), "failure")
        self.assertEqual(fix_status([{"state": "pending", "description": "claude reviewing"}],
                                    "**Adversarial review (x): FAIL**\n- a"), "pending")

    def test_no_status_and_no_review(self):
        from review import fix_status
        self.assertIsNone(fix_status([], ""))


def run(rc, out="", err=""):
    return subprocess.CompletedProcess([], rc, out, err)


class ProbeTest(unittest.TestCase):
    def test_real_reply_is_ok(self):
        from review import probe_result
        self.assertEqual(probe_result(run(0, "ok\n")), (True, None))

    def test_quota_is_down_without_problem(self):
        from review import probe_result
        self.assertEqual(probe_result(run(1, "", "You've hit your usage limit.")), (False, None))

    def test_broken_cli_is_down_with_problem(self):
        from review import probe_result
        ok, problem = probe_result(run(2, "", "error: unknown flag --model"))
        self.assertFalse(ok)
        self.assertIn("unknown flag", problem)

    def test_exit_zero_without_reply_is_a_problem(self):
        from review import probe_result
        ok, problem = probe_result(run(0, ""))
        self.assertFalse(ok)
        self.assertTrue(problem)

    def test_missing_binary_is_a_problem(self):
        from review import probe
        ok, problem = probe(["/no/such/cli", "run"], cwd="/")
        self.assertFalse(ok)
        self.assertIn("No such file", problem)


class AlarmTest(unittest.TestCase):
    def test_alarm_sends_once_per_key(self):
        from review import alarm
        sent, st = [], {}
        alarm(st, "k", "subject", "body", send=lambda s, b: sent.append(s))
        alarm(st, "k", "subject", "body", send=lambda s, b: sent.append(s))
        self.assertEqual(sent, ["subject"])

    def test_alarm_pushes_the_phone_on_the_mac_too(self):  # owner 2026-12-18: a sign-in failure should reach the phone
        from review import alarm
        with mock.patch.object(_review, "HOST", "mac"), mock.patch.object(_review.phone_push, "push") as push:
            alarm({}, "k", "antigravity needs sign-in", "body", send=lambda s, b: None)
        self.assertEqual(push.call_args.args[0], "antigravity needs sign-in")

    def test_stall_after_four_hours_of_no_change(self):
        from review import stalled
        st = {}
        self.assertFalse(stalled(st, "fp1", waiting=True, now=0))
        self.assertFalse(stalled(st, "fp1", waiting=True, now=3 * 3600))
        self.assertTrue(stalled(st, "fp1", waiting=True, now=4 * 3600 + 1))

    def test_change_resets_the_stall_clock(self):
        from review import stalled
        st = {}
        stalled(st, "fp1", waiting=True, now=0)
        self.assertFalse(stalled(st, "fp2", waiting=True, now=5 * 3600))

    def test_stall_mail_says_locked_screen_and_has_no_local_link(self):
        # 2026-12-19: the Redgrain stall mail sent the owner's phone to http://127.0.0.1:3457, and it did not say
        # that merges waited only for an unlocked screen.
        st = {"fp_at": 0, "gui_wait_at": 4 * 3600}
        prs = [{"number": 20, "headRefOid": "a", "isDraft": False}]
        with mock.patch.object(_review, "factory_waiting", return_value=["PR #20"]), \
             mock.patch.object(_review, "statuses", return_value=[]), \
             mock.patch.object(_review.time, "time", return_value=4 * 3600 + 1), \
             mock.patch.object(_review, "alarm") as alarm:
            st["fp"] = json.dumps([[[20, "a", False, None]], [], None, None])
            _review.check_stall(st, prs, [])
        body = alarm.call_args.args[3]
        self.assertNotIn("127.0.0.1", body)
        self.assertIn("unlock", body)

    def test_no_waiting_work_is_not_a_stall(self):
        from review import stalled
        st = {}
        stalled(st, "fp1", waiting=False, now=0)
        self.assertFalse(stalled(st, "fp1", waiting=False, now=9 * 3600))

    def test_linear_down_after_thirty_minutes(self):
        from review import linear_down
        st = {}
        self.assertFalse(linear_down(st, ok=True, now=0))
        self.assertFalse(linear_down(st, ok=False, now=1200))
        self.assertTrue(linear_down(st, ok=False, now=1801))
        self.assertFalse(linear_down(st, ok=True, now=1900))


class WaitingTest(unittest.TestCase):
    def test_factory_pr_waits(self):
        from review import factory_waiting
        self.assertEqual(factory_waiting([{"number": 39, "headRefName": "antigravity/pla-53", "body": ""}], []), ["PR #39"])

    def test_owner_pr_does_not_wait(self):
        from review import factory_waiting
        self.assertEqual(factory_waiting([{"number": 9, "headRefName": "owner/x", "body": ""}], []), [])

    def test_tagged_or_delegated_issue_waits(self):
        from review import factory_waiting
        issues = [{"identifier": "PLA-1", "description": "\\\\[agent=claude\\\\]", "delegate": None, "inverseRelations": {"nodes": []}},
                  {"identifier": "PLA-2", "description": "", "delegate": {"id": "x"}, "inverseRelations": {"nodes": []}},
                  {"identifier": "PLA-3", "description": "owner idea", "delegate": None, "inverseRelations": {"nodes": []}}]
        self.assertEqual(factory_waiting([], issues), ["PLA-1", "PLA-2"])

    def test_issue_whose_pr_waits_for_the_owner_does_not_wait(self):
        # Apptwo PLA-933: its PR #48 has needs-owner, so the issue is the owner's to move.
        # It raised "nothing moved for 4 hours" every 4 hours (2026-11-30).
        from review import factory_waiting
        prs = [{"number": 48, "headRefName": "pla-933-duo-layout", "body": "", "isDraft": True,
                "labels": [{"name": "needs-owner"}]}]
        issues = [{"identifier": "PLA-933", "title": "Duo layout", "description": "[agent=claude]", "delegate": None,
                   "state": {"type": "started"}, "inverseRelations": {"nodes": []}}]
        self.assertEqual(factory_waiting(prs, issues), [])

    def test_duplicate_and_owner_held_issues_do_not_wait(self):
        # A duplicate keeps its delegate, and an "(owner)" issue waits for the owner: neither is factory work,
        # so they must not raise the 4-hour stall alarm.
        from review import factory_waiting
        none = {"nodes": []}
        issues = [{"identifier": "PLA-221", "title": "x", "description": "", "delegate": {"id": "x"},
                   "state": {"type": "duplicate"}, "inverseRelations": none},
                  {"identifier": "PLA-303", "title": "Swap the review build (owner)", "description": "[agent=claude]",
                   "delegate": None, "state": {"type": "unstarted"}, "inverseRelations": none},
                  {"identifier": "PLA-4", "title": "y", "description": "", "delegate": {"id": "x"},
                   "state": {"type": "started"}, "inverseRelations": none}]
        self.assertEqual(factory_waiting([], issues), ["PLA-4"])


class ArchiveTest(unittest.TestCase):
    DAY = 86400

    def iso(self, t):
        import time
        return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))

    def test_archives_issues_closed_over_three_days_ago(self):
        from review import to_archive
        now = 100 * self.DAY
        issues = [{"id": "a", "completedAt": self.iso(now - 4 * self.DAY), "canceledAt": None},
                  {"id": "b", "completedAt": self.iso(now - 2 * self.DAY), "canceledAt": None},
                  {"id": "c", "completedAt": None, "canceledAt": self.iso(now - 5 * self.DAY)},
                  {"id": "d", "completedAt": None, "canceledAt": None}]
        self.assertEqual(to_archive(issues, now), ["a", "c"])

    def test_closed_issues_reads_every_page_and_duplicates(self):
        # The first 100 closed issues were all recent, so old ones were never archived and Linear's
        # Free cap blocked new issues (2026-11-18). Duplicates are their own state type.
        from review import closed_issues
        calls = []
        pages = {None: {"nodes": [{"id": "a"}], "pageInfo": {"hasNextPage": True, "endCursor": "c1"}},
                 "c1": {"nodes": [{"id": "b"}], "pageInfo": {"hasNextPage": False, "endCursor": "c2"}}}
        def fetch(q, v, as_owner=False):
            calls.append(q)
            return {"issues": pages[v["after"]]}
        self.assertEqual([i["id"] for i in closed_issues(fetch)], ["a", "b"])
        self.assertIn('"duplicate"', calls[0])

    def test_archive_runs_at_most_hourly(self):
        from review import archive_due
        st = {}
        self.assertTrue(archive_due(st, now=10000))
        self.assertFalse(archive_due(st, now=10000 + 1800))
        self.assertTrue(archive_due(st, now=10000 + 3601))


class LocalModelTest(unittest.TestCase):
    def test_local_models_are_detected(self):
        from review import is_local_model
        self.assertTrue(is_local_model("linuxbox/linuxbox-qwen-27b-ud"))
        self.assertTrue(is_local_model("lmstudio/qwen/qwen3-coder-30b"))
        self.assertFalse(is_local_model("opencode/tidepool-alpha-free"))
        self.assertFalse(is_local_model(None))

    def test_brief_names_the_model_size_and_holds_the_plan(self):
        from review import with_local_plan
        desc = with_local_plan("Fix it.", "linuxbox/linuxbox-qwen-27b-ud", "1. Edit A.swift line 3.")
        self.assertTrue(desc.startswith("Fix it."))
        self.assertIn("27B", desc)
        self.assertIn("1. Edit A.swift line 3.", desc)
        self.assertIn("stop", desc.lower())
        moe = with_local_plan("Fix it.", "linuxbox/qwen4-35b-a3b", "1. Edit A.")
        self.assertIn("35B parameters with about 3B active", moe)

    def test_brief_has_the_qwen_command_and_count_rules(self):
        # Linuxbox Control 2026-12-08: these rules help Qwen4 (also in linuxbox's opencode AGENTS.md).
        from review import with_local_plan
        desc = with_local_plan("Fix it.", "linuxbox/linuxbox-model", "1. Step.")
        self.assertIn("wait for it to end", desc)
        self.assertIn("wc -l", desc)

    def test_brief_says_poll_a_backgrounded_command(self):
        # PLA-1309/1310 2026-12-09: opencode moved a 600 s `swift test` to the background; Qwen waited for a
        # notification that `opencode run` never sends, and sat idle 60 min until heal killed it.
        from review import with_local_plan
        desc = with_local_plan("Fix it.", "linuxbox/linuxbox-model", "1. Step.")
        self.assertIn("moved to the background", desc)
        self.assertIn("no notification comes", desc)

    def test_plan_is_added_once(self):
        from review import with_local_plan
        once = with_local_plan("Fix it.", "linuxbox/x-27b", "1. Step.")
        self.assertEqual(with_local_plan(once, "linuxbox/x-27b", "2. Other."), once)

    def test_brief_forbids_loosening_tests_and_asks_for_design_pick(self):
        from review import with_local_plan
        desc = with_local_plan("Fix it.", "linuxbox/x-27b", "1. Step.")
        self.assertIn("Never loosen test thresholds", desc)
        self.assertIn("design choice", desc)


class LocalBriefSafetyTest(unittest.TestCase):
    def test_brief_forbids_linear_and_credentials(self):
        from review import with_local_plan
        desc = with_local_plan("Fix it.", "linuxbox/x-27b", "1. Step.")
        self.assertIn("no Linear access", desc)
        self.assertIn("credentials", desc)


class IssueFileTest(unittest.TestCase):
    ISSUE = {"identifier": "PLA-7", "title": "Fix it", "description": "\\[agent=claude\\]\n\nDo the thing.",
             "comments": {"nodes": [
                 {"body": "Second note", "createdAt": "2026-11-11T10:00:00.000Z", "user": {"id": "o"}},
                 {"body": "First note", "createdAt": "2026-11-10T10:00:00.000Z", "user": {"id": "o"}}]}}

    def test_markdown_has_title_description_and_comments_in_order(self):
        from review import issue_markdown
        md = issue_markdown(self.ISSUE)
        self.assertIn("# PLA-7: Fix it", md)
        self.assertIn("Do the thing.", md)
        self.assertLess(md.index("First note"), md.index("Second note"))
        self.assertIn("Do not contact Linear", md)

    def test_writes_into_existing_worktrees_only(self):
        import tempfile
        from review import write_issue_files
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "PLA-7"))
        written = write_issue_files([self.ISSUE, dict(self.ISSUE, identifier="PLA-8")], [root])
        self.assertEqual(written, [os.path.join(root, "PLA-7", ".factory", "ISSUE.md")])
        self.assertIn("Do the thing.", open(written[0]).read())

    def test_linked_uploads_land_in_factory_source(self):
        # A builder has no tracker login: an owner's song linked in the issue left it stuck with no PR.
        import tempfile
        from review import write_issue_files
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "PLA-7"))
        issue = dict(self.ISSUE, description="Use [song-v2.mp3](https://uploads.linear.app/a/b/c) please.",
                     comments={"nodes": [{"body": "Also [../x.wav](https://uploads.linear.app/d/e)",
                                          "createdAt": "2026-11-10T10:00:00.000Z", "user": {"id": "o"}}]})
        fetched = []
        fetch = lambda url: fetched.append(url) or b"audio"
        write_issue_files([issue], [root], fetch=fetch)
        write_issue_files([issue], [root], fetch=fetch)  # a file already there is not fetched again
        src = os.path.join(root, "PLA-7", ".factory", "source")
        self.assertEqual(sorted(os.listdir(src)), ["song-v2.mp3", "x.wav"])
        self.assertEqual(open(os.path.join(src, "song-v2.mp3"), "rb").read(), b"audio")
        self.assertEqual(len(fetched), 2)


class AgyPauseTest(unittest.TestCase):
    def test_no_new_agy_job_while_out_of_quota(self):
        import review
        started = []
        saved = review.agy_ok, review.start_agy
        review.agy_ok = lambda st: False
        review.start_agy = lambda *a, **k: started.append(a)
        try:
            st = {}
            issue = {"identifier": "PLA-1", "id": "x", "title": "fight sounds", "description": "[agent=antigravity]",
                     "delegate": None, "state": {"type": "unstarted"}, "inverseRelations": {"nodes": []}}
            review.run_side("antigravity", [issue], st, [])
        finally:
            review.agy_ok, review.start_agy = saved
        self.assertEqual(started, [])
        self.assertNotIn("PLA-1", st.get("agy_done", []))

    def test_tagged_agy_issue_moves_to_another_builder_while_out_of_quota(self):
        import review
        calls = []
        saved = review.agy_ok, review.codex_ok, review.opencode_ok, review.linear
        review.agy_ok = lambda st: False
        self.addCleanup(setattr, review, "grok_ok", review.grok_ok)
        review.grok_ok = lambda st: False
        review.codex_ok = lambda st: True
        review.opencode_ok = lambda st: True
        review.linear = lambda q, v, **k: calls.append(v) or {}
        try:
            issue = {"identifier": "PLA-2", "id": "y", "title": "add a powerup", "delegate": None,
                     "description": "[agent=antigravity] [model=gemini-3.8-flash-medium] Make it.",
                     "state": {"type": "unstarted"}}
            review.dispatch([issue], {})
        finally:
            review.agy_ok, review.codex_ok, review.opencode_ok, review.linear = saved
        self.assertTrue(calls)
        self.assertNotIn("agent=antigravity", calls[-1]["d"].replace("\\", ""))
        self.assertIn("g", calls[-1])  # delegated to Cyrus, not queued for agy
        self.assertIn("agent=claude", calls[-1]["d"].replace("\\", ""))  # owner: Antigravity work goes to Claude


    def test_low_priority_waits_while_urgent_or_high_work_is_open(self):
        from review import deferred
        low = {"identifier": "PLA-7", "priority": 4, "state": {"type": "unstarted"}}
        busy = {"identifier": "PLA-5", "priority": 4, "state": {"type": "started"}}
        duo = {"identifier": "PLA-8", "priority": 1, "state": {"type": "started"}}
        other = {"identifier": "PLA-9", "priority": 0, "state": {"type": "started"}}
        self.assertTrue(deferred(low, [low, busy, duo]))
        self.assertFalse(deferred(low, [low, other]))  # nothing urgent: low work runs
        self.assertFalse(deferred(duo, [low, duo]))
        self.assertTrue(deferred(low, [low, busy, dict(duo, priority=2)]))

    def test_one_low_priority_issue_trickles_while_urgent_work_is_open(self):
        from review import deferred
        duo = {"identifier": "PLA-8", "priority": 1, "state": {"type": "started"}}
        a = {"identifier": "PLA-7", "priority": 4, "state": {"type": "started"}}
        b = {"identifier": "PLA-6", "priority": 4, "state": {"type": "backlog"}}
        self.assertFalse(deferred(a, [a, b, duo]))  # owner: Opus works Android slowly, one at a time
        self.assertTrue(deferred(b, [a, b, duo]))
        self.assertFalse(deferred(b, [b, duo]))

    def test_a_delegated_low_issue_counts_as_in_progress(self):
        from review import deferred  # 22:13 PLA-520 and 22:16 PLA-488 both went out: Cyrus had not started 520 yet
        duo = {"identifier": "PLA-8", "priority": 1, "state": {"type": "started"}, "delegate": None}
        queued = {"identifier": "PLA-7", "priority": 4, "state": {"type": "backlog"}, "delegate": {"id": "f"}}
        nxt = {"identifier": "PLA-6", "priority": 4, "state": {"type": "backlog"}, "delegate": None}
        self.assertTrue(deferred(nxt, [queued, nxt, duo]))
        self.assertFalse(deferred(queued, [queued, nxt, duo]))  # the one already sent may still be woken

    def test_owner_held_low_issue_does_not_hold_the_trickle(self):
        from review import deferred  # PLA-524 waits for Play Console IDs from the owner; it blocked all Android work
        duo = {"identifier": "PLA-8", "priority": 1, "state": {"type": "started"}, "delegate": None}
        held = {"identifier": "PLA-5", "title": "Play check (owner)", "priority": 4, "state": {"type": "backlog"},
                "delegate": {"id": "f"}}
        nxt = {"identifier": "PLA-6", "priority": 4, "state": {"type": "backlog"}, "delegate": None}
        self.assertFalse(deferred(nxt, [held, nxt, duo]))

    def test_dispatch_lets_a_redelegated_issue_be_woken_again(self):
        import review  # PLA-537/538 were woken once on 11-22; after re-dispatch on 11-23 nothing started them
        saved = review.linear
        review.linear = lambda q, v, **k: {}
        st = {"woken": ["PLA-7"]}
        try:
            issue = {"identifier": "PLA-7", "id": "x", "title": "android thing", "delegate": None,
                     "description": "[agent=claude] [model=sonnet] Do it.", "state": {"type": "backlog"}}
            review.dispatch([issue], st)
        finally:
            review.linear = saved
        self.assertNotIn("PLA-7", st["woken"])

    def test_local_plans_push_the_issue_branch(self):
        from review import PLAN_PUSH_RULE  # PR #520 came from branch android-prompt-card-test; review never saw it
        self.assertIn("git push origin HEAD", PLAN_PUSH_RULE)
        self.assertIn("never invent a branch name", PLAN_PUSH_RULE)

    def test_pr_key_falls_back_to_the_title(self):
        from review import pr_key  # PR #520: branch android-prompt-card-test; review() returned without a key
        self.assertEqual(pr_key({"headRefName": "examplefactory/pla-12-x", "title": "y"}), "PLA-12")
        self.assertEqual(pr_key({"headRefName": "android-prompt-card-test", "title": "PLA-537: Android test"}), "PLA-537")
        self.assertIsNone(pr_key({"headRefName": "main-fix", "title": "Fix it"}))

    def test_pr_with_issue_key_in_title_is_ours(self):
        from review import needs_review  # PR #520: the fix round rewrote the body and dropped the marker
        pr = {"isDraft": False, "headRefName": "android-prompt-card-test", "title": "PLA-537: Android test", "body": "x"}
        self.assertTrue(needs_review(pr, reviewed=False))

    def test_second_fable_issue_runs_on_sonnet(self):
        from review import fable_cap  # owner 2026-11-23: one Fable job at a time, Sonnet after that
        busy = {"identifier": "PLA-1", "description": "[agent=claude] [model=fable] x", "state": {"type": "started"}}
        new = {"identifier": "PLA-2", "description": "[agent=claude] \\[model=fable\\] y", "state": {"type": "backlog"}}
        self.assertIn("[model=sonnet]", fable_cap(new["description"], new, [busy, new]))
        self.assertIn("model=fable", fable_cap(new["description"], new, [new]))
        done = dict(busy, state={"type": "completed"})
        self.assertIn("model=fable", fable_cap(new["description"], new, [done, new]))

    def test_merge_retargets_stacked_prs_to_main_first(self):
        import review, subprocess  # PR #528 closed when #523's branch was deleted on merge
        calls = []
        def fake(*a, **k):
            calls.append(a)
            out = '[{"number": 528}]' if a[:3] == ("gh", "pr", "list") else ""
            return subprocess.CompletedProcess(a, 0, out, "")
        saved = review.sh, review.comment
        review.sh, review.comment = fake, lambda *a, **k: None
        try:
            review.merge(523, "id", "ok", branch="examplefactory/pla-567-x")
        finally:
            review.sh, review.comment = saved
        edit = calls.index(("gh", "pr", "edit", "528", "--repo", review.REPO, "--base", "main"))
        merge = next(n for n, c in enumerate(calls) if c[:3] == ("gh", "pr", "merge"))
        self.assertLess(edit, merge)

    def _merge_calls(self, **kw):
        import review, subprocess
        calls = []
        def fake(*a, **k):
            calls.append(a)
            return subprocess.CompletedProcess(a, 0, "", "")
        saved = review.sh, review.comment, review.close_issue
        review.sh, review.comment, review.close_issue = fake, lambda *a, **k: None, lambda *a, **k: None
        try:
            ok = review.merge(5, "id", "ok", **kw)
        finally:
            review.sh, review.comment, review.close_issue = saved
        return ok, [c for c in calls if c[:3] == ("gh", "pr", "merge")]

    def test_merge_pins_the_reviewed_head(self):
        ok, merges = self._merge_calls(sha="abc123")
        self.assertTrue(ok)
        self.assertIn("--match-head-commit", merges[0])
        self.assertEqual(merges[0][merges[0].index("--match-head-commit") + 1], "abc123")

    def test_merge_without_sha_has_no_pin(self):
        ok, merges = self._merge_calls()
        self.assertNotIn("--match-head-commit", merges[0])

    def test_merge_refuses_an_owner_gated_issue(self):
        ok, merges = self._merge_calls(gated=True)
        self.assertFalse(ok)
        self.assertEqual(merges, [])

    def test_owner_gate_helper_reads_label_lists(self):
        import review
        self.assertTrue(review.owner_gated({"labels": ["gate:owner"]}))
        self.assertFalse(review.owner_gated({"labels": ["fx:backlog"]}))
        self.assertFalse(review.owner_gated({"labels": {"nodes": [{"name": "x"}]}}))

    def test_arbiter_without_breaks_main_is_unreadable(self):
        from review import parse_arbiter
        for text in ('{"decision": "merge", "reason": "r"}', '{"decision": "merge", "reason": "r", "breaks_main": "no"}'):
            self.assertEqual(parse_arbiter(text)["decision"], "owner", text)
        self.assertEqual(parse_arbiter('{"decision": "merge", "reason": "r", "breaks_main": false}')["decision"], "merge")

    def test_dispatch_starts_only_one_low_priority_issue_per_pass(self):
        import review
        calls = []
        saved = review.linear
        review.linear = lambda q, v, **k: calls.append(v) or {}
        try:
            low = lambda k: {"identifier": k, "id": k, "title": "android thing", "delegate": None, "priority": 4,
                             "description": "[agent=claude] [model=opus] Do it.", "state": {"type": "backlog"}}
            duo = {"identifier": "PLA-8", "id": "y", "title": "duo", "delegate": {"id": "d"}, "priority": 1,
                   "description": "", "state": {"type": "started"}}
            review.dispatch([low("PLA-6"), low("PLA-7"), duo], {})
        finally:
            review.linear = saved
        self.assertEqual(sum(1 for c in calls if "g" in c), 1)

    def test_dispatch_counts_each_pick_toward_the_next_ones_load(self):
        # 2026-11-24: PLA-684/685/686 were routed in one pass from the same loads, so all three queued on
        # Antigravity (one job at a time) while OpenCode sat idle.
        import review
        picks = []
        now = time.time()
        st = {"codex_ok": True, "codex_checked": now, "opencode_ok": True, "opencode_checked": now,
              "antigravity_ok": True, "antigravity_checked": now}
        self.addCleanup(setattr, review, "grok_ok", review.grok_ok)
        review.grok_ok = lambda st: False
        saved = review.linear, review.issue_label, review.log_label, review.check_model, review.local_trial, review.with_local_plan
        review.linear = lambda q, v, **k: {}
        review.issue_label = lambda i, st: {"kind": "code", "difficulty": "easy", "reason": "", "source": "decide"}
        review.log_label = lambda i, label, builder: picks.append(builder)
        review.check_model = lambda st, m: True
        review.local_trial = lambda st, agent, *a: agent
        review.with_local_plan = lambda desc, *a, **k: desc
        saved_plan = review.local_plan
        review.local_plan = lambda *a: None
        try:
            issue = lambda k: {"identifier": k, "id": k, "title": "Fix the thing", "delegate": None, "priority": 2,
                               "description": "Fix it.", "state": {"type": "unstarted"}}
            review.dispatch([issue("PLA-1"), issue("PLA-2"), issue("PLA-3")], st)
        finally:
            review.linear, review.issue_label, review.log_label, review.check_model, review.local_trial, review.with_local_plan = saved
            review.local_plan = saved_plan
        self.assertEqual(sorted(picks), ["antigravity", "codex", "opencode"])

    def test_router_difficulty_picks_the_claude_model(self):
        from review import agent_config
        pick = lambda d, desc="Fix the crash.": agent_config("claude", "Duo crash", desc, difficulty=d)["model"]
        self.assertEqual(pick("easy"), "haiku")
        self.assertEqual(pick("medium"), "sonnet")
        self.assertEqual(pick("hard"), "opus")
        self.assertEqual(pick("hard", "Rename one label."), "opus")  # difficulty beats keywords
        self.assertEqual(pick("easy", "[tier=plan] Fix it."), "opus")  # an explicit tier tag still wins
        self.assertEqual(pick("hard", "[model=sonnet] Fix it."), "sonnet")
        self.assertEqual(pick(None, "Rename one label."), "haiku")  # no label: keywords as before

    def test_agent_tagged_issue_gets_its_model_from_difficulty(self):
        import review
        calls = []
        saved = review.linear, review.issue_label
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.issue_label = lambda i, st: {"kind": "code", "difficulty": "hard", "reason": "", "source": "decide"}
        try:
            issue = {"identifier": "PLA-3", "id": "z", "title": "Android flow", "delegate": None,
                     "description": "[agent=claude]\n\nMake the run flow work.", "state": {"type": "unstarted"}}
            review.dispatch([issue], {})
        finally:
            review.linear, review.issue_label = saved
        self.assertIn("model=opus", calls[-1]["d"])

    def test_rescue_skips_deferred_low_priority_work(self):
        import review, tempfile
        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "PLA-7"))
        saved = review.WORKTREES, review.sh, review.comment
        calls = []
        review.WORKTREES = tmp
        review.sh = lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("looked at a held worktree"))
        review.comment = lambda *a, **k: calls.append(a)
        try:
            low = {"identifier": "PLA-7", "id": "x", "priority": 4, "state": {"type": "backlog"}, "description": ""}
            busy = {"identifier": "PLA-5", "id": "z", "priority": 4, "state": {"type": "started"}, "description": ""}
            duo = {"identifier": "PLA-8", "id": "y", "priority": 1, "state": {"type": "started"}, "description": ""}
            review.rescue_stuck({}, [low, busy, duo], set(), 10**10)
        finally:
            review.WORKTREES, review.sh, review.comment = saved
        self.assertEqual(calls, [])

    def test_dispatch_skips_blocked_and_owner_issues(self):
        import review
        calls = []
        saved = review.linear
        review.linear = lambda q, v, **k: calls.append(v) or {}
        open_blocker = {"nodes": [{"type": "blocks", "issue": {"state": {"type": "unstarted"}}}]}
        try:
            review.dispatch([
                {"identifier": "PLA-5", "id": "a", "title": "Balance pass", "delegate": None,
                 "description": "Run it.", "state": {"type": "unstarted"}, "inverseRelations": open_blocker},
                {"identifier": "PLA-6", "id": "b", "title": "Playtest gate (owner)", "delegate": None,
                 "description": "Play it.", "state": {"type": "backlog"}},
            ], {})
        finally:
            review.linear = saved
        self.assertEqual(calls, [])


    def test_dispatch_holds_new_work_while_main_is_red(self):
        """PLA-749/751 (2026-11-26): the main-red fix queued in Cyrus behind 4 new builds dispatched while main was red."""
        import review
        calls = []
        saved = review.linear
        review.linear = lambda q, v, **k: calls.append(v) or {}
        try:
            review.dispatch([{"identifier": "PLA-9", "id": "n", "title": "New feature", "delegate": None, "priority": 0,
                              "description": "[agent=claude] Build it.", "state": {"type": "unstarted"}}],
                            {"main_red": {"sha": "abc", "issue": "PLA-8", "at": 0}})
        finally:
            review.linear = saved
        self.assertEqual(calls, [])


    def test_dispatch_frees_the_slot_of_an_issue_whose_session_ended_with_no_pr(self):
        """PLA-828/839 (2026-11-28): both sessions ended with no PR (nothing to fix; a file it could not read). The
        delegated issues still counted toward MAX_ACTIVE, so no new work started for an hour."""
        import review
        calls = []
        saved = review.linear, review.MAX_ACTIVE
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE = 1
        done = {"identifier": "PLA-828", "id": "a", "title": "Check gate", "delegate": {"id": "f"}, "priority": 0,
                "description": "[agent=claude] Check.", "state": {"type": "started"}}
        new = {"identifier": "PLA-876", "id": "b", "title": "Video", "delegate": None, "priority": 2,
               "description": "[agent=claude] [model=opus] Make it.", "state": {"type": "unstarted"}}
        try:
            review.dispatch([done, dict(new)], {})
            self.assertEqual(calls, [])  # a live delegated issue still holds its slot
            review.dispatch([done, dict(new)], {}, idle={"PLA-828"})
        finally:
            review.linear, review.MAX_ACTIVE = saved
        self.assertEqual([c.get("g") for c in calls if "g" in c], [review.FACTORY_ID])

    def test_idle_keys_are_ended_sessions_with_no_pr_and_no_live_run(self):
        import review
        now = 10_000
        ends = {"PLA-1": (now - 3600, "success"), "PLA-2": (now - 60, "success"), "PLA-3": (now - 3600, "success"),
                "PLA-4": (now - 3600, "success")}
        issues = [{"identifier": k, "delegate": {"id": "f"}, "state": {"type": "started"}} for k in ends]
        got = review.idle_keys(issues, ends, live={"PLA-3"}, pr_keys={"PLA-4"}, now=now)
        self.assertEqual(got, {"PLA-1"})  # PLA-2 just ended, PLA-3 runs again, PLA-4 has a PR

    def test_a_session_waiting_in_the_cyrus_queue_is_not_idle(self):
        """2026-11-28: PLA-833 waited in the Cyrus queue; its last end (04:06) made it "idle", so a second Codex job started."""
        import review
        now = 10_000
        issues = [{"identifier": "PLA-833", "delegate": {"id": "f"}, "state": {"type": "started"}}]
        got = review.idle_keys(issues, {"PLA-833": (now - 9000, "success")}, live=set(), pr_keys=set(), now=now,
                               starts={"PLA-833": now - 3000})
        self.assertEqual(got, set())

    def test_a_session_killed_with_no_end_line_is_idle_after_the_queue_limit(self):
        """2026-11-29: PLA-835 and PLA-841 started at 22:56 and 23:37, then a Cyrus restart killed them with no end
        line. With no end and no process they held two builder slots for 4 h."""
        import review
        now = 100_000
        issues = [{"identifier": k, "delegate": {"id": "f"}, "state": {"type": "started"}} for k in ("PLA-835", "PLA-5")]
        got = review.idle_keys(issues, {}, live=set(), pr_keys=set(), now=now,
                               starts={"PLA-835": now - review.QUEUE_MAX - 1, "PLA-5": now - 600})
        self.assertEqual(got, {"PLA-835"})  # PLA-5 may still wait in the Cyrus queue

    def test_session_starts_reads_the_latest_start_per_issue(self):
        import review
        log = ("2026-11-28T04:02:26.613Z [INFO ] [EdgeWorker] {session=a, issue=PLA-833} Starting agent session for issue PLA-833\n"
               "2026-11-28T20:33:35.184Z [INFO ] [EdgeWorker] {session=b, issue=PLA-833} Starting agent session for issue PLA-833\n")
        self.assertEqual(review.session_starts(log), {"PLA-833": review.log_epoch("2026-11-28T20:33:35")})


    def test_vendor_counts_count_delegated_open_work_by_builder(self):
        import review
        iss = lambda k, d, t="started", g=True: {"identifier": k, "delegate": {"id": "f"} if g else None,
                                                 "description": d, "state": {"type": t}, "title": "x"}
        got = review.vendor_counts([iss("PLA-1", "[agent=claude]"), iss("PLA-2", "[agent=codex]"),
                                    iss("PLA-3", "[agent=codex]", "backlog"), iss("PLA-4", "[agent=claude]", g=False),
                                    iss("PLA-5", "[agent=claude]"), iss("PLA-6", "[builder=antigravity]", "unstarted")],
                                   idle={"PLA-5"})
        self.assertEqual(got, {"claude": 1, "codex": 1, "antigravity": 1})

    def test_dispatch_holds_work_for_a_vendor_at_its_cap(self):
        """Owner 2026-11-28: caps per vendor (Claude 4, Codex 1, Antigravity 1, OpenCode 1) across all projects."""
        import review
        calls = []
        saved = review.linear, review.MAX_ACTIVE, review.VENDOR_CAPS
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE, review.VENDOR_CAPS = None, {"claude": 4, "codex": 1}
        new = lambda k, d: {"identifier": k, "id": k, "title": "Fix it", "delegate": None, "priority": 2,
                            "description": d, "state": {"type": "unstarted"}}
        try:
            review.dispatch([new("PLA-1", "[agent=codex] [model=gpt-6.1-terra] Do."),
                             new("PLA-2", "[agent=claude] [model=sonnet] Do.")],
                            {"codex_ok": True, "codex_checked": time.time()}, others={"codex": 1})
        finally:
            review.linear, review.MAX_ACTIVE, review.VENDOR_CAPS = saved
        self.assertEqual([c["id"] for c in calls if "g" in c], ["PLA-2"])


    def test_urgent_work_starts_even_when_its_vendor_is_at_cap(self):
        """2026-11-28: medium art batches held every Claude slot; urgent PLA-894/895 never started."""
        import review
        calls = []
        saved = review.linear, review.MAX_ACTIVE, review.VENDOR_CAPS
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE, review.VENDOR_CAPS = None, {"claude": 4}
        new = lambda k, p: {"identifier": k, "id": k, "title": "Fix it", "delegate": None, "priority": p,
                            "description": "[agent=claude] [model=sonnet] Do.", "state": {"type": "unstarted"}}
        try:
            review.dispatch([new("PLA-1", 3), new("PLA-2", 1)], {"codex_ok": True, "codex_checked": time.time()},
                            others={"claude": 4})
        finally:
            review.linear, review.MAX_ACTIVE, review.VENDOR_CAPS = saved
        self.assertEqual([c["id"] for c in calls if "g" in c], ["PLA-2"])


    def test_claude_leaves_cyrus_room_for_codex_and_opencode(self):
        """2026-11-28: Claude took all 4 Cyrus slots, so the Codex art job (PLA-833) waited in the Cyrus queue."""
        import review
        caps = {"claude": 4, "codex": 1, "antigravity": 1, "opencode": 1}
        self.assertEqual(review.claude_cap(caps, slots=4), 2)
        self.assertEqual(review.claude_cap(caps, slots=6), 4)
        self.assertEqual(review.claude_cap(caps, slots=3), 1)
        self.assertEqual(review.claude_cap(caps, slots=None), 4)  # config unreadable: the plain cap


    def test_rescue_skips_issue_pulled_back_to_backlog(self):
        """PLA-760 (2026-11-26): the supervisor moved it to Backlog with no delegate; rescue woke it ahead of the queue."""
        import review
        comments = []
        saved = review.comment, review.sh
        review.comment = lambda *a, **k: comments.append(a)
        review.sh = lambda *a, **k: self.fail("rescue must not inspect a pulled-back issue")
        try:
            with mock.patch("os.path.isdir", return_value=True):
                review.rescue_stuck({}, [{"identifier": "PLA-760", "id": "x", "delegate": None, "priority": 4,
                                          "description": "", "state": {"type": "backlog"}}], [], now=10**10)
        finally:
            review.comment, review.sh = saved
        self.assertEqual(comments, [])


    def test_owner_held_issue_does_not_take_an_active_slot(self):
        """PLA-577 (an owner playtest, delegated) held Appone's only slot, so PLA-758 never started (2026-11-26)."""
        import review
        calls = []
        saved_linear, saved_cap = review.linear, review.MAX_ACTIVE
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE = 1
        try:
            review.dispatch([
                {"identifier": "PLA-577", "id": "o", "title": "Duo: owner playtest (owner)", "delegate": {"name": "f"},
                 "priority": 0, "description": "", "state": {"type": "started"}},
                {"identifier": "PLA-758", "id": "n", "title": "New character: mossy mothman", "delegate": None,
                 "priority": 3, "description": "[agent=claude] Paint it.", "state": {"type": "backlog"}},
            ], {})
        finally:
            review.linear, review.MAX_ACTIVE = saved_linear, saved_cap
        self.assertTrue(calls, "the free slot must go to PLA-758")


    def test_red_main_fix_does_not_wait_for_a_slot(self):
        """2026-11-27: PLA-836 (main red) sat 45 min undispatched: both slots were full, so merges stayed paused."""
        import review
        calls = []
        saved_linear, saved_cap = review.linear, review.MAX_ACTIVE
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE = 1
        try:
            review.dispatch([
                {"identifier": "PLA-825", "id": "busy", "title": "Tap enemies", "delegate": {"name": "f"},
                 "priority": 0, "description": "", "state": {"type": "started"}},
                {"identifier": "PLA-836", "id": "red", "title": "Main is red: X", "delegate": None,
                 "priority": 1, "description": "[agent=claude] [model=opus] fix", "state": {"type": "unstarted"}},
            ], {"main_red": {"issue": "PLA-836"}})
        finally:
            review.linear, review.MAX_ACTIVE = saved_linear, saved_cap
        self.assertIn("red", json.dumps(calls), "the red-main fix must start at once")

    def test_parked_backlog_issue_does_not_take_a_slot(self):
        import review
        calls = []
        saved_linear, saved_cap = review.linear, review.MAX_ACTIVE
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE = 1
        try:
            review.dispatch([
                {"identifier": "PLA-839", "id": "parked", "title": "Music", "delegate": {"name": "f"},
                 "priority": 0, "description": "", "state": {"type": "backlog"}},
                {"identifier": "PLA-830", "id": "next", "title": "Zones", "delegate": None,
                 "priority": 0, "description": "[agent=claude] x", "state": {"type": "unstarted"}},
            ], {})
        finally:
            review.linear, review.MAX_ACTIVE = saved_linear, saved_cap
        self.assertIn("next", json.dumps(calls))

    def test_antigravity_queue_does_not_take_a_cyrus_slot(self):
        """2026-11-27: PLA-803 waited in the one-at-a-time Antigravity queue and counted as active, so with
        PLA-760 waiting on the owner, Appone's 2 slots were full and 5 follow-ups never started."""
        import review
        calls = []
        saved_linear, saved_cap = review.linear, review.MAX_ACTIVE
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE = 1
        try:
            review.dispatch([
                {"identifier": "PLA-803", "id": "agy", "title": "Sparkwright powers", "delegate": None,
                 "priority": 3, "description": "[builder=antigravity] x", "state": {"type": "unstarted"}},
                {"identifier": "PLA-804", "id": "next", "title": "Chain Lightning hops", "delegate": None,
                 "priority": 0, "description": "[agent=claude] x", "state": {"type": "unstarted"}},
            ], {"antigravity_ok": True, "antigravity_checked": 10**12})
        finally:
            review.linear, review.MAX_ACTIVE = saved_linear, saved_cap
        self.assertIn("next", json.dumps(calls), "the slot must go to PLA-804")


    def test_new_creature_art_waits_for_owner(self):
        """Owner 2026-11-26: the Steamshoe merged before the owner saw it. New creature pose art needs the owner's OK."""
        import review
        art = [{"path": "Appone/Assets.xcassets/two-ton-steamshoe-pose-idle.imageset/two-ton-steamshoe-pose-idle.heic",
                "changeType": "ADDED"}]
        self.assertFalse(review.auto_merge_ok(art))
        edit = [{"path": "Appone/Assets.xcassets/rust-beetle-pose-idle.imageset/rust-beetle-pose-idle.heic",
                 "changeType": "MODIFIED"}]
        self.assertTrue(review.auto_merge_ok(edit), "a touch-up of an existing pose still merges")


    def test_dispatch_starts_higher_priority_first(self):
        """PLA-761 (Low) was dispatched ahead of the owner's PLA-758 (Medium): Linear returns issues unordered."""
        import review
        calls = []
        saved_linear, saved_cap = review.linear, review.MAX_ACTIVE
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE = 1
        try:
            review.dispatch([
                {"identifier": "PLA-761", "id": "low", "title": "Zone follows creature", "delegate": None,
                 "priority": 4, "description": "[agent=claude] x", "state": {"type": "backlog"}},
                {"identifier": "PLA-770", "id": "none", "title": "Follow-up", "delegate": None,
                 "priority": 0, "description": "[agent=claude] x", "state": {"type": "backlog"}},
                {"identifier": "PLA-758", "id": "med", "title": "New character: mossy mothman", "delegate": None,
                 "priority": 3, "description": "[agent=claude] x", "state": {"type": "backlog"}},
            ], {})
        finally:
            review.linear, review.MAX_ACTIVE = saved_linear, saved_cap
        self.assertIn("med", json.dumps(calls[0]))


    def test_fresh_worktree_is_not_idle(self):
        """PLA-770 (2026-11-26): a new worktree has no changed files and main's last commit is old, so a session
        16 s old was killed as idle 60+ min. The worktree's creation counts as a change."""
        import review, tempfile, time
        out = lambda text: mock.Mock(stdout=text)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(review, "sh", side_effect=lambda *a, **k: out("946684800" if "log" in a else "")):
            open(os.path.join(d, ".git"), "w").close()
            self.assertGreater(review.worktree_newest(d), time.time() - 60)


    def test_agy_fix_round_forbids_history_rewrite(self):
        """PR #593 (2026-11-26): Antigravity ran `git reset --soft` in a fix round, so its push was refused
        and the round sat for 40 minutes. Fix rounds must add commits, never rewrite history."""
        import review
        text = review.agy_fix_text(593, "Fix every blocker.", "Title", "Desc", "Review")
        self.assertIn("PR #593", text)
        self.assertIn("Do not reset, rebase, amend or squash", text)


class ProjectConfigTest(unittest.TestCase):
    # Owner 2026-11-24: the factory builds Appfive too. A second instance runs with FACTORY_* settings.
    def _read(self, env):
        code = ("import review as r; print('|'.join(map(str, [r.PROJECT, r.REPO, r.SOURCE, r.STATE, r.LOCK, "
                "r.MAIN_GATE_DIR, r.MAIN_GATE_LOG, r.MAIN_GATE_DONE, r.PRIMARY, r.MAX_ACTIVE])))")
        out = subprocess.run([sys.executable, "-c", code], env={**os.environ, **env}, capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip().split("|")

    def test_default_is_appone(self):
        v = self._read({})
        f = os.path.expanduser("~/.cyrus/factory/")
        self.assertEqual(v, ["Appone", get("FACTORY_REPO", "owner/repo"), os.path.expanduser("~/.cyrus/repos/appone"),
                             f + "state.json", f + "review.lock", f + "main-gate", f + "main-gate.log",
                             f + "main-gate.done", "True", "None"])

    def test_appfive_instance(self):
        v = self._read({"FACTORY_PROJECT": "Appfive", "FACTORY_REPO": "owner/other",
                        "FACTORY_SOURCE": "/tmp/src", "FACTORY_SECONDARY": "1"})
        f = os.path.expanduser("~/.cyrus/factory/")
        self.assertEqual(v, ["Appfive", "owner/other", "/tmp/src", f + "state-appfive.json",
                             f + "review-appfive.lock", f + "main-gate-appfive", f + "main-gate-appfive.log",
                             f + "main-gate-appfive.done", "False", "None"])

    def test_max_active_setting(self):
        self.assertEqual(self._read({"FACTORY_MAX_ACTIVE": "1"})[-1], "1")

    def test_dispatch_skips_parent_issues(self):
        # Appfive milestones (M0-M8) are parent issues; only their child tasks are built.
        import review
        calls = []
        saved = review.linear
        review.linear = lambda q, v, **k: calls.append(v) or {}
        try:
            review.dispatch([{"identifier": "PLA-597", "id": "m", "title": "M2 — Shell + lid button + Radio", "delegate": None,
                              "priority": 0, "description": "[agent=claude] Milestone.", "state": {"type": "backlog"},
                              "children": {"nodes": [{"id": "c"}]}}], {})
        finally:
            review.linear = saved
        self.assertEqual(calls, [])

    def test_parent_with_only_finished_children_still_counts_as_a_parent(self):
        """PLA-696 (M2F epic) was queued as a build once its last child closed: the query kept only open children."""
        import review
        seen = []
        saved = review.linear
        review.linear = lambda q, v, **k: seen.append(q) or {"issues": {"nodes": []}}
        try:
            review.factory_issues({})
        finally:
            review.linear = saved
        children = re.search(r"children\(([^)]*)\)", seen[0]).group(1)
        self.assertNotIn("state", children)

    def test_dispatch_holds_new_work_at_the_active_cap(self):
        import review
        calls = []
        saved = review.linear, review.MAX_ACTIVE
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.MAX_ACTIVE = 1
        try:
            busy = {"identifier": "PLA-1", "id": "a", "title": "Fix", "delegate": {"id": "d"}, "priority": 3,
                    "description": "[agent=claude] Fix it.", "state": {"type": "started"}}
            new = {"identifier": "PLA-2", "id": "b", "title": "Fix", "delegate": None, "priority": 3,
                   "description": "[agent=claude] Fix it.", "state": {"type": "unstarted"}}
            review.dispatch([busy, new], {})
        finally:
            review.linear, review.MAX_ACTIVE = saved
        self.assertEqual(calls, [])


class AgyShareTest(unittest.TestCase):
    # The Appone and Appfive instances share one Antigravity: one job at a time across both.
    def test_other_instance_job_counts(self):
        from review import agy_elsewhere
        self.assertTrue(agy_elsewhere("123\n456\n", own=123))
        self.assertFalse(agy_elsewhere("123\n", own=123))
        self.assertFalse(agy_elsewhere("", own=None))
        self.assertTrue(agy_elsewhere("77\n", own=None))


class PromptTest(unittest.TestCase):
    def test_prompt_carries_pr_body_so_offline_reviewers_see_it(self):
        text = prompt("PLA-1", "", 5, body="Acceptance: Victory plays at the end.")
        self.assertIn("Acceptance: Victory plays at the end.", text)
        self.assertIn("cannot reach GitHub", text)

    def test_reviewers_and_arbiter_do_not_see_full_gate_items(self):
        # 2026-12-18 Redgrain PR #9: three reviews failed on "Full `scripts/gate.sh` passes"; the main gate runs it.
        import review
        desc = "## Acceptance\n\n* Storms are seeded.\n* Full `scripts/gate.sh` passes.\n"
        for text in (prompt("PLA-1", desc, 5), review.arbiter_prompt("PLA-1", desc, 5, ["**Adversarial review**"])):
            self.assertIn("Storms are seeded.", text)
            self.assertNotIn("Full `scripts/gate.sh` passes", text)


class HealTest(unittest.TestCase):
    """Stuck cases the factory fixes itself instead of mailing the owner."""

    def blocked(self, ident, done):
        return {"identifier": ident, "inverseRelations": {"nodes": [
            {"type": "blocks", "issue": {"state": {"type": "completed" if done else "started"}}}]}}

    def waiting(self, ident, done, state="unstarted", delegate=True, updated="2026-11-13T10:00:00.000Z"):
        return dict(self.blocked(ident, done), state={"type": state}, delegate={"id": "f"} if delegate else None,
                    updatedAt=updated)

    def test_an_issue_nudged_this_pass_counts_as_running(self):
        import review
        kicked = set()
        review.note_kick("uuid-102", "@examplefactory The OpenCode run stopped with an error, so it starts again.", kicked)
        review.note_kick("uuid-85", "Antigravity started on PLA-85.", kicked)  # no @mention: starts nothing
        issues = [{"id": "uuid-102", "identifier": "PLA-102"}, {"id": "uuid-85", "identifier": "PLA-85"}]
        self.assertEqual(review.kicked_keys(issues, kicked), {"PLA-102"})

    def test_freshly_delegated_issue_is_not_woken_while_cyrus_starts_it(self):
        st, now = {}, datetime.datetime(2026, 11, 13, 16, 46, tzinfo=datetime.timezone.utc).timestamp()
        fresh = self.waiting("PLA-100", True, updated="2026-11-13T16:45:00.000Z")
        self.assertEqual(idle_delegated([fresh], set(), st, now), [])
        self.assertEqual(idle_delegated([fresh], set(), st, now + 600), ["PLA-100"])

    def test_issue_put_back_in_the_queue_after_its_wake_is_woken_again(self):
        st, t0 = {}, datetime.datetime(2026, 11, 13, 12, 0, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(idle_delegated([self.waiting("PLA-568", True)], set(), st, t0), ["PLA-568"])
        self.assertEqual(idle_delegated([self.waiting("PLA-568", True)], set(), st, t0 + 3600), [])
        # the owner moves it back to Todo two hours later: wake it once more
        later = self.waiting("PLA-568", True, updated="2026-11-13T14:00:00.000Z")
        self.assertEqual(idle_delegated([later], set(), st, t0 + 3 * 3600), ["PLA-568"])
        self.assertEqual(idle_delegated([later], set(), st, t0 + 4 * 3600), [])

    def test_started_issue_left_idle_without_a_pr_is_woken_once(self):
        """PLA-726 stopped to wait for PR #65; #65 merged two minutes later and nobody woke it for 12 hours."""
        st, t0 = {}, datetime.datetime(2026, 11, 13, 10, 0, tzinfo=datetime.timezone.utc).timestamp()
        idle = self.waiting("PLA-726", True, state="started")
        self.assertEqual(idle_delegated([idle], set(), st, t0 + 3600, with_pr=set()), [])  # under 2 h: leave it
        self.assertEqual(idle_delegated([idle], set(), st, t0 + 3 * 3600, with_pr={"PLA-726"}), [])  # has a PR
        self.assertEqual(idle_delegated([idle], {"PLA-726"}, st, t0 + 3 * 3600, with_pr=set()), [])  # session runs
        self.assertEqual(idle_delegated([idle], set(), st, t0 + 3 * 3600, with_pr=set()), ["PLA-726"])
        self.assertEqual(idle_delegated([idle], set(), st, t0 + 5 * 3600, with_pr=set()), [])  # once only

    def test_old_woken_list_is_kept_without_waking_everything(self):
        st = {"woken": ["PLA-37"]}
        self.assertEqual(idle_delegated([self.waiting("PLA-37", True)], set(), st), [])

    def test_do_not_build_idea_is_owner_held(self):
        """PLA-750 (2026-11-26): an idea titled "(owner, idea only, do not build)" was dispatched to Opus."""
        import review
        self.assertTrue(review.owner_held({"title": "Idea: town RPG layer (owner, idea only, do not build)"}))
        self.assertTrue(review.owner_held({"title": "Hard mode (owner)"}))
        self.assertFalse(review.owner_held({"title": "Build the town map"}))

    def test_paused_issue_is_owner_held(self):
        """PLA-1137 (2026-12-05): "Android (paused): ..." was woken 3 times; each builder rightly stopped with no PR."""
        import review
        self.assertTrue(review.owner_held({"title": "Android (paused): MusicTable.kt must read the music.json 'maps' key"}))
        self.assertFalse(review.owner_held({"title": "Show a paused banner on the pause screen"}))

    def test_human_play_test_is_owner_held(self):
        """2026-12-12: a "Human play-test: ..." follow-up was dispatched and woken; each builder rightly stopped with
        no PR because only a person on a real phone can play it."""
        import review
        self.assertTrue(review.owner_held({"title": "Human play-test: win rate and minutes per level"}))
        self.assertTrue(review.owner_held({"title": "Human playtest of level 3"}))
        self.assertTrue(review.owner_held({"title": "REP-100 — Human play-test: level 3"}))
        self.assertFalse(review.owner_held({"title": "Add a play-test button to the debug menu"}))
        self.assertFalse(review.owner_held({"title": "Log human playtest win/loss stats for balance tuning"}))

    def test_real_device_check_is_owner_held(self):
        """2026-12-16: "Verify Encore on a real device" (PLA-1459) and "Device check: level song continuity"
        (PLA-1466) went to agents, who have no phone and ended with no PR."""
        import review
        self.assertTrue(review.owner_held({"title": "Verify Encore on a real device"}))
        self.assertTrue(review.owner_held({"title": "Device check: level song continuity across levels and relaunch"}))
        self.assertTrue(review.owner_held({"title": "Check haptics on device"}))
        self.assertTrue(review.owner_held({"title": "Real-device check for the audio paths"}))  # PLA-1668, 2026-12-22
        self.assertFalse(review.owner_held({"title": "Fix device rotation layout on iPad"}))

    def side_round_started(self, live):
        """Whether run_side starts a fix round on a conflicting PR while `live` issues have a session."""
        import review
        pr = {"number": 287, "headRefOid": "a" * 40, "headRefName": "antigravity/pla-1640", "title": "PLA-1640: T",
              "mergeable": "CONFLICTING", "isDraft": False, "labels": []}
        issue = {"id": "u", "identifier": "PLA-1640", "title": "T", "description": "[builder=antigravity]", "delegate": None,
                 "state": {"type": "started", "name": "In Progress"}}
        out = mock.Mock(stdout="[]", stderr="", returncode=0)
        with mock.patch.object(review, "BACKEND", "linear"), mock.patch.object(review, "agy_elsewhere", return_value=False), \
             mock.patch.object(review, "lane_ok", return_value=True), mock.patch.object(review, "sh", return_value=out), \
             mock.patch.object(review.subprocess, "run", return_value=out), \
             mock.patch.object(review, "statuses", return_value=[]), mock.patch.object(review, "pr_fail_rounds", return_value=0), \
             mock.patch.object(review, "agy_round_due", return_value="conflict"), \
             mock.patch.object(review, "read_cyrus_log", return_value=""), \
             mock.patch.object(review, "live_sessions", return_value=set(live)), \
             mock.patch.object(review, "agy_queue", return_value=[]), mock.patch.object(review, "comment"), \
             mock.patch.object(review, "set_state"), mock.patch.object(review, "start_agy") as start:
            st = {}
            review.run_side("antigravity", [issue], st, [pr])
        return start.called, st

    def test_side_fix_round_waits_for_a_live_session_on_the_same_issue(self):
        """PLA-1640, 2026-12-22: a Claude session merged main into PR #287 and Antigravity started the same merge."""
        started, st = self.side_round_started({"PLA-1640"})
        self.assertFalse(started)
        self.assertFalse(any(st.get(k) for k in st if k.endswith("_fixed")))  # the round stays due for a later pass
        self.assertTrue(self.side_round_started({"PLA-9"})[0])

    def test_side_fix_round_records_its_issue_as_the_last(self):
        """2027-01-01: the last fixed issue goes to the back of the next fix-round order."""
        started, st = self.side_round_started(set())
        self.assertTrue(started)
        self.assertEqual(st.get("agy_last_fix"), "PLA-1640")

    def test_pr_linked_in_another_repo_counts_as_a_pr(self):
        """PLA-1140 (2026-12-05): its PR was forgewright #8, not a appone PR, so the factory woke it twice."""
        import review
        issues = [{"identifier": "PLA-1140", "comments": {"nodes": [
            {"createdAt": "2026-12-05T06:26:00Z", "user": {"id": "bot"},
             "body": "Implemented in [PR #8](https://github.com/example-owner/forgewright/pull/8)."}]}},
                  {"identifier": "PLA-1137", "comments": {"nodes": [
            {"createdAt": "2026-12-05T06:07:00Z", "user": {"id": "bot"}, "body": "Android paused. No change made."}]}}]
        self.assertEqual(review.linked_prs(issues), {"PLA-1140"})

    def test_decide_issue_is_owner_held(self):
        """PLA-587 "Decide how Duo boards use the remaining width" was built without the owner (2026-11-26)."""
        import review
        self.assertTrue(review.owner_held({"title": "Decide how Duo boards use the remaining width"}))
        self.assertTrue(review.owner_held({"title": "REP-100 — Decide: hint after 2 wasted toggles"}))
        self.assertFalse(review.owner_held({"title": "Let the player decide the launch angle"}))

    def test_decide_followup_with_do_not_ask_owner_is_not_owner_held(self):
        """An auto-filed PR follow-up titled 'Decide ...' says 'Do not ask the owner' and must not stall in fx:plan."""
        import review
        followup = {
            "title": "Decide whether chain arcs should hit nearby targets",
            "description": review.followup_description({"text": "Confirm behavior and add a test."}, 42),
            "labels": ["fx:plan", "owner:local"],
        }
        self.assertFalse(review.owner_held(followup))
        self.assertTrue(review.owner_held(dict(followup, labels=["fx:plan", "owner:human"])))
        self.assertTrue(review.owner_held(dict(followup, title="Decide whether chain arcs hit (paused)")))

    def test_owner_held_issue_is_not_woken(self):
        held = dict(self.waiting("PLA-109", True), title="Catch card (owner)")
        self.assertEqual(idle_delegated([held], set(), {}), [])

    def test_delegated_issue_that_never_started_is_woken_once_its_blocker_is_done(self):
        st = {}
        self.assertEqual(idle_delegated([self.waiting("PLA-35", False)], set(), st), [])
        # the blocker finished while the factory was not watching: still woken
        self.assertEqual(idle_delegated([self.waiting("PLA-37", True, state="backlog")], set(), st), ["PLA-37"])
        self.assertEqual(idle_delegated([self.waiting("PLA-37", True, state="backlog")], set(), st), [])
        self.assertEqual(idle_delegated([self.waiting("PLA-40", True, state="started")], set(), st), [])
        self.assertEqual(idle_delegated([self.waiting("PLA-41", True, delegate=False)], set(), st), [])
        log = "2026-11-13T15:22:21Z [INFO ] [EdgeWorker] {session=c, issue=PLA-42} Starting agent session for issue PLA-42\n"
        self.assertEqual(idle_delegated([self.waiting("PLA-42", True)], {"PLA-42"}, st), [])

    def test_failed_owner_mail_is_sent_on_a_later_run(self):
        import review, tempfile
        path = os.path.join(tempfile.mkdtemp(), "mail-queue.json")
        def down(s, b):
            raise TimeoutError("Mail hung")
        with self.assertRaises(TimeoutError):
            review.deliver("PR #81 needs you", "body", send=down, queue=path)
        sent = []
        review.flush_mail(send=down, queue=path)  # still down: kept
        review.flush_mail(send=lambda s, b: sent.append(s), queue=path)
        review.flush_mail(send=lambda s, b: sent.append(s), queue=path)
        self.assertEqual(sent, ["PR #81 needs you"])

    def test_mail_queued_during_a_flush_is_kept(self):
        """Lanes share one queue. A slow flush wrote back only what it read, so mail another lane queued
        during the flush was lost (several owner mails, 2026-12-13)."""
        import review, tempfile
        path = os.path.join(tempfile.mkdtemp(), "mail-queue.json")
        def down(s, b):
            raise TimeoutError("Mail hung")
        with self.assertRaises(TimeoutError):
            review.deliver("PR #1 needs you", "body", send=down, queue=path)
        def other_lane_queues_while_down(s, b):
            with self.assertRaises(TimeoutError):
                review.deliver("PR #2 needs you", "body", send=down, queue=path)
            raise TimeoutError("Mail hung")
        review.flush_mail(send=other_lane_queues_while_down, queue=path)
        sent = []
        review.flush_mail(send=lambda s, b: sent.append(s), queue=path)
        self.assertEqual(sent, ["PR #1 needs you", "PR #2 needs you"])

    def test_parked_backlog_branch_gets_no_pr(self):
        """2026-11-27: paused zone slices were saved to branches and moved to Backlog; the factory opened PRs and
        sent fix rounds, which restarted the paused work."""
        import review
        issues = [{"identifier": "PLA-833", "state": {"type": "backlog"}}]
        self.assertEqual(review.missing_prs(issues, [], ["examplefactory/pla-833-x"], set()), [])

    def test_pushed_branch_without_pr_gets_one_after_the_session_ends(self):
        import review
        issues = [{"identifier": "PLA-95", "state": {"type": "started"}},
                  {"identifier": "PLA-94", "state": {"type": "started"}},
                  {"identifier": "PLA-93", "state": {"type": "started"}},
                  {"identifier": "PLA-92", "state": {"type": "completed"}}]
        prs = [{"headRefName": "examplefactory/pla-93-x"}]
        branches = ["examplefactory/pla-95-refresh", "examplefactory/pla-94-tap", "examplefactory/pla-93-x",
                    "examplefactory/pla-92-old", "examplefactory/pla-9-other"]
        log = "2026-11-13T15:22:21Z [INFO ] [E] {session=c, issue=PLA-94} Starting agent session for issue PLA-94\n"
        self.assertEqual(review.missing_prs(issues, prs, branches, {"PLA-94"}), [("PLA-95", "examplefactory/pla-95-refresh")])

    def test_failed_pr_open_is_tried_again_next_pass(self):
        """A GitHub error on gh pr create must not block the branch forever (PLA-700 sat 14 h)."""
        import review
        branch = "examplefactory/pla-700-flow"
        issues = [{"identifier": "PLA-700", "state": {"type": "started"}}]
        creates = []

        def fake(*args, **kw):
            if args[:3] == ("gh", "pr", "create"):
                creates.append(args)
                ok = len(creates) > 1
                return mock.Mock(stdout="", stderr="" if ok else "GraphQL: Something went wrong", returncode=0 if ok else 1)
            if args[:2] == ("git", "for-each-ref"):
                return mock.Mock(stdout="examplefactory/pla-700-flow\n", stderr="", returncode=0)
            if args[:3] == ("git", "rev-list", "--count"):
                return mock.Mock(stdout="1\n", stderr="", returncode=0)
            if args[:3] == ("gh", "pr", "list"):
                return mock.Mock(stdout="[]", stderr="", returncode=0)
            return mock.Mock(stdout="", stderr="", returncode=0)

        st = {}
        with mock.patch.object(review, "sh", side_effect=fake), mock.patch("builtins.print"):
            review.open_missing_prs(st, [], issues, set())
            review.open_missing_prs(st, [], issues, set())
            review.open_missing_prs(st, [], issues, set())
        self.assertEqual(len(creates), 2)
        self.assertEqual(st["pr_opened"], [branch])

    def test_branch_deleted_on_github_is_pruned_before_pr_open(self):
        """2026-12-29: a closed PR's branch was deleted on GitHub, but its stale origin/ ref made heal retry
        gh pr create every pass ("No commits between main and ...")."""
        import review
        calls = []

        def fake(*args, **kw):
            calls.append(args)
            if args[:3] == ("gh", "pr", "list"):
                return mock.Mock(stdout="[]", stderr="", returncode=0)
            return mock.Mock(stdout="", stderr="", returncode=0)

        with mock.patch.object(review, "sh", side_effect=fake), mock.patch("builtins.print"):
            review.open_missing_prs({}, [], [], set())
        fetch = next(c for c in calls if c[:2] == ("git", "fetch"))
        self.assertIn("--prune", fetch)

    def test_a_pr_the_builder_opened_during_the_pass_is_not_opened_twice(self):
        """2026-11-29: PLA-880 opened #665 (base: the PLA-879 branch) after the pass read the PR list, so heal opened #667."""
        import review
        issues = [{"identifier": "PLA-880", "state": {"type": "started"}}]
        creates = []

        def fake(*args, **kw):
            if args[:3] == ("gh", "pr", "create"):
                creates.append(args)
                return mock.Mock(stdout="", stderr="", returncode=0)
            if args[:2] == ("git", "for-each-ref"):
                return mock.Mock(stdout="examplefactory/pla-880-shard-wolf\n", stderr="", returncode=0)
            if args[:3] == ("git", "rev-list", "--count"):
                return mock.Mock(stdout="1\n", stderr="", returncode=0)
            if args[:3] == ("gh", "pr", "list") and "--head" in args:
                return mock.Mock(stdout='[{"number": 665}]', stderr="", returncode=0)
            if args[:3] == ("gh", "pr", "list"):
                return mock.Mock(stdout="[]", stderr="", returncode=0)
            return mock.Mock(stdout="", stderr="", returncode=0)

        with mock.patch.object(review, "sh", side_effect=fake), mock.patch("builtins.print"):
            review.open_missing_prs({}, [], issues, set())
        self.assertEqual(creates, [])

    def test_failed_pr_marked_ready_without_new_commits_is_reviewed_again_once(self):
        pr = {"isDraft": False, "headRefOid": "abc"}
        self.assertTrue(rereview_due(pr, "failure", age=900, done=[]))
        self.assertFalse(rereview_due(pr, "failure", age=900, done=["abc"]))
        self.assertFalse(rereview_due(dict(pr, isDraft=True), "failure", age=900, done=[]))
        self.assertFalse(rereview_due(pr, "success", age=900, done=[]))
        self.assertFalse(rereview_due(pr, "failure", age=60, done=[]), "reviewed in this same run")
        self.assertFalse(rereview_due(dict(pr, labels=[{"name": "needs-owner"}]), "failure", age=900, done=[]))

    def test_pre_check_fail_is_reviewed_again_when_the_body_changes(self):
        # A fix round fixed only the PR body after a pre-check fail; the head stayed, so no review came again.
        pr = {"isDraft": False, "headRefOid": "abc", "body": "old"}
        done = []
        self.assertTrue(rereview_due(pr, "failure", age=900, done=done, text="pre-check: fail"))
        import review as rr
        done.append(rr.rereview_key(pr, "pre-check: fail"))
        self.assertFalse(rereview_due(pr, "failure", age=900, done=done, text="pre-check: fail"))
        self.assertTrue(rereview_due(dict(pr, body="new"), "failure", age=900, done=done, text="pre-check: fail"))
        self.assertFalse(rereview_due(dict(pr, body="new"), "failure", age=900, done=["abc"], text="codex: fail"))

    def test_fix_round_with_no_commit_after_pre_check_fail_readies_the_pr(self):
        # A pre-check blocker sat in the PR body only. The fix round fixed the body and made no commit,
        # so the PR stayed a draft and the factory asked the owner. Mark it ready: the body re-review runs.
        import review as rr
        self.assertTrue(rr.body_fix_ready({"number": 48}, "pre-check: fail"))
        self.assertFalse(rr.body_fix_ready({"number": 48}, "codex: fail"))
        self.assertFalse(rr.body_fix_ready(None, "pre-check: fail"))

    def test_hung_fix_round_with_no_commit_is_not_a_body_fix(self):
        # A hung fix round was stopped with no commit. Its PR was marked ready and the same head failed
        # the same targeted test again. A stopped round fixed nothing: the fix goes on, not the review.
        import review as rr
        self.assertFalse(rr.body_fix_ready({"number": 48}, "pre-check: fail", hung=True))

    def test_review_cut_off_mid_run_is_started_again_once(self):
        # appthree PR #138: a network outage killed the re-review; "antigravity reviewing" stayed pending for 2 days.
        pr = {"isDraft": False, "headRefOid": "abc"}
        self.assertTrue(rereview_due(pr, "pending", age=7300, done=["abc"], text="antigravity reviewing"))
        self.assertFalse(rereview_due(pr, "pending", age=7300, done=["abc", "abc:stale"], text="antigravity reviewing"))
        self.assertFalse(rereview_due(pr, "pending", age=1800, done=[], text="antigravity reviewing"), "review may still run")
        self.assertFalse(rereview_due(pr, "pending", age=7300, done=[], text="Factory review pending: do not merge yet"))

    def test_fix_round_with_no_new_commit_for_an_hour_moves_to_claude(self):
        pr = {"isDraft": True, "headRefOid": "abc"}
        self.assertTrue(reroute_due(pr, "failure", age=3700, builder="opencode", done=[]))
        self.assertFalse(reroute_due(pr, "failure", age=600, builder="opencode", done=[]))
        self.assertFalse(reroute_due(pr, "failure", age=3700, builder="claude", done=[]))
        # 2026-11-27: Apptwo PR #3 waited 70+ min while Antigravity ran Appone jobs; Claude takes over
        # unless this PR's own Antigravity fix is running (running=True).
        self.assertTrue(reroute_due(pr, "failure", age=3700, builder="antigravity", done=[]))
        # 2026-12-03: PR #810's OpenCode fix round hit the free usage limit at once; the PR sat 60 min for nothing.
        self.assertTrue(reroute_due(pr, "failure", age=700, builder="opencode", done=[], crashed=True))
        self.assertFalse(reroute_due(pr, "failure", age=300, builder="opencode", done=[], crashed=True))
        self.assertFalse(reroute_due(pr, "failure", age=3700, builder="antigravity", done=[], running=True))
        self.assertFalse(reroute_due(pr, "failure", age=3700, builder="codex", done=["abc"]))
        # 2026-12-04: Appfour PR #6's Codex fix round ended after 1 min with no commit; the PR sat idle.
        # A finished session (not running) hands over after 20 min, not an hour.
        self.assertTrue(reroute_due(pr, "failure", age=1300, builder="codex", done=[]))
        self.assertFalse(reroute_due(pr, "failure", age=1300, builder="codex", done=[], running=True))
        self.assertFalse(reroute_due(pr, "failure", age=3700, builder="codex", done=[], running=True),
                         "a slow fix round is still running; two agents on one branch clash")
        # 2026-12-05: appthree PR #40 (art) Codex fix round ended error_during_execution with no commit; the PR
        # waited for the 2-hour arbiter. A crashed art fix round goes to Opus after 10 min.
        self.assertTrue(reroute_due(pr, "failure", age=700, builder="codex", done=[], art=True, crashed=True))
        self.assertFalse(reroute_due(pr, "failure", age=3700, builder="codex", done=[], art=True))

    def test_errored_sessions_are_crashes(self):
        from review import errored_sessions, log_epoch
        log = ("2026-12-05T15:30:59.289Z [INFO ] [AgentSessionManager] {session=a, platform=linear, issue=PLA-1147} "
               "Session completed (subtype: error_during_execution)\n"
               "2026-12-05T15:31:00.000Z [INFO ] [AgentSessionManager] {session=b, platform=linear, issue=PLA-1150} "
               "Session completed (subtype: success)\n")
        now = log_epoch("2026-12-05T15:45:00")
        self.assertEqual(errored_sessions(log, now), {"PLA-1147"})
        self.assertEqual(errored_sessions(log, now + 7 * 3600), set())

    def test_arbiter_followups_carry_no_builder_tag_so_the_router_picks(self):
        from review import followup_description, TAG_RE
        d = followup_description({"title": "Owl poses", "text": "Redo the owl poses."}, 209)
        self.assertIsNone(TAG_RE.search(d))
        self.assertIn("Redo the owl poses.", d)
        self.assertIn("Follow-up from PR #209", d)

    def test_followups_tell_the_builder_not_to_wait_for_the_owner(self):
        # 2026-12-03: PLA-1072's follow-up text said "Confirm with the owner which gear they meant";
        # Codex stopped with a question and no PR, and the issue sat 1 h.
        from review import followup_description
        d = followup_description({"text": "Turn the winch. Confirm with the owner which gear they meant."}, 819)
        self.assertIn("Do not ask the owner", d)

    def test_followup_commands_become_its_acceptance(self):
        # A follow-up named its failing command only in prose, had no Acceptance section, so the factory ran
        # only the default checks and the review failed three rounds on "command missing from factory output".
        from review import followup_description, acceptance_commands
        d = followup_description({"text": "`~/tools/godot --path . -- --shot party` fails with 'FAIL: 2'. Fix the "
                                          "`shot_runner.gd` threshold."}, 418)
        self.assertEqual(acceptance_commands(d), ["~/tools/godot --path . -- --shot party"])
        self.assertNotIn("## Acceptance", followup_description({"text": "Redo the owl poses."}, 209))

    def test_followups_say_the_pr_is_merged_and_work_starts_from_main(self):
        # 2026-12-09: PLA-1277's arbiter fix text said "at head 5e3e27cf" and "rewrite the PR body" of PR #878,
        # which was already merged. The builder chased the merged PR, opened no PR and ended twice.
        from review import followup_description
        d = followup_description({"title": "Finish the arbiter's fix", "text": "Rewrite the PR body at head 5e3e27cf."}, 878)
        self.assertIn("PR #878 is merged", d)
        self.assertIn("origin/main", d)
        self.assertIn("new PR", d)

    def test_art_fix_round_never_moves_to_claude(self):
        pr = {"isDraft": True, "headRefOid": "abc"}
        self.assertFalse(reroute_due(pr, "failure", age=3700, builder="codex", done=[], art=True),
                         "Claude has no image tool; a queued Codex art fix round must wait")

    def test_changed_heic_images_get_png_previews_for_the_reviewer(self):
        from review import heic_previews
        names = ["Appone/Assets.xcassets/a.imageset/a.heic", "Appone/Foo.swift", "x/b.HEIC"]
        self.assertEqual(heic_previews(names), [
            ("Appone/Assets.xcassets/a.imageset/a.heic", ".review-images/Appone/Assets.xcassets/a.imageset/a.png"),
            ("x/b.HEIC", ".review-images/x/b.png")])

    def test_rerouted_description_keeps_text_and_names_sonnet(self):
        d = to_claude("\\[agent=opencode\\] \\[model=opencode/flint-40b-free\\]\n\nHeroes tab")
        self.assertTrue(d.startswith("[model=sonnet]"))
        self.assertNotIn("opencode", d)
        self.assertIn("Heroes tab", d)


class OwnerQueueTest(unittest.TestCase):
    """PRs that need the owner: labeled, mailed with direct links, reminded daily, never 'stuck'."""

    def pr(self, n=57, label=None):
        return {"number": n, "title": "Heroes tab", "headRefName": "examplefactory/pla-65-x", "body": "",
                "labels": [{"name": label}] if label else []}

    def test_pr_waiting_for_owner_is_not_factory_waiting(self):
        from review import factory_waiting
        self.assertEqual(factory_waiting([self.pr(label="needs-owner")], []), [])

    def test_no_private_workspace_in_code(self):
        import pathlib, re
        root = pathlib.Path(__file__).resolve().parent.parent
        slug = re.compile(r"linear\.app/(?!example/|\{)[\w-]+/issue")  # only the placeholder or a setting
        hits = [str(f) for f in root.rglob("*.py") if slug.search(f.read_text(errors="ignore"))]
        self.assertEqual(hits, [])

    def test_owner_mail_has_one_tap_links_and_how_to_approve(self):
        subject, body = owner_mail([self.pr()], "Review failed 3 times.")
        self.assertIn("PR #57", subject)
        self.assertIn("https://github.com/" + _review.REPO + "/pull/57", body)
        self.assertIn("https://linear.app/example/issue/PLA-65", body)
        self.assertIn(OWNER_QUEUE_URL, body)
        self.assertIn("Review failed 3 times.", body)
        self.assertIn("Merge", body)

    def ask(self, pr):
        import review
        calls, mailed = [], []
        saved = review.sh, review.mail
        review.sh = lambda *a, **k: calls.append(a)
        review.mail = lambda *a: mailed.append(a)
        try:
            review.ask_owner(pr, "Art check.")
        finally:
            review.sh, review.mail = saved
        return calls, mailed

    def test_ask_owner_creates_the_label_first(self):
        """Dec 5: appthree had no needs-owner label, so --add-label failed, the PR never looked labeled, and the
        owner got the same @mention, mail and listening clip every 3 minutes."""
        calls, _ = self.ask(self.pr())
        create = [i for i, a in enumerate(calls) if a[:3] == ("gh", "label", "create") and "needs-owner" in a and "--force" in a]
        edit = [i for i, a in enumerate(calls) if "--add-label" in a]
        self.assertTrue(create and edit and create[0] < edit[0], calls)

    def test_ask_owner_labels_and_sends_no_mail(self):
        """Owner 2026-12-19: too many mails. The daily report lists every PR that waits."""
        import review
        with mock.patch.object(review, "HOST", "mac"), mock.patch.object(review, "desktop_notify") as popup:
            calls, mailed = self.ask(self.pr())
        self.assertTrue(any("needs-owner" in a for a in calls))
        self.assertEqual(mailed, [])
        popup.assert_not_called()

    def test_ask_owner_on_linux_shows_one_popup_and_sends_no_mail(self):
        import review
        with mock.patch.object(review, "HOST", "linux"), mock.patch.object(review, "desktop_notify") as popup:
            _, mailed = self.ask(self.pr())
            self.ask(self.pr(label="needs-owner"))
        self.assertEqual(mailed, [])
        popup.assert_called_once()
        self.assertIn("PR #57", popup.call_args[0][0])


class ListenTest(unittest.TestCase):
    """Owner 2026-12-02 (PLA-1011): a needs-owner sound PR must give the owner files to play."""

    def pr(self, label=None):
        return {"number": 777, "title": "PLA-1011: deeper Chain Keeper sound", "url": "u", "isDraft": False,
                "headRefName": "examplefactory/pla-1011-x", "headRefOid": "abc",
                "labels": [{"name": label}] if label else []}

    def test_audio_files_keeps_only_sounds(self):
        self.assertEqual(_review.audio_files(["Appone/Audio/hit-0.caf", "a.swift", "x/walkup.m4a", "s.py"]),
                         ["Appone/Audio/hit-0.caf", "x/walkup.m4a"])

    def test_listen_posts_before_and_after_links_on_the_issue(self):
        posted = []
        with mock.patch.object(_review, "changed_files", return_value=["Appone/Audio/hit-0.caf", "a.swift"]), \
             mock.patch.object(_review, "listen_files", return_value=["/t/before.m4a", "/t/after.m4a"]) as build, \
             mock.patch.object(_review, "upload", side_effect=lambda f: "https://uploads/" + os.path.basename(f)), \
             mock.patch.object(_review, "issue", return_value={"id": "iid"}), \
             mock.patch.object(_review, "comment", side_effect=lambda i, b, **k: posted.append((i, b))):
            _review.listen(self.pr())
        build.assert_called_once_with(["Appone/Audio/hit-0.caf"], "abc", mock.ANY)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][0], "iid")
        self.assertIn("https://uploads/before.m4a", posted[0][1])
        self.assertIn("https://uploads/after.m4a", posted[0][1])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_listen_files_stay_under_the_tracker_upload_limit(self):
        # Dec 14: a PR that re-encoded 30 songs made 55 MB clips; the 10 MB upload cap failed and the owner got none.
        src = tempfile.mkdtemp()
        song = os.path.join(src, "song.m4a")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=120",
                        "-c:a", "aac", "-b:a", "128k", song], check=True)
        data = open(song, "rb").read()
        with mock.patch.object(_review, "raw_file", return_value=data), tempfile.TemporaryDirectory() as out:
            made = _review.listen_files([f"a/s{n}.m4a" for n in range(12)], "abc", out)
            self.assertEqual(len(made), 2)
            for f in made:
                self.assertLess(os.path.getsize(f), 9_000_000)
        shutil.rmtree(src)

    def test_listen_removes_its_clips_after_the_upload(self):
        # Dec 17: every listen left a ~260 MB folder in /tmp (a RAM disk on the factory host); 45 piled up in 3 days.
        seen = []

        def build(paths, head, out):
            f = os.path.join(out, "after.m4a")
            open(f, "wb").write(b"x")
            seen.append(out)
            return [f]

        with mock.patch.object(_review, "changed_files", return_value=["Appone/Audio/hit-0.caf"]), \
             mock.patch.object(_review, "listen_files", side_effect=build), \
             mock.patch.object(_review, "upload", side_effect=lambda f: self.assertTrue(os.path.exists(f)) or "u"), \
             mock.patch.object(_review, "issue", return_value={"id": "iid"}), \
             mock.patch.object(_review, "comment"):
            _review.listen(self.pr())
        self.assertEqual(len(seen), 1)
        self.assertFalse(os.path.exists(seen[0]))

    def test_listen_skips_prs_without_sound(self):
        with mock.patch.object(_review, "changed_files", return_value=["a.swift"]), \
             mock.patch.object(_review, "comment") as c:
            _review.listen(self.pr())
        c.assert_not_called()

    def test_ask_owner_listens_once_when_the_pr_starts_waiting(self):
        with mock.patch.object(_review, "sh"), mock.patch.object(_review, "mail"), \
             mock.patch.object(_review, "listen") as l:
            _review.ask_owner(self.pr(), "Sound check.")
            _review.ask_owner(self.pr(label="needs-owner"), "Sound check.")
        l.assert_called_once()


class StuckClaudeTest(unittest.TestCase):
    def test_claude_fix_round_with_no_commit_for_two_hours_goes_to_owner(self):
        pr = {"isDraft": True, "headRefOid": "abc", "labels": []}
        self.assertTrue(owner_due(pr, "failure", age=7300, builder="claude", rereviewed=[]))
        self.assertFalse(owner_due(pr, "failure", age=3700, builder="claude", rereviewed=[]))
        self.assertFalse(owner_due(dict(pr, labels=[{"name": "needs-owner"}]), "failure", age=7300, builder="claude",
                                   rereviewed=[]))

    def test_live_fix_round_is_not_dead(self):
        # PR #475, Nov 22: the fix round was still changing files after 2 h (it waited for the shared emulator),
        # but went to the arbiter. A live session waits up to 4 h.
        pr = {"isDraft": True, "headRefOid": "abc", "labels": []}
        self.assertFalse(owner_due(pr, "failure", age=7300, builder="claude", rereviewed=[], running=True))
        self.assertTrue(owner_due(pr, "failure", age=14500, builder="claude", rereviewed=[], running=True))

    def test_queued_fix_round_is_not_dead(self):
        # Jan 2: a first fix round waited over 2 h in the Cyrus queue and went to the arbiter, which asked the
        # owner. A fix round that waits for a session slot gets QUEUED_FIX_MAX.
        pr = {"isDraft": True, "headRefOid": "abc", "labels": []}
        self.assertFalse(owner_due(pr, "failure", age=7300, builder="claude", rereviewed=[], art=True, queued=True))
        self.assertTrue(owner_due(pr, "failure", age=_review.QUEUED_FIX_MAX + 60, builder="claude", rereviewed=[],
                                  art=True, queued=True))

    def test_heal_does_not_send_a_queued_fix_round_to_the_arbiter(self):
        pr = {"number": 7, "isDraft": True, "headRefOid": "abc", "headRefName": "bot/pla-5-x", "labels": [], "body": ""}
        status = [{"state": "failure", "description": "fail", "updated_at": "2027-01-02T08:14:00Z"}]
        log = "{session=s1, platform=linear, issue=PLA-5} Starting agent session for issue PLA-5\n"
        now = calendar.timegm(time.strptime("2027-01-02T10:20:00Z", "%Y-%m-%dT%H:%M:%SZ"))
        with mock.patch.object(_review, "read_cyrus_log", return_value=log), \
             mock.patch.object(_review, "statuses", return_value=status), \
             mock.patch.object(_review, "pr_key", return_value="PLA-5"), \
             mock.patch.object(_review, "in_review", return_value=False), \
             mock.patch.object(_review, "forgotten_draft", return_value=False), \
             mock.patch.object(_review, "kicked_keys", return_value=set()), \
             mock.patch.object(_review, "issue", return_value={"id": "i", "description": "[agent=claude]"}), \
             mock.patch.object(_review, "is_art_issue", return_value=True), \
             mock.patch.object(_review, "reroute_due", return_value=False), \
             mock.patch.object(_review, "pr_fail_rounds", return_value=1), \
             mock.patch.object(_review, "escalate") as esc:
            _review.heal_prs({}, [pr], [], set(), now)
        esc.assert_not_called()

    def test_dead_art_fix_round_goes_to_the_arbiter_after_two_hours(self):
        pr = {"isDraft": True, "headRefOid": "abc", "labels": []}
        self.assertTrue(owner_due(pr, "failure", age=7300, builder="codex", rereviewed=[], art=True))
        self.assertFalse(owner_due(pr, "failure", age=3700, builder="codex", rereviewed=[], art=True))
        self.assertFalse(owner_due(pr, "failure", age=7300, builder="codex", rereviewed=[]))

    def test_red_main_gets_one_rerun_after_an_hour_while_its_issue_is_open(self):
        from review import gate_rerun_due
        issues = [{"identifier": "PLA-1"}]
        red = {"sha": "a", "issue": "PLA-1", "at": 1000}
        self.assertFalse(gate_rerun_due({"main_red": red}, issues, now=1000 + 600))
        self.assertTrue(gate_rerun_due({"main_red": red}, issues, now=1000 + 3700))
        self.assertFalse(gate_rerun_due({"main_red": dict(red, rerun=True)}, issues, now=1000 + 3700), "only once per red")
        self.assertTrue(gate_rerun_due({"main_red": red}, [], now=1000 + 600), "closed issue: rerun now")
        self.assertFalse(gate_rerun_due({"main_red": red}, None, now=1000 + 3700), "Linear down")
        self.assertFalse(gate_rerun_due({}, issues, now=1000 + 3700))

    def test_ready_pr_that_failed_its_second_review_goes_to_owner(self):
        pr = {"isDraft": False, "headRefOid": "abc", "labels": []}
        self.assertTrue(owner_due(pr, "failure", age=900, builder="codex", rereviewed=["abc"]))
        self.assertFalse(owner_due(pr, "failure", age=900, builder="codex", rereviewed=[]))
        self.assertFalse(owner_due(pr, "failure", age=60, builder="codex", rereviewed=["abc"]))


class ReviewerForAgyDownTest(unittest.TestCase):
    def test_agy_down_picks_other_tool(self):
        up = {"codex", "claude"}
        self.assertEqual(reviewer_for("codex", up=up), "claude")
        self.assertEqual(reviewer_for("claude", up=up), "codex")
        self.assertEqual(reviewer_for("opencode", up=up), "codex")


class ReadyDueTest(unittest.TestCase):
    pr = {"number": 62, "isDraft": True, "headRefName": "examplefactory/pla-72-x", "headRefOid": "abc", "labels": []}

    def test_ready_due(self):
        self.assertTrue(ready_due(self.pr, has_status=False, commit_age=400, done=[], running=False))

    def test_not_due(self):
        self.assertFalse(ready_due(self.pr, False, commit_age=200, done=[], running=False), "recent commit: agent may still work")
        self.assertFalse(ready_due(self.pr, False, commit_age=400, done=[], running=True), "agent session still running")
        self.assertTrue(ready_due(self.pr, False, commit_age=7300, done=[], running=True), "no session end logged in 2 h")
        self.assertFalse(ready_due(self.pr, True, commit_age=400, done=[], running=False), "failed review is handled elsewhere")
        self.assertFalse(ready_due(self.pr, False, commit_age=400, done=["abc"], running=False), "already readied once")
        self.assertFalse(ready_due(dict(self.pr, isDraft=False), False, 400, [], False), "not a draft")
        self.assertFalse(ready_due(dict(self.pr, headRefName="feature/x"), False, 400, [], False), "not a factory PR")
        self.assertFalse(ready_due(dict(self.pr, labels=[{"name": "needs-owner"}]), False, 400, [], False))


LSOF = """p49645
fcwd
n/Users/me/.cyrus/worktrees/PLA-85
p60410
fcwd
n/Users/me/.cyrus/worktrees/PLA-101
p70000
fcwd
n/Users/me/.cyrus/worktrees/PLA-35-batch
p70001
fcwd
n/Users/me/.cyrus/agy-worktrees/PLA-63
p60333
fcwd
n/Users/me
p70002
fcwd
n/Users/me/dev/appone
"""


class SessionRunningTest(unittest.TestCase):
    """Running means a live process works in the issue worktree. Log lines only cover the first minutes."""

    def test_process_in_worktree_is_running(self):
        live = review_live(LSOF, "", 0)
        self.assertEqual(live, {"PLA-85", "PLA-101", "PLA-35", "PLA-63"})
        self.assertTrue(session_running(live, "PLA-85"))
        self.assertFalse(session_running(live, "PLA-1"), "PLA-1 must not match PLA-101")

    def test_side_lane_job_keeps_review_waiting(self):
        """A side-lane builder opens its PR, then records and attaches a video: review waits for it to exit
        (PR #139: reviewed 3 minutes after open, the video came 3 minutes later, a wasted fail round)."""
        from review import builder_busy
        st = {"agy": {"key": "PLA-1695", "pid": 1, "tree": "/x"}}
        self.assertTrue(builder_busy(set(), st, "PLA-1695"))
        self.assertFalse(builder_busy(set(), st, "PLA-1696"))
        self.assertTrue(builder_busy({"PLA-7"}, {}, "PLA-7"))

    def test_tool_daemon_left_in_a_worktree_is_not_a_session(self):
        # Nov 22: an orphaned `adb` server started from the PLA-499 worktree kept PR #475 from review for hours.
        lsof = ("p96660\ncadb\nfcwd\nn/Users/me/.cyrus/worktrees/PLA-499\n"
                "p96661\ncjava\nfcwd\nn/Users/me/.cyrus/worktrees/PLA-498\n"
                "p96662\ncqemu-system-aarch64-headless\nfcwd\nn/Users/me/.cyrus/worktrees/PLA-497\n"
                "p96664\ncDTServiceHub\nfcwd\nn/Users/me/.cyrus/worktrees/PLA-516\n"  # Xcode UI-test helper, PR #484
                "p96663\ncclaude\nfcwd\nn/Users/me/.cyrus/worktrees/PLA-496\n")
        self.assertEqual(review_live(lsof, "", 0), {"PLA-496"})

    def test_session_killed_without_any_end_line_is_not_running(self):
        log = "2026-11-13T10:54:53.650Z [INFO ] [EdgeWorker] {session=a, issue=PLA-7} Starting agent session for issue PLA-7\n"
        self.assertFalse(session_running(review_live("", log, epoch_of("2026-11-13T14:22:50Z")), "PLA-7"))

    def test_fresh_start_counts_before_its_process_appears(self):
        log = "2026-11-13T16:45:02.767Z [INFO ] [EdgeWorker] {session=a, issue=PLA-7} Starting agent session for issue PLA-7\n"
        self.assertTrue(session_running(review_live("", log, epoch_of("2026-11-13T16:46:00Z")), "PLA-7"))
        self.assertFalse(session_running(review_live("", log, epoch_of("2026-11-13T16:50:00Z")), "PLA-7"))


    def test_codex_node_repl_left_after_session_end_is_not_running(self):
        # 2026-12-05 PLA-1152: the Codex app-server outlived its finished session; its node_repl kept the
        # worktree "live" for an hour, so the factory never rescued the unsaved work.
        lsof = "p1\ncnode_repl\nn/Users/x/.cyrus/worktrees/PLA-7\n"
        log = ("2026-12-05T16:37:29.350Z [INFO ] [EdgeWorker] {session=a, issue=PLA-7} Starting agent session for issue PLA-7\n"
               "2026-12-05T16:55:53.148Z [INFO ] [AgentSessionManager] {session=a, platform=linear, issue=PLA-7} Session completed (subtype: success)\n")
        now = epoch_of("2026-12-05T17:40:00Z")
        self.assertFalse(session_running(review_live(lsof, log, now), "PLA-7"))
        running = log.splitlines()[0] + "\n"
        self.assertTrue(session_running(review_live(lsof, running, now), "PLA-7"), "node_repl of a running session counts")


def review_live(lsof_text, log_text, now):
    import review
    return review.live_sessions(log_text, now, lsof_text=lsof_text)


def epoch_of(iso):
    return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


FLINT = "opencode/muse-ember-1.1-free"  # the exec cloud model (was Flint, then Kimi)
LOCAL = "linuxbox/linuxbox-model"
QUOTA_JSON = ('{"type":"error","timestamp":1,"error":{"type":"provider.free-limit","message":"limit",'
              '"status":429,"retryAfterMs":35796000}}')


class ParseQuotaTest(unittest.TestCase):
    def test_retry_after_from_json_error(self):
        from review import parse_quota
        self.assertEqual(parse_quota(QUOTA_JSON), 35796)

    def test_quota_text_without_retry_after_waits_an_hour(self):
        from review import parse_quota
        self.assertEqual(parse_quota("You have hit your usage limit."), 3600)
        self.assertEqual(parse_quota('{"error":{"status":429}}'), 3600)

    def test_success_and_other_errors_are_not_quota(self):
        from review import parse_quota
        self.assertIsNone(parse_quota("ok"))
        self.assertIsNone(parse_quota("connect ECONNREFUSED 203.0.113.5:1234"))
        self.assertIsNone(parse_quota(""))


class ModelHealthTest(unittest.TestCase):
    def test_down_until_expiry(self):
        from review import model_ok
        st = {"model_down": {FLINT: 2000}}
        self.assertFalse(model_ok(st, FLINT, 1000))
        self.assertTrue(model_ok(st, FLINT, 2000), "expired")
        self.assertTrue(model_ok(st, LOCAL, 1000), "other model")
        self.assertTrue(model_ok({}, FLINT, 1000))

    def test_record_probe_outcomes(self):
        from review import record_probe, model_ok
        st = {}
        self.assertFalse(record_probe(st, FLINT, 1, QUOTA_JSON, 1000))
        self.assertEqual(st["model_down"][FLINT], 1000 + 35796)
        self.assertFalse(record_probe(st, LOCAL, 1, "connect ECONNREFUSED", 1000))
        self.assertEqual(st["model_down"][LOCAL], 1000 + 600)
        self.assertTrue(record_probe(st, LOCAL, 0, "ok", 2000))
        self.assertTrue(model_ok(st, LOCAL, 2000), "success clears the mark")
        self.assertNotIn(LOCAL, st["model_down"])

    def test_check_model_probes_at_most_every_10_minutes(self):
        import review
        calls = []
        saved = review.run_probe
        review.run_probe = lambda m: calls.append(m) or (0, "ok")
        try:
            st = {}
            self.assertTrue(review.check_model(st, FLINT, 1000))
            self.assertTrue(review.check_model(st, FLINT, 1500))
            self.assertEqual(len(calls), 1)
            self.assertTrue(review.check_model(st, FLINT, 1700))
            self.assertEqual(len(calls), 2)
        finally:
            review.run_probe = saved

    def test_check_model_skips_probe_while_marked_down(self):
        import review
        saved = review.run_probe
        review.run_probe = lambda m: self.fail("must not probe a model that is down")
        try:
            self.assertFalse(review.check_model({"model_down": {FLINT: 5000}}, FLINT, 1000))
        finally:
            review.run_probe = saved

    def test_check_model_probes_again_after_expiry(self):
        import review
        saved = review.run_probe
        review.run_probe = lambda m: (0, "ok")
        try:
            st = {"model_down": {FLINT: 1000}, "model_probed": {FLINT: 900}}
            self.assertTrue(review.check_model(st, FLINT, 2000))
            self.assertNotIn(FLINT, st["model_down"])
        finally:
            review.run_probe = saved


class FallbackModelTest(unittest.TestCase):
    def test_cloud_up_keeps_cloud(self):
        from review import fallback_model
        self.assertEqual(fallback_model(FLINT, lambda m: True), FLINT)

    def test_cloud_down_local_up_uses_linuxbox(self):
        from review import fallback_model
        self.assertEqual(fallback_model(FLINT, lambda m: m == LOCAL), LOCAL)

    def test_hard_work_never_falls_back_to_the_local_model(self):
        from review import fallback_model, local_ok
        self.assertIsNone(fallback_model(FLINT, lambda m: m == LOCAL, allow_local=False))
        hard = "And cool capabilities or effects that shoot at the heroes; just make sure to consider the game balance"
        self.assertFalse(local_ok("Some of the enemies should have ranged attacks", hard))
        self.assertFalse(local_ok("x", hard + "\n\n## Local model plan\n1. Do it."), "a plan block does not make work easy")
        self.assertTrue(local_ok("write quips for the Matron", "Add some quips."))
        self.assertTrue(local_ok("Fix a typo in the shop label", ""))

    def test_cloud_down_free_up_uses_the_free_model(self):
        from review import fallback_model, TIERS
        free = TIERS["opencode"]["free"]
        self.assertEqual(free, "opencode/deepseek-v4.1-flash-free")  # free fallback (no OpenCode Go sub)
        self.assertEqual(fallback_model(FLINT, lambda m: m in (free, LOCAL)), free)

    def test_opencode_up_when_only_the_free_model_is_up(self):
        import review
        saved = review.check_model
        try:
            review.check_model = lambda st, m: m == review.TIERS["opencode"]["free"]
            self.assertTrue(review.opencode_up({}))
            review.check_model = lambda st, m: False
            self.assertFalse(review.opencode_up({}))
        finally:
            review.check_model = saved

    def test_both_down_is_none(self):
        from review import fallback_model
        self.assertIsNone(fallback_model(FLINT, lambda m: False))
        self.assertIsNone(fallback_model(LOCAL, lambda m: False))

    def test_dispatch_sends_opencode_work_to_linuxbox_when_flint_is_down(self):
        import review
        calls = []
        saved = review.check_model, review.linear, review.local_plan
        review.check_model = lambda st, m, now=None: m == LOCAL
        review.linear = lambda q, v, **k: calls.append(v) or {}
        review.local_plan = lambda title, desc, key="": "1. Do it."
        try:
            issue = {"identifier": "PLA-3", "id": "z", "title": "write quips for the Matron", "delegate": None,
                     "description": "Add some quips.", "state": {"type": "unstarted"}}
            review.dispatch([issue], {})
        finally:
            review.check_model, review.linear, review.local_plan = saved
        d = calls[-1]["d"]
        self.assertIn("[agent=opencode]", d)
        self.assertIn(f"[model={LOCAL}]", d)
        self.assertNotIn("flint", d)
        self.assertIn("Local model plan", d)

    def test_dispatch_sends_opencode_work_to_claude_when_both_down(self):
        import review
        calls = []
        saved = review.check_model, review.linear
        review.check_model = lambda st, m, now=None: False
        review.linear = lambda q, v, **k: calls.append(v) or {}
        try:
            issue = {"identifier": "PLA-3", "id": "z", "title": "write quips for the Matron", "delegate": None,
                     "description": "[agent=opencode] Add some quips.", "state": {"type": "unstarted"}}
            review.dispatch([issue], {})
        finally:
            review.check_model, review.linear = saved
        self.assertNotIn("opencode", calls[-1]["d"])
        self.assertIn("[model=sonnet]", calls[-1]["d"])

    def test_balance_pool_uses_opencode_when_either_model_is_up(self):
        import review
        saved = review.check_model
        try:
            review.check_model = lambda st, m, now=None: m == LOCAL
            self.assertTrue(review.opencode_ok({}))
            review.check_model = lambda st, m, now=None: False
            self.assertFalse(review.opencode_ok({}))
        finally:
            review.check_model = saved


LOG = """2026-11-12T14:09:00.000Z [INFO ] [x] noise
2026-11-12T14:10:00.875Z [ERROR] [EdgeWorker] Unhandled claude error: Error: OpenCode exited with code 1
2026-11-12T14:10:01.701Z [INFO ] [AgentSessionManager] {session=9f7127d0, platform=linear, issue=PLA-74} Session completed (subtype: error_during_execution)
2026-11-12T14:14:37.914Z [ERROR] [EdgeWorker] Unhandled claude error: Error: OpenCode exited with code 1
2026-11-12T14:24:45.337Z [INFO ] [AgentSessionManager] {session=e2dcc01c, platform=linear, issue=PLA-72} Session completed (subtype: success)
"""


RESTART_LOG = """2026-12-04T14:04:42.208Z [INFO ] [EdgeWorker] {session=aaabf094, issue=PLA-1080} Starting agent session for issue PLA-1080
2026-12-04T14:07:09.776Z [INFO ] [AgentSessionManager] {session=aaabf094, platform=linear, issue=PLA-1080} Session completed (subtype: success)
2026-12-04T14:08:44.642Z [INFO ] [EdgeWorker] {session=029ae63f, issue=PLA-1080} Starting agent session for issue PLA-1080
2026-12-04T14:08:50.000Z [INFO ] [EdgeWorker] {session=11111111, issue=PLA-7} Starting agent session for issue PLA-7
2026-12-04T14:09:00.000Z [INFO ] [AgentSessionManager] {session=11111111, platform=linear, issue=PLA-7} Session completed (subtype: success)
2026-12-04T14:09:15.146Z [INFO ] [CLI] 
Received SIGTERM, shutting down gracefully...
2026-12-04T14:20:00.000Z [INFO ] [EdgeWorker] {session=22222222, issue=PLA-9} Starting agent session for issue PLA-9
"""


class RestartKillTest(unittest.TestCase):
    now = 1796395200  # 2026-12-04T14:40:00Z

    def test_session_open_at_a_cyrus_sigterm_counts_as_killed(self):
        """PLA-1080 (2026-12-04): a Cyrus restart killed a fix round 30 s in; reroute waited an hour."""
        from review import restart_kills
        self.assertEqual(restart_kills(RESTART_LOG, self.now), {"PLA-1080"})

    def test_old_kills_are_ignored(self):
        from review import restart_kills
        self.assertEqual(restart_kills(RESTART_LOG, self.now + 7 * 3600), set())
        self.assertEqual(restart_kills("", self.now), set())


class CrashTest(unittest.TestCase):
    now = 1794493200  # 2026-11-12T14:20:00Z
    t1 = 1794492600 + 0  # 14:10:00Z

    def test_crash_is_paired_with_the_issue_that_follows(self):
        from review import opencode_crashes
        c = opencode_crashes(LOG, self.now)
        self.assertEqual([k for _, k in c], ["PLA-74", None])
        self.assertEqual(c[0][0], 1794492600)

    def test_old_crashes_are_ignored(self):
        from review import opencode_crashes
        self.assertEqual(opencode_crashes(LOG, self.now + 7200), [])
        self.assertEqual(opencode_crashes("", self.now), [])

    def test_crash_marks_the_issue_model_down_for_10_minutes_from_the_crash(self):
        from review import mark_crashed
        st = {}
        mark_crashed(st, [(1000, "PLA-74")], {"PLA-74": f"[agent=opencode] [model={LOCAL}] x"})
        self.assertEqual(st["model_down"], {LOCAL: 1600})

    def test_crash_with_unknown_issue_marks_the_exec_cloud_model(self):
        from review import mark_crashed
        st = {}
        mark_crashed(st, [(1000, None), (1000, "PLA-9")], {"PLA-9": "[model=sonnet] x"})
        self.assertEqual(st["model_down"], {FLINT: 1600})

    def test_second_crash_in_12_hours_keeps_the_model_down_6_hours(self):
        # a tool-schema crash kills every session but passes the plain probe (3 crashes in 9 h on one day)
        from review import mark_crashed
        st, d = {}, {"PLA-1": f"[model={LOCAL}] x", "PLA-2": f"[model={LOCAL}] x"}
        mark_crashed(st, [(1000, "PLA-1")], d)
        mark_crashed(st, [(1000, "PLA-1")], d)  # the same crash seen again on the next pass
        self.assertEqual(st["model_down"][LOCAL], 1600)
        mark_crashed(st, [(10000, "PLA-2")], d)
        self.assertEqual(st["model_down"][LOCAL], 10000 + 6 * 3600)
        st2 = {"oc_crashes": {LOCAL: [1000]}}
        mark_crashed(st2, [(1000 + 13 * 3600, "PLA-2")], d)  # older than 12 h: a single crash again
        self.assertEqual(st2["model_down"][LOCAL], 1000 + 13 * 3600 + 600)

    def test_unsupported_schema_crash_holds_the_model_a_week(self):
        # Dec 24-30: the free cloud model crashed on every start ("Recursive JSON schemas are not currently
        # supported"); each hold ran out and the next card crashed again (10 crashes in 6 days)
        import review
        t = 1794492600
        log = ("2026-11-12T14:10:00.875Z [ERROR] [EdgeWorker] Unhandled claude error: Error: OpenCode exited with code 1: x\n"
               'timestamp=2026-11-12T14:10:00.700Z level=ERROR run=1 message="Failed to drain Session" '
               'cause="AI.Error: Recursive JSON schemas are not currently supported\n'
               "2026-11-12T14:10:01.701Z [INFO ] [AgentSessionManager] {session=9f, platform=linear, issue=PLA-74} "
               "Session completed (subtype: error_during_execution)\n")
        st, d = {}, [{"identifier": "PLA-74", "description": f"[agent=opencode] [model={FLINT}] x"}]
        with mock.patch.object(review, "read_cyrus_log", return_value=log):
            review.refresh_crashes(st, d, now=t + 60)
        self.assertEqual(st["model_down"][FLINT], t + 7 * 24 * 3600)
        st2 = {}
        with mock.patch.object(review, "read_cyrus_log", return_value=LOG):  # a plain crash: 10 minutes
            review.refresh_crashes(st2, d, now=t + 60)
        self.assertEqual(st2["model_down"][FLINT], t + 600)

    def test_third_crash_in_24_hours_keeps_the_model_down_24_hours(self):
        # Dec 25-26: the tool-schema crash came back after each 6 h hold (crashes at 22:35, 07:36, 11:25)
        from review import mark_crashed
        st, d = {"oc_crashes": {LOCAL: [1000, 1000 + 9 * 3600]}}, {"PLA-3": f"[model={LOCAL}] x"}
        t = 1000 + 13 * 3600
        mark_crashed(st, [(t, "PLA-3")], d)
        self.assertEqual(st["model_down"][LOCAL], t + 24 * 3600)

    def test_new_lane_sees_crashes_from_the_last_12_hours(self):
        # a new lane started with empty state, missed a crash 4 h old that held the model on every other lane,
        # and sent its first issue into the broken model (Dec 26)
        import review
        st = {}
        issues = [{"identifier": "PLA-74", "description": f"[model={LOCAL}] x"}]
        with mock.patch.object(review, "read_cyrus_log", return_value=LOG):
            review.refresh_crashes(st, issues, now=self.now + 4 * 3600)
        self.assertEqual(st["oc_crashes"][LOCAL], [1794492600])

    def test_crash_never_shortens_a_longer_quota_mark(self):
        from review import mark_crashed
        st = {"model_down": {FLINT: 90000}}
        mark_crashed(st, [(1000, None)], {})
        self.assertEqual(st["model_down"][FLINT], 90000)

    def test_session_ends_keep_the_latest_per_issue(self):
        from review import session_ends
        e = session_ends(LOG + "2026-11-12T14:30:00.000Z [INFO ] [AgentSessionManager] {session=a, platform=linear, issue=PLA-74} Session completed (subtype: success)\n")
        self.assertEqual(e["PLA-74"], (1794493800, "success"))
        self.assertEqual(e["PLA-72"][1], "success")


class RetryCrashedTest(unittest.TestCase):
    desc = f"[agent=opencode] [model={FLINT}]\n\nWrite quips."
    end = (5000, "error_during_execution")

    def retry(self, **kw):
        from review import retry_model
        args = dict(desc=self.desc, has_pr=False, end=self.end, retried_at=0, now=6000, is_up=lambda m: m == LOCAL)
        args.update(kw)
        return retry_model(**args)

    def test_crashed_opencode_issue_moves_to_the_local_model(self):
        self.assertEqual(self.retry(), LOCAL)

    def test_nothing_up_moves_to_sonnet(self):
        self.assertEqual(self.retry(is_up=lambda m: False), "sonnet")

    def test_healthy_model_is_retried_as_is(self):
        self.assertEqual(self.retry(is_up=lambda m: True), FLINT)

    def test_crashed_hard_issue_goes_to_claude_not_the_local_model(self):
        hard = f"[agent=opencode] [model={LOCAL}]\n\nEnemies get ranged attacks; consider game balance.\n\n## Local model plan\n1. x"
        self.assertEqual(self.retry(desc=hard), "sonnet")

    def test_no_retry_when_not_due(self):
        self.assertIsNone(self.retry(has_pr=True))
        self.assertIsNone(self.retry(end=(5000, "success")))
        self.assertIsNone(self.retry(end=None))
        self.assertIsNone(self.retry(desc="[agent=codex] x"))
        self.assertIsNone(self.retry(retried_at=5500), "already retried after the crash")
        self.assertIsNone(self.retry(retried_at=4000, now=4000 + 3000), "at most once an hour")

    def test_retried_again_when_a_newer_crash_comes_after_an_hour(self):
        self.assertEqual(self.retry(retried_at=1000, end=(5000, "error_during_execution"), now=1000 + 3601), LOCAL)

    def test_retag_replaces_escaped_or_plain_model_tag(self):
        from review import retag_model
        self.assertEqual(retag_model(self.desc, LOCAL), f"[agent=opencode] [model={LOCAL}]\n\nWrite quips.")
        self.assertEqual(retag_model("\\[agent=opencode\\] \\[model=x/y\\] t", LOCAL), f"\\[agent=opencode\\] [model={LOCAL}] t")
        self.assertEqual(retag_model("[agent=opencode] t", LOCAL), f"[model={LOCAL}]\n\n[agent=opencode] t")

    def test_no_retry_for_a_crash_older_than_6_hours(self):
        self.assertIsNone(self.retry(end=(5000, "error_during_execution"), now=5000 + 7 * 3600))

    def test_retry_crashed_retags_comments_and_remembers(self):
        import review
        issue = {"identifier": "PLA-74", "id": "i", "title": "t", "description": self.desc,
                 "state": {"type": "started"}, "inverseRelations": {"nodes": []}}
        posted, saved = [], (review.read_cyrus_log, review.check_model, review.linear, review.comment, review.local_plan)
        review.read_cyrus_log = lambda: LOG
        review.check_model = lambda st, m, now=None: m == LOCAL
        review.linear = lambda q, v, **k: posted.append(("linear", v))
        review.comment = lambda i, b, as_owner=False: posted.append(("comment", b, as_owner))
        review.local_plan = lambda title, desc, key="": "1. Do it."
        st = {}
        try:
            review.retry_crashed(st, [], [issue], now=1794492600 + 120)
            review.retry_crashed(st, [], [issue], now=1794492600 + 240)
        finally:
            review.read_cyrus_log, review.check_model, review.linear, review.comment, review.local_plan = saved
        self.assertEqual(len(posted), 2, "once per issue per hour")
        self.assertIn(f"[model={LOCAL}]", posted[0][1]["d"])
        self.assertIn("Local model plan", posted[0][1]["d"])
        self.assertEqual(posted[1][0], "comment")
        self.assertTrue(posted[1][1].startswith(f"@examplefactory The OpenCode model was out of quota, so this run uses {LOCAL}. "
                                                "Follow the issue description."))
        self.assertIn("Write quips.", posted[1][1])
        self.assertNotIn("[agent=", posted[1][1])
        self.assertTrue(posted[1][2])
        self.assertIn("PLA-74", st["oc_retried"])

    def run_retry(self, log=LOG, live=None, title="t"):
        import review
        issue = {"identifier": "PLA-74", "id": "i", "title": title, "description": self.desc,
                 "state": {"type": "started"}, "inverseRelations": {"nodes": []}}
        posted, killed = [], []
        with mock.patch.object(review, "read_cyrus_log", lambda: log), \
                mock.patch.object(review, "check_model", lambda st, m, now=None: m == LOCAL), \
                mock.patch.object(review, "linear", lambda q, v, **k: posted.append(v)), \
                mock.patch.object(review, "comment", lambda i, b, as_owner=False: posted.append(b)), \
                mock.patch.object(review, "local_plan", lambda title, desc, key="": "1. Do it."), \
                mock.patch.object(review, "opencode_pids", lambda out, key: [42]), \
                mock.patch.object(review, "sh", lambda *a, **k: mock.Mock(stdout="")), \
                mock.patch.object(review.os, "kill", lambda pid, sig: killed.append(pid)):
            review.retry_crashed({}, [], [issue], now=1794492600 + 120, live=live or ())
        return posted, killed

    def test_retry_crashed_acts_on_a_dead_session(self):
        posted, killed = self.run_retry()
        self.assertTrue(posted)
        self.assertEqual(killed, [42])

    def test_retry_crashed_skips_a_live_session(self):
        self.assertEqual(self.run_retry(live={"PLA-74"}), ([], []))

    def test_retry_crashed_skips_a_session_restarted_after_the_error(self):
        log = LOG + ("2026-11-12T14:12:00.000Z [INFO ] [EdgeWorker] {session=bbb, issue=PLA-74} "
                     "Starting agent session for issue PLA-74\n")
        self.assertEqual(self.run_retry(log=log), ([], []))

    def test_retry_crashed_skips_an_owner_held_issue(self):
        self.assertEqual(self.run_retry(title="Fix it (owner)"), ([], []))


class RunProbeTest(unittest.TestCase):
    def run_with(self, model, exc):
        import review
        saved = review.sh
        def boom(*a, **k):
            raise exc
        review.sh = boom
        try:
            return review.run_probe(model)
        finally:
            review.sh = saved

    def test_local_model_never_runs_a_generation(self):
        import review
        saved = review.sh, review.opencode_config
        review.sh = lambda *a, **k: self.fail("local models must not generate")
        review.opencode_config = lambda: {}
        try:
            rc, out = review.run_probe("lmstudio/qwen")
        finally:
            review.sh, review.opencode_config = saved
        self.assertEqual(rc, 1)
        self.assertIn("no baseURL in opencode config", out)

    def test_cloud_model_that_times_out_is_a_failure(self):
        rc, _ = self.run_with(FLINT, subprocess.TimeoutExpired("opencode", 120))
        self.assertEqual(rc, 1)


class LMStudioProbeTest(unittest.TestCase):
    SAMPLE = json.dumps({"object": "list", "data": [{"id": "unsloth/qwen3.8-27b"}, {"id": "flint"}]})
    CFG = {"providers": {
        "linuxbox": {"settings": {"baseURL": "http://lm.test/v1"},
                     "models": {"linuxbox-qwen-27b-ud": {"modelID": "unsloth/qwen3.8-27b"}}},
        "bonsai": {"options": {"baseURL": "http://bonsai.test/v1"},
                   "models": {"bonsai-8b": {"modelID": "bonsai-8b-mlx"}}},
    }}

    def test_model_listed_by_exact_id(self):
        from review import lmstudio_has_model
        self.assertTrue(lmstudio_has_model(self.SAMPLE, "unsloth/qwen3.8-27b"))
        self.assertTrue(lmstudio_has_model(self.SAMPLE, "flint"))

    def test_substring_of_listed_id_is_not_listed(self):
        from review import lmstudio_has_model
        self.assertFalse(lmstudio_has_model(self.SAMPLE, "qwen3.8-27b"))
        self.assertFalse(lmstudio_has_model('{"data": [{"id": "flint-2"}]}', "flint"))

    def test_missing_model_or_bad_json_is_not_listed(self):
        from review import lmstudio_has_model
        self.assertFalse(lmstudio_has_model(self.SAMPLE, "linuxbox-qwen-27b-ud"))
        self.assertFalse(lmstudio_has_model("<html>down</html>", "flint"))

    def test_factory_key_maps_to_lm_studio_id_from_config(self):
        from review import lmstudio_model_id
        self.assertEqual(lmstudio_model_id("linuxbox/linuxbox-qwen-27b-ud", self.CFG), "unsloth/qwen3.8-27b")
        self.assertEqual(lmstudio_model_id("bonsai/bonsai-8b", self.CFG), "bonsai-8b-mlx")
        self.assertEqual(lmstudio_model_id("linuxbox/other", self.CFG), "other")

    def test_base_url_from_options_or_settings(self):
        from review import provider_base_url
        self.assertEqual(provider_base_url(self.CFG, "linuxbox"), "http://lm.test/v1")
        self.assertEqual(provider_base_url(self.CFG, "bonsai"), "http://bonsai.test/v1")
        self.assertIsNone(provider_base_url(self.CFG, "lmstudio"))

    def patched(self, texts=None, fetch_error=None):
        import review
        self.fetched = []
        saved = review.sh, review.opencode_config, review.fetch_lmstudio_models
        def fetch(base):
            self.fetched.append(base)
            if fetch_error:
                raise fetch_error
            return texts[base]
        review.sh = lambda *a, **k: self.fail("must not generate a reply on a local model")
        review.opencode_config = lambda: self.CFG
        review.fetch_lmstudio_models = fetch
        return saved

    def restore(self, saved):
        import review
        review.sh, review.opencode_config, review.fetch_lmstudio_models = saved

    def test_check_model_probes_linuxbox_over_http(self):
        import review
        saved = self.patched(texts={"http://lm.test/v1": self.SAMPLE})
        try:
            st = {}
            self.assertTrue(review.check_model(st, "linuxbox/linuxbox-qwen-27b-ud", 1000))
            self.assertNotIn("linuxbox/linuxbox-qwen-27b-ud", st.get("model_down", {}))
            self.assertEqual(self.fetched, ["http://lm.test/v1"])
        finally:
            self.restore(saved)

    def test_check_model_probes_other_local_provider_at_its_own_base_url(self):
        import review
        listed = json.dumps({"data": [{"id": "bonsai-8b-mlx"}]})
        saved = self.patched(texts={"http://bonsai.test/v1": listed})
        try:
            st = {}
            self.assertTrue(review.check_model(st, "bonsai/bonsai-8b", 1000))
            self.assertEqual(self.fetched, ["http://bonsai.test/v1"])
        finally:
            self.restore(saved)

    def test_unlisted_local_model_is_down_for_10_minutes(self):
        import review
        saved = self.patched(texts={"http://lm.test/v1": json.dumps({"data": [{"id": "flint"}]})})
        try:
            st = {}
            self.assertFalse(review.check_model(st, LOCAL, 1000))
            self.assertEqual(st["model_down"][LOCAL], 1000 + 600)
        finally:
            self.restore(saved)

    def test_unreachable_local_model_is_down_for_10_minutes(self):
        import review
        saved = self.patched(fetch_error=OSError("timed out"))
        try:
            st = {}
            self.assertFalse(review.check_model(st, LOCAL, 1000))
            self.assertEqual(st["model_down"][LOCAL], 1000 + 600)
        finally:
            self.restore(saved)

    def test_local_provider_missing_from_config_is_down_without_fetch(self):
        import review
        saved = self.patched(texts={})
        try:
            st = {}
            self.assertFalse(review.check_model(st, "lmstudio/qwen3", 1000))
            self.assertEqual(st["model_down"]["lmstudio/qwen3"], 1000 + 600)
            self.assertEqual(self.fetched, [])
            rc, out = review.run_probe("lmstudio/qwen3")
            self.assertIn("no baseURL in opencode config", out)
        finally:
            self.restore(saved)


class WithSpecTests(unittest.TestCase):
    def test_appends_issue_description_after_comment(self):
        out = with_spec("@examplefactory Start now.", "  Build the teleport.\n")
        self.assertEqual(out, "@examplefactory Start now.\n\n---\nIssue description (also in .factory/ISSUE.md):\n\nBuild the teleport.\n\n---\n" + _review.PR_LINT_RULE)

    def test_empty_description_leaves_body_unchanged(self):
        self.assertEqual(with_spec("@examplefactory Start now.", None), "@examplefactory Start now.")
        self.assertEqual(with_spec("@examplefactory Start now.", " \n"), "@examplefactory Start now.")

    def test_strips_routing_tags_from_appended_copy(self):
        out = with_spec("@examplefactory Start.", "[agent=claude] [model=opus]\n\nBuild it")
        self.assertNotIn("[agent=", out)
        self.assertNotIn("[model=", out)
        self.assertIn("\nBuild it\n", out)
        self.assertTrue(out.startswith("@examplefactory Start."))


class UsageLimitRetryTests(unittest.TestCase):
    CHI = zoneinfo.ZoneInfo("America/Chicago")

    def at(self, hour, minute=0, day=12):
        return datetime.datetime(2026, 11, day, hour, minute, tzinfo=self.CHI).timestamp()

    def test_reset_time_is_parsed_in_chicago_time(self):
        created = self.at(9, 0)
        body = "You've hit your usage limit. Try again at 9:46 AM."
        self.assertEqual(limit_reset(body, created), self.at(9, 46))
        self.assertEqual(limit_reset("usage limit. try again at 1:05 pm", created), self.at(13, 5))
        self.assertEqual(limit_reset("usage limit. try again at 12:15 AM", self.at(23, 0)), self.at(0, 15, day=13))

    def test_reset_time_before_comment_time_means_next_day(self):
        self.assertEqual(limit_reset("usage limit. try again at 9:46 AM", self.at(22, 0)), self.at(9, 46, day=13))

    def test_no_reset_time_assumes_one_hour(self):
        self.assertEqual(limit_reset("You've hit your usage limit.", self.at(9, 0)), self.at(10, 0))

    def test_only_limit_messages_count(self):
        self.assertIsNone(limit_reset("Done. Pull request opened.", self.at(9, 0)))
        self.assertIsNone(limit_reset("@examplefactory The usage limit has reset. Continue.", self.at(9, 0)))

    def test_retry_due_after_reset_once_per_comment(self):
        body, created = "usage limit. try again at 9:46 AM", self.at(9, 0)
        self.assertFalse(limit_retry_due(body, created, "c1", [], self.at(9, 30)))
        self.assertTrue(limit_retry_due(body, created, "c1", [], self.at(9, 46)))
        self.assertFalse(limit_retry_due(body, created, "c1", ["c1"], self.at(10, 0)))

    def test_claude_issue_moves_to_codex_with_model_tag(self):
        out = to_codex("[agent=claude]\n[model=sonnet]\n\nBuild it.")
        self.assertEqual(builder_for(out), "codex")
        self.assertEqual(desc_model(out), TIERS["codex"]["exec"])
        self.assertIn("Build it.", out)


QUOTA_TEXT = "error: Individual quota reached. Upgrade for more. Resets in 93h45m46s."


class AgyQuotaResetTest(unittest.TestCase):
    def test_reset_time_with_hours_minutes_seconds(self):
        from review import agy_reset_seconds
        self.assertEqual(agy_reset_seconds(QUOTA_TEXT), 93 * 3600 + 45 * 60 + 46)

    def test_reset_time_with_minutes_and_seconds(self):
        from review import agy_reset_seconds
        self.assertEqual(agy_reset_seconds("Resets in 12m3s"), 723)

    def test_no_reset_time_is_none(self):
        from review import agy_reset_seconds
        self.assertIsNone(agy_reset_seconds("error: Individual quota reached."))
        self.assertIsNone(agy_reset_seconds("Resets in"))


class AgyDownUntilTest(unittest.TestCase):
    def stub_probe(self, text):
        import review
        calls, saved = [], review.probe
        saved_siblings = review.sibling_states
        review.sibling_states = lambda: []  # never read the live factory's state files
        self.addCleanup(setattr, review, "sibling_states", saved_siblings)

        def fake(args, cwd, input=None, seen=None):
            calls.append(args)
            if seen is not None:
                seen["text"] = text
            return False, None
        review.probe = fake
        self.addCleanup(setattr, review, "probe", saved)
        return calls

    def stub_probe_by_model(self, texts):
        import review
        calls, saved = [], review.probe
        saved_siblings = review.sibling_states
        review.sibling_states = lambda: []  # never read the live factory's state files
        self.addCleanup(setattr, review, "sibling_states", saved_siblings)

        def fake(args, cwd, input=None, seen=None):
            calls.append(args)
            text = texts.get(args[args.index("--model") + 1], "")
            if seen is not None:
                seen["text"] = text
            return text == "ok", None
        review.probe = fake
        self.addCleanup(setattr, review, "probe", saved)
        return calls

    def test_one_model_out_of_quota_falls_back_to_the_other(self):
        """2026-11-27: Hydrogen hit a 132 h quota while Neon still worked; the factory marked all of Antigravity
        down and moved art to Opus."""
        import review
        self.stub_probe_by_model({"gemini-helium": QUOTA_TEXT, "gemini-4-neon": "ok"})
        st = {}
        self.assertTrue(review.agy_ok(st, now=1000))
        self.assertNotIn("agy_down_until", st)
        self.assertEqual(review.agy_live_model(st, "gemini-helium", now=1000), "gemini-4-neon")
        self.assertEqual(review.agy_live_model(st, "gemini-4-neon", now=1000), "gemini-4-neon")

    def test_both_models_out_of_quota_is_down(self):
        import review
        self.stub_probe_by_model({"gemini-helium": QUOTA_TEXT, "gemini-4-neon": QUOTA_TEXT})
        st = {}
        self.assertFalse(review.agy_ok(st, now=1000))
        self.assertIn("agy_down_until", st)

    def test_known_spent_model_error_in_other_models_job_changes_nothing(self):
        """2026-11-27: a Neon job's helper task ran on Hydrogen and logged Hydrogen's quota error (same reset);
        the factory then marked all of Antigravity down."""
        import review
        reset = 1000 + 93 * 3600 + 45 * 60 + 46
        st = {"agy_model_down": {"gemini-helium": reset}}
        review.note_agy_quota(st, QUOTA_TEXT, now=1000, model="gemini-4-neon")
        self.assertNotIn("agy_down_until", st)
        self.assertNotIn("gemini-4-neon", st["agy_model_down"])

    def test_job_quota_error_marks_only_its_model(self):
        import review
        st = {}
        review.note_agy_quota(st, QUOTA_TEXT, now=1000, model="gemini-helium")
        self.assertNotIn("agy_down_until", st)
        self.assertEqual(review.agy_live_model(st, "gemini-helium", now=1000), "gemini-4-neon")
        self.assertEqual(review.agy_live_model(st, "gemini-helium", now=10**9), "gemini-helium")

    def test_probe_runs_a_tool(self):
        """2026-11-27: Neon answered a chat-only probe, but every job that ran a tool hit the shared quota."""
        import review
        calls = self.stub_probe("")
        review.agy_ok({}, now=1000)
        self.assertIn("Run: pwd", calls[0][calls[0].index("-p") + 1])

    def test_old_outage_is_probed_again_each_hour(self):
        """2026-12-09: a stale 75 h reset kept Antigravity out of reviews, but Hydrogen answered ok again."""
        import review
        self.stub_probe_by_model({"gemini-helium": "ok", "gemini-4-neon": QUOTA_TEXT})
        now = time.time()
        st = {"agy_down_until": now + 10**6, "agy_model_down": {"gemini-helium": now + 10**6},
              "antigravity_checked": now - 4000, "antigravity-alt_checked": now - 4000}
        self.assertTrue(review.agy_ok(st, now=now))
        self.assertNotIn("agy_down_until", st)

    def test_known_outage_skips_the_probe(self):
        from review import agy_ok
        calls = self.stub_probe("")
        self.assertFalse(agy_ok({"agy_down_until": 2000}, now=1000))
        self.assertEqual(calls, [])

    def test_quota_text_sets_down_until_with_margin(self):
        from review import agy_ok
        self.stub_probe(QUOTA_TEXT)
        st = {}
        self.assertFalse(agy_ok(st, now=1000))
        self.assertEqual(st["agy_down_until"], 1000 + 93 * 3600 + 45 * 60 + 46 + 60)

    def test_probe_has_short_print_timeout(self):
        from review import agy_ok
        calls = self.stub_probe("")
        agy_ok({}, now=1000)
        self.assertEqual(calls[0][calls[0].index("--print-timeout") + 1], "2m")

    def test_expired_outage_probes_again(self):
        from review import agy_ok
        calls = self.stub_probe("")
        agy_ok({"agy_down_until": 500}, now=1000)
        self.assertEqual(len(calls), 1)


    def test_expired_outage_ignores_a_cached_down_probe(self):
        # 2026-11-18: quota reset in 5 min, but the cached failed probe kept Antigravity "down"
        # for 30 min, so PR #302's fix round sat idle.
        import time as _t
        from review import agy_ok
        calls = self.stub_probe("")
        st = {"agy_down_until": 500, "antigravity_ok": False, "antigravity_checked": _t.time() - 60}
        agy_ok(st, now=1000)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("agy_down_until", st, "an outage is checked once, after it ends")


class LatestCommentTests(unittest.TestCase):
    def test_picks_newest_by_created_at_not_list_order(self):
        import review
        nodes = [{"id": "b", "createdAt": "2026-11-12T20:16:36.246Z"},
                 {"id": "a", "createdAt": "2026-11-12T18:56:32.207Z"}]
        self.assertEqual(review.latest_comment(nodes)["id"], "b")


class StatusParseTests(unittest.TestCase):
    def test_error_object_or_bad_json_means_no_statuses(self):
        from review import our_statuses, STATUS
        self.assertEqual(our_statuses('{"message": "Not Found", "status": "404"}'), [])
        self.assertEqual(our_statuses("not json"), [])
        self.assertEqual(our_statuses(""), [])
        ours = {"context": STATUS, "state": "success"}
        self.assertEqual(our_statuses(json.dumps([ours, {"context": "other"}])), [ours])


class TargetedRunnerTests(unittest.TestCase):
    def test_the_factorys_own_test_run_does_not_wait_for_the_swift_lock(self):
        """The run has a time limit: a wait behind a builder's solver run would be reported as a failed test."""
        self.assertEqual(_review.targeted_runner("/tmp")('printf %s "$SWIFT_LOCK_HELD"').stdout, "1")

    def test_the_factorys_own_test_run_goes_first_for_the_simulator_lock(self):
        """Five builders kept taking the simulator lock; a review waited 40 min three times and never ran its tests."""
        self.assertEqual(_review.targeted_runner("/tmp")('printf %s "$SIM_LOCK_PRIORITY"').stdout, "1")


if __name__ == "__main__":
    unittest.main()


class QuestionDueTests(unittest.TestCase):
    def c(self, body, mins_ago, who="Example Factory"):
        import review
        t = time.time() - mins_ago * 60
        return {"id": "x", "body": body, "user": {"name": who},
                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))}

    def test_agent_question_without_pr_waits_for_owner(self):
        import review
        self.assertTrue(review.question_due(self.c("Done some. May I stop that server?", 15), False, False, time.time()))

    def test_not_due_when_pr_exists_running_fresh_or_not_a_question(self):
        import review
        now = time.time()
        self.assertFalse(review.question_due(self.c("May I?", 15), True, False, now))
        self.assertFalse(review.question_due(self.c("May I?", 15), False, True, now))
        self.assertFalse(review.question_due(self.c("May I?", 2), False, False, now))
        self.assertFalse(review.question_due(self.c("All done.", 15), False, False, now))
        self.assertFalse(review.question_due(self.c("May I?", 15, who="Some Owner"), False, False, now))


class ReviewPendingMarkTests(unittest.TestCase):
    """2026-11-27: Apptwo PR #10 (money path) was marked ready while its builder still ran; it had no factory
    status, so it looked done in Linear, and the owner merged it before review."""
    def pr(self, draft=False):
        return {"isDraft": draft, "headRefName": "examplefactory/pla-818-x", "body": "", "title": "PLA-818: x"}

    def test_ready_pr_with_no_status_gets_a_waiting_mark(self):
        import review
        self.assertTrue(review.pending_mark_due(self.pr(), []))

    def test_no_mark_on_drafts_or_reviewed_heads(self):
        import review
        self.assertFalse(review.pending_mark_due(self.pr(draft=True), []))
        self.assertFalse(review.pending_mark_due(self.pr(), [{"state": "success", "description": "claude: pass"}]))

    def test_waiting_mark_does_not_count_as_reviewed(self):
        import review
        st = {"state": "pending", "description": review.PENDING_MARK, "updated_at": "2026-11-27T22:00:00Z"}
        self.assertFalse(review.reviewed_recently(st, "2026-11-27T22:01:00Z"))

    def test_waiting_mark_says_do_not_merge(self):
        import review
        self.assertIn("do not merge", review.PENDING_MARK.lower())


class MergedDuringReviewTests(unittest.TestCase):
    def test_findings_reach_the_issue_when_pr_merged_during_review(self):
        import review
        sent = []
        with mock.patch.object(review, "comment", lambda iid, text, as_owner=False: sent.append(text)):
            review.report_merged_during_review(7, "iid", "**Adversarial review (claude): FAIL**\n- blocker x")
        self.assertEqual(len(sent), 1)
        self.assertIn("merged before", sent[0])
        self.assertIn("blocker x", sent[0])


class AgentTmpTests(unittest.TestCase):
    def test_scratch_build_folders_in_tmp_are_agent_tmp(self):
        """2026-11-27: the disk fell to 5 GB free; /tmp held 13 GB of agent DerivedData and capture folders
        (appone-dd-main-pro, duotest-dd, rep124, m6duo.xcresult) that the pla-only rule never cleaned."""
        import review
        for n in ["appone-dd-main-pro", "appone-preview-duo-clips", "duotest-dd", "dd-duo", "rep124",
                  "appfive-rep090-shots", "apptwo-shots", "appone-android-preview-clips", "m6duo.xcresult", "pla784cap"]:
            self.assertTrue(review.is_agent_tmp(n), n)
        for n in ["claude-501", "com.apple.launchd.X", "powerlog", "appone-sim-test.lock", "mac-xcode.lock"]:
            self.assertFalse(review.is_agent_tmp(n), n)


class AutoMergeTests(unittest.TestCase):
    def f(self, path, n=1):
        return {"path": path, "additions": n, "deletions": 0}

    def test_store_code_in_other_projects_waits_for_owner(self):
        """2026-11-27: RISK matched only Appone/ paths; Apptwo's $1.99 unlock code would have merged by itself."""
        from review import auto_merge_ok
        for path in ["Store/StoreModel.swift", "App/PurchaseManager.swift", "Apptwo.storekit",
                     "App/Apptwo.entitlements", "android/app/src/main/java/x/BillingClient.kt"]:
            self.assertFalse(auto_merge_ok([self.f(path)]), path)
        self.assertTrue(auto_merge_ok([self.f("Core/Board.swift")]))

    def test_big_pr_merges(self):
        from review import auto_merge_ok
        self.assertTrue(auto_merge_ok([self.f(f"Appone/F{i}.swift", 500) for i in range(40)]))

    def test_audio_waits_for_the_owner_to_listen(self):
        from review import auto_merge_ok
        self.assertFalse(auto_merge_ok([self.f("Appone/Feel.swift"), self.f("Appone/Audio/hit-enemyCargoOx-0.caf")]))

    def test_step_plan_do_not_merge_does_not_hold_the_merge(self):
        """A step plan for a local model says "Do not merge." to the builder; that is no owner hold (Dec 16)."""
        from review import auto_merge_ok, with_local_plan
        desc = with_local_plan("Rerun the solver tests.", "brainiac/model", "7. Open the PR. Do not merge.")
        self.assertTrue(auto_merge_ok([self.f("docs/testing/critical-paths.md")], desc))
        self.assertFalse(auto_merge_ok([self.f("docs/a.md")], "Do not merge.\n\n" + desc))

    def test_owner_look_before_merge_holds_the_merge(self):
        from review import auto_merge_ok  # PR #506 merged although its issue said to show the owner first
        for desc in ["Show the owner a screenshot before merge.", "Owner: please look before merge.",
                     "The owner playtests before merge.", "Show the owner the video before merge."]:  # PR #526
            self.assertFalse(auto_merge_ok([self.f("Appone/StartView.swift")], desc), desc)
        self.assertTrue(auto_merge_ok([self.f("Appone/StartView.swift")], "The owner plays it in TestFlight."))

    def test_agent_simulators_go_once_their_session_ends(self):
        from review import agent_sims  # PLA-551 left a booted "PLA-551 tmp Duo"; four sims pushed load past 900
        devices = {"devices": {"rt": [
            {"name": "PLA-551 tmp Duo", "udid": "A"}, {"name": "pla-600 Duo", "udid": "B"},
            {"name": "iPhone Duo", "udid": "C"}, {"name": "iPhone 17 Pro", "udid": "D"}]}}
        self.assertEqual(agent_sims(devices, {"PLA-600"}), ["A"])

    def test_risky_paths_do_not_merge(self):
        from review import auto_merge_ok
        for path in ["Appone/Store.swift", "Appone/PurchaseView.swift", "Appone/Appone.storekit",
                     "Appone/ApponeDebug.entitlements", "AGENTS.md", "CLAUDE.md"]:
            self.assertFalse(auto_merge_ok([self.f("Appone/A.swift"), self.f(path)]), path)

    def test_build_scripts_and_product_docs_merge_by_themselves(self):
        from review import auto_merge_ok  # owner (Nov 13): "I hate the gates for me; make them smaller"
        for path in ["project.yml", "scripts/gate.sh", "PRD.md", "docs/architecture.md"]:
            self.assertTrue(auto_merge_ok([self.f(path)]), path)

    def test_arbiter_crash_retries_twice_before_the_owner(self):
        from review import arbiter_retry
        st = {"arbitrated": ["abc"]}
        self.assertTrue(arbiter_retry(st, "abc"))
        self.assertNotIn("abc", st["arbitrated"], "a retry must let the arbiter run again on this head")
        st["arbitrated"].append("abc")
        self.assertTrue(arbiter_retry(st, "abc"))
        st["arbitrated"].append("abc")
        self.assertFalse(arbiter_retry(st, "abc"))

    def test_arbiter_sends_only_money_and_data_loss_to_the_owner(self):
        from review import arbiter_prompt
        text = arbiter_prompt("PLA-1", "spec", 5, ["review"])
        self.assertIn("owner: only for money or purchases, or data loss risk", text)
        self.assertNotIn("art-direction", text)

    def test_issue_that_says_do_not_merge_goes_to_the_owner(self):
        from review import auto_merge_ok
        files = [self.f("site/index.html")]
        self.assertFalse(auto_merge_ok(files, "- [ ] Open a PR. Do not merge. Do not deploy."))
        self.assertTrue(auto_merge_ok(files, "Build the site."))

    def test_issue_that_says_the_owner_merges_goes_to_the_owner(self):
        # PR #305 (PLA-338, save reset) merged by itself: its issue said "the PR waits for the owner to merge".
        from review import auto_merge_ok
        files = [self.f("Sources/GameCore/Profile.swift")]
        for desc in ("Save-data change: the PR waits for the owner to merge.",
                     "The PR will still wait for the owner to merge.",
                     "Touches save data: the PR waits for the owner to merge.", "Owner must merge this."):
            self.assertFalse(auto_merge_ok(files, desc), desc)
        self.assertTrue(auto_merge_ok(files, "The owner asked for this."))

    def test_risky_path_in_docs_or_tests_still_counts(self):
        from review import auto_merge_ok
        self.assertTrue(auto_merge_ok([self.f("docs/HANDOFF.md"), self.f("ApponeTests/A.swift")]))

    def test_red_main_pauses_merges_except_fix_pr(self):
        from review import merge_paused
        self.assertFalse(merge_paused({}, "examplefactory/pla-7-x"))
        self.assertFalse(merge_paused({"main_red": None}, "examplefactory/pla-7-x"))
        red = {"main_red": {"sha": "abc", "issue": "PLA-9"}}
        self.assertTrue(merge_paused(red, "examplefactory/pla-7-x"))
        self.assertFalse(merge_paused(red, "examplefactory/pla-9-fix-main"))


class ArbiterTests(unittest.TestCase):
    def test_unreadable_answer_keeps_the_output_tail(self):
        """Two PRs (Dec 12): the arbiter failed in 5 s on every head and the log said only
        "gave no answer", so nobody could see why (AGENTS.md: a check that cannot run must say so)."""
        from review import parse_arbiter, ARBITER_OWNER
        v = parse_arbiter("Error: hit your weekly limit")
        self.assertTrue(v["reason"].startswith(ARBITER_OWNER["reason"]))
        self.assertIn("hit your weekly limit", v["reason"])

    def test_parse_good_json_takes_the_last_object(self):
        from review import parse_arbiter
        text = 'Thinking {"decision": "fix"} more.\n{"decision": "merge", "reason": "minor", "followups": [{"title": "T", "text": "x"}], "fix": "", "breaks_main": false}'
        v = parse_arbiter(text)
        self.assertEqual(v["decision"], "merge")
        self.assertEqual(v["followups"][0]["title"], "T")

    def test_parse_fenced_json(self):
        from review import parse_arbiter
        v = parse_arbiter('Result:\n```json\n{"decision": "fix", "reason": "r", "fix": "Do X in A.swift", "breaks_main": false}\n```\n')
        self.assertEqual(v["decision"], "fix")
        self.assertEqual(v["fix"], "Do X in A.swift")
        self.assertEqual(v["followups"], [])

    def test_parse_bad_output_goes_to_owner(self):
        from review import parse_arbiter
        for text in ["", None, "no json here", '{"decision": "merge"', '{"decision": "ship it"}', '{"reason": "x"}', "[1, 2]"]:
            self.assertEqual(parse_arbiter(text)["decision"], "owner", text)

    def test_fix_without_instructions_goes_to_owner(self):
        from review import parse_arbiter
        self.assertEqual(parse_arbiter('{"decision": "fix", "reason": "r", "fix": ""}')["decision"], "owner")

    def test_prompt_has_spec_reviews_and_rule(self):
        from review import arbiter_prompt
        p = arbiter_prompt("PLA-7", "Make the thing.", 12, ["**Adversarial review (x): FAIL**\n- major A", "review two"])
        for needle in ["PLA-7", "Make the thing.", "#12", "- major A", "review two", '"decision"', "merge", "fix", "owner", "followups"]:
            self.assertIn(needle, p)

    def test_arbiter_runs_once_per_head_and_once_after_a_fix(self):
        from review import arbiter_due
        self.assertTrue(arbiter_due({}, 5, "sha1"))
        self.assertFalse(arbiter_due({"arbitrated": ["sha1"]}, 5, "sha1"))
        self.assertTrue(arbiter_due({"arbitrated": ["sha1"]}, 5, "sha2"))
        self.assertTrue(arbiter_due({"arbiter_fixed": [6]}, 5, "sha2"))


class FailingTestsTests(unittest.TestCase):
    def test_xcodebuild_failing_tests_block_wins_over_build_noise(self):
        from review import failing_tests
        log = "\n".join([
            "error: the following command failed with exit code 0 but produced no further output",
            "Failing tests:",
            "\tRivetContactTests.testEveryBounceOffALitRivetIsHeard()",
            "",
            "** TEST FAILED **",
        ])
        self.assertEqual(failing_tests(log), ["RivetContactTests.testEveryBounceOffALitRivetIsHeard"])

    def test_xctest_lines_are_deduplicated(self):
        from review import failing_tests
        log = "\n".join([
            "Test Case '-[ApponeTests.FeelTests testBounce]' started.",
            "/x/FeelTests.swift:40: error: -[ApponeTests.FeelTests testBounce] : XCTAssertEqual failed: (1) is not equal to (2)",
            "Test Case '-[ApponeTests.FeelTests testBounce]' failed (0.012 seconds).",
            "Test Case '-[ApponeTests.FeelTests testOk]' passed (0.001 seconds).",
            "Test Case '-[ApponeUITests.SmokeTests testLaunch]' failed (3.100 seconds).",
        ])
        self.assertEqual(failing_tests(log), ["ApponeTests.FeelTests.testBounce", "ApponeUITests.SmokeTests.testLaunch"])

    def test_swift_testing_and_error_lines(self):
        from review import failing_tests
        log = "\n".join([
            '✘ Test shotDamageIsCapped() failed after 0.002 seconds with 1 issue.',
            '✔ Test fine() passed after 0.001 seconds.',
            "error: no such module 'Foo'",
        ])
        self.assertEqual(failing_tests(log), ["shotDamageIsCapped()"], "test names win over error lines")
        self.assertEqual(failing_tests("error: no such module 'Foo'"), ["no such module 'Foo'"],
                         "with no test name, a build error is the cause")

    def test_empty_and_max_ten(self):
        from review import failing_tests
        self.assertEqual(failing_tests(""), [])
        self.assertEqual(failing_tests(None), [])
        log = "\n".join(f"Test Case '-[M.C test{i}]' failed (0.1 seconds)." for i in range(15))
        self.assertEqual(len(failing_tests(log)), 10)


class MainGateTests(unittest.TestCase):
    def test_gate_state(self):
        from review import GATE_GIVE_UP, gate_state
        self.assertEqual(gate_state(None, None, 100), "idle")
        self.assertEqual(gate_state({"sha": "a", "started": 0}, None, 100), "running")
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "0\n", 100), "green")
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "65\n", 100), "red")
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "124\n", 100), "timeout",
                         "a timed-out gate (long simulator queue) is not a red main")
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "", 100), "running")  # file not written yet
        self.assertEqual(gate_state({"sha": "a", "started": 0}, None, GATE_GIVE_UP + 1), "timeout")
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "1", GATE_GIVE_UP + 1), "red")

    def test_red_issue_open(self):
        from review import red_issue_open
        issues = [{"identifier": "PLA-9"}, {"identifier": "PLA-3"}]
        self.assertFalse(red_issue_open({}, issues))
        self.assertFalse(red_issue_open({"main_red": None}, issues))
        self.assertTrue(red_issue_open({"main_red": {"sha": "a", "issue": "PLA-9"}}, issues))
        self.assertFalse(red_issue_open({"main_red": {"sha": "a", "issue": "PLA-1"}}, issues))

    def test_red_issue_text(self):
        from review import red_issue
        log = "\n".join(f"line {i}" for i in range(100))
        title, desc = red_issue("abc1234", ["M.C.testA", "M.C.testB"], log)
        self.assertEqual(title, "Main is red: M.C.testA")
        self.assertTrue(desc.startswith("[agent=claude] [model=opus]"))
        self.assertIn("M.C.testB", desc)
        self.assertIn("abc1234", desc)
        self.assertIn("line 99", desc)
        self.assertNotIn("line 39\n", desc)
        self.assertIn("run tests in the foreground", desc)
        self.assertEqual(red_issue("abc", [], "")[0], "Main is red: gate failed")


class AgyRetryTests(unittest.TestCase):
    LOG = 'error: INVALID_ARGUMENT (code 400)\nAGY_ERROR: {"short_error":"x","retryable":false}\n'

    def test_model_error_retries_once(self):
        from review import agy_retry_due
        self.assertTrue(agy_retry_due(self.LOG, "PLA-269", []))
        self.assertFalse(agy_retry_due(self.LOG, "PLA-269", ["PLA-269"]), "retry only once")

    def test_no_model_error_does_not_retry(self):
        from review import agy_retry_due
        self.assertFalse(agy_retry_due("done, nothing to change\n", "PLA-269", []))


class GreenClosesRedTests(unittest.TestCase):
    def test_green_gate_closes_the_open_red_issue(self):
        import review
        closed = []
        st = {"main_gate": {"sha": "b" * 40, "started": 0},
              "main_red": {"sha": "a" * 40, "issue": "PLA-270", "at": 0}, "main_checked": "b" * 40}
        with mock.patch.object(review, "read_text", return_value="0\n"), \
             mock.patch.object(review.os, "remove"), \
             mock.patch.object(review, "close_issue", side_effect=lambda k, b: closed.append(k)), \
             mock.patch.object(review, "sh", side_effect=lambda *a, **k: mock.Mock(stdout="[]" if a[:3] == ("gh", "pr", "list") else "b" * 40)):
            review.main_gate(st, [{"identifier": "PLA-270"}], now=100)
        self.assertEqual(closed, ["PLA-270"])
        self.assertIsNone(st["main_red"])

    def test_green_gate_closes_the_red_fix_pr(self):
        # 2026-12-05: a supervisor fixed red main directly (b2469d91); the gate went green and closed PLA-1153,
        # but its fix PR #846 sat as a stale draft with a dead fix round, and the stuck check woke a supervisor.
        import review
        st = {"main_gate": {"sha": "b" * 40, "started": 0},
              "main_red": {"sha": "a" * 40, "issue": "PLA-1153", "at": 0}, "main_checked": "b" * 40}
        prs = '[{"number": 846, "headRefName": "examplefactory/pla-1153-main-is-red"}, {"number": 847, "headRefName": "pla-1145-x"}]'
        calls = []
        def sh(*a, **k):
            calls.append(a)
            return mock.Mock(stdout=prs if a[:3] == ("gh", "pr", "list") else "b" * 40)
        with mock.patch.object(review, "read_text", return_value="0\n"), \
             mock.patch.object(review.os, "remove"), \
             mock.patch.object(review, "close_issue"), \
             mock.patch.object(review, "sh", side_effect=sh):
            review.main_gate(st, [{"identifier": "PLA-1153"}], now=100)
        closed = [a[3] for a in calls if a[:3] == ("gh", "pr", "close")]
        self.assertEqual(closed, ["846"])

    def test_green_rerun_of_the_same_commit_keeps_the_fix_pr(self):
        # 2026-12-19: 7b9fbf508 went red on a flaky test, then green on a rerun of the same commit. The factory closed
        # fix PR #258 and its issue, so the fix was lost and the same test made main red again 12 hours later.
        import review
        prs = '[{"number": 258, "headRefName": "examplefactory/pla-1539-main-is-red"}]'
        for listed, want_issue in ((prs, []), ("[]", ["PLA-1539"])):
            st = {"main_gate": {"sha": "a" * 40, "started": 0},
                  "main_red": {"sha": "a" * 40, "issue": "PLA-1539", "at": 0}, "main_checked": "a" * 40}
            calls, closed = [], []
            def sh(*a, **k):
                calls.append(a)
                return mock.Mock(stdout=listed if a[:3] == ("gh", "pr", "list") else "a" * 40)
            with mock.patch.object(review, "read_text", return_value="0\n"), \
                 mock.patch.object(review.os, "remove"), \
                 mock.patch.object(review, "close_issue", side_effect=lambda k, b: closed.append(k)), \
                 mock.patch.object(review, "sh", side_effect=sh):
                review.main_gate(st, [{"identifier": "PLA-1539"}], now=100)
            self.assertEqual([a for a in calls if a[:3] == ("gh", "pr", "close")], [])
            self.assertEqual(closed, want_issue)
            self.assertIsNone(st["main_red"])  # merges go on

    def test_green_gate_without_red_closes_nothing(self):
        import review
        st = {"main_gate": {"sha": "b" * 40, "started": 0}, "main_red": None, "main_checked": "b" * 40}
        with mock.patch.object(review, "read_text", return_value="0\n"), \
             mock.patch.object(review.os, "remove"), \
             mock.patch.object(review, "close_issue") as close, \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="b" * 40)):
            review.main_gate(st, [], now=100)
        close.assert_not_called()


class StaleRedTests(unittest.TestCase):
    def test_red_result_for_an_old_main_files_no_issue(self):
        # 2026-11-30 Apptwo: a rerun on red b74e415d ended after the fix (#47) moved main on, and filed PLA-955,
        # a duplicate of the closed PLA-951. The gate on the newer main decides; a stale red files nothing.
        import review
        st = {"main_gate": {"sha": "a" * 40, "started": 0},
              "main_red": {"sha": "a" * 40, "issue": "PLA-951", "at": 0, "rerun": True}, "main_checked": "a" * 40}
        with mock.patch.object(review, "read_text", return_value="1\n"), \
             mock.patch.object(review.os, "remove"), \
             mock.patch.object(review, "create_issue") as create, \
             mock.patch.object(review, "checkout_detached", return_value=True), \
             mock.patch.object(review.os, "getloadavg", return_value=(1.0, 1.0, 1.0)), \
             mock.patch.object(review.subprocess, "Popen"), \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="b" * 40)):
            review.main_gate(st, [], now=100)
        create.assert_not_called()
        self.assertEqual(st["main_gate"]["sha"], "b" * 40, "the newer main gets its own gate")


class GateHostFaultTests(unittest.TestCase):
    # 2026-12-15: Xcode updated itself overnight and its first-launch step did not run. The gate log said
    # "CoreSimulator is out of date", main went "red" and an Opus fix session started on code that was fine.
    # A broken host toolchain alarms the owner once, files no issue and runs the gate again later.
    LOG = ("CoreSimulator is out of date. Current version (1174.21.0) is older than build version (1215.3.0).\n"
           "xcodebuild: error: Unable to find a device matching the provided destination specifier:\n")

    def run_gate(self, st, now):
        import review
        texts = {review.MAIN_GATE_DONE: "70\n", review.MAIN_GATE_LOG: self.LOG}
        with mock.patch.object(review, "read_text", side_effect=lambda p: texts.get(p)), \
             mock.patch.object(review.os, "remove"), \
             mock.patch.object(review.os, "killpg"), \
             mock.patch.object(review, "create_issue") as create, \
             mock.patch.object(review, "alarm") as alarm, \
             mock.patch.object(review, "checkout_detached", return_value=True), \
             mock.patch.object(review.os, "getloadavg", return_value=(1.0, 1.0, 1.0)), \
             mock.patch.object(review.subprocess, "Popen") as popen, \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="a" * 40)):
            review.main_gate(st, [], now=now)
        return create, alarm, popen

    def test_missing_metal_toolchain_is_a_host_fault(self):
        # 2026-12-15: after the Xcode 27.3 update the gate failed with "cannot execute tool 'metal' due to
        # missing Metal Toolchain". That is the host, not the code: no red issue, alarm says the download command.
        import review
        line = "error: error: cannot execute tool 'metal' due to missing Metal Toolchain; use: xcodebuild -downloadComponent MetalToolchain"
        self.assertEqual(review.host_fault("CompileMetalFile x.metal\n" + line + "\n"), line)

    def test_toolchain_fault_files_no_issue_and_alarms(self):
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": None,
              "main_checked": "a" * 40}
        create, alarm, popen = self.run_gate(st, now=100)
        create.assert_not_called()
        alarm.assert_called_once()
        self.assertIsNone(st["main_red"])
        popen.assert_not_called()  # no new gate at once on the same broken host

    def test_gate_waits_an_hour_after_a_host_fault_then_runs(self):
        import review
        st = {"main_gate": None, "main_red": None, "main_checked": None, "host_fault_at": 100}
        _, _, popen = self.run_gate(st, now=200)
        popen.assert_not_called()
        _, _, popen = self.run_gate(st, now=100 + review.RED_RERUN_AFTER + 1)
        popen.assert_called_once()

    # 2026-12-18 Redgrain: every code step passed, but the screen locked during the app smoke
    # ("UNVERIFIED 9 app smoke (no GUI session)"). That is the host: no red issue, no alarm; run again in an hour.
    LOCKED = ("PASS         7 benchmark\nUNVERIFIED: screen locked during the run (menu-journey)\n"
              "UNVERIFIED   9 app smoke (no GUI session)\nGATE: FAIL\n")

    def test_locked_screen_files_no_issue_and_runs_again_later(self):
        import review
        self.LOG = self.LOCKED
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": None,
              "main_checked": "a" * 40}
        create, alarm, popen = self.run_gate(st, now=100)
        create.assert_not_called()
        alarm.assert_not_called()
        popen.assert_not_called()
        self.assertIsNone(st["main_red"])
        self.assertEqual(st["gui_wait_at"], 100)  # the stall mail names the locked screen
        with mock.patch("review.screen_locked", return_value=False):
            _, _, popen = self.run_gate(st, now=100 + review.RED_RERUN_AFTER + 1)
        popen.assert_called_once()

    # 2026-12-21 Redgrain 2ea81628: the gate ran all steps again each hour of the night, only to find the screen locked.
    def test_locked_screen_gate_waits_for_the_screen_on_the_same_commit(self):
        import review
        self.LOG = self.LOCKED
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": None,
              "main_checked": "a" * 40}
        later = 100 + review.RED_RERUN_AFTER + 1
        with mock.patch("review.screen_locked", return_value=True):
            self.run_gate(st, now=100)
            _, _, popen = self.run_gate(st, now=later)
            popen.assert_not_called()
        self.assertEqual(st["gui_wait_at"], later)  # the stall mail still names the locked screen
        with mock.patch("review.screen_locked", return_value=False):
            _, _, popen = self.run_gate(st, now=later + 1)
        popen.assert_called_once()

    def test_locked_screen_does_not_hold_a_new_commit(self):
        import review
        st = {"main_gate": None, "main_red": None, "main_checked": None, "gui_wait_at": 100, "gui_wait_sha": "b" * 40}
        with mock.patch("review.screen_locked", return_value=True):
            _, _, popen = self.run_gate(st, now=200)
        popen.assert_called_once()

    def test_screen_locked_reads_the_login_session(self):
        import review
        for out, want in (("<key>CGSSessionScreenIsLocked</key>\n\t<true/>", True),
                          ("<key>CGSSessionScreenIsLocked</key>\n\t<false/>", False), ("", False)):
            with mock.patch("review.sh", return_value=mock.Mock(stdout=out)):
                self.assertEqual(review.screen_locked(), want)
        with mock.patch("review.sh", side_effect=FileNotFoundError):  # linuxbox has no ioreg: never hold its gate
            self.assertFalse(review.screen_locked())

    # 2026-12-20 Redgrain 5e9ca50d: every step passed, but the Mac was busy, so the benchmark could not judge its time.
    BUSY = ("PASS         2 swift test\nUNVERIFIED   7 benchmark (over budget on a busy machine; log: x)\n"
            "PASS         9 app smoke (reports: dist/smoke/)\nGATE: passed except UNVERIFIED steps: 7 benchmark\n")

    def test_busy_benchmark_files_no_issue_and_runs_again_later(self):
        import review
        self.LOG = self.BUSY
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": None,
              "main_checked": "a" * 40}
        create, alarm, popen = self.run_gate(st, now=100)
        create.assert_not_called()
        alarm.assert_not_called()
        popen.assert_not_called()
        self.assertIsNone(st["main_red"])
        self.assertNotIn("gui_wait_at", st)  # the screen was not the problem
        _, _, popen = self.run_gate(st, now=100 + review.RED_RERUN_AFTER + 1)
        popen.assert_called_once()

    def test_busy_benchmark_clears_a_code_red_but_not_a_benchmark_red(self):
        self.LOG = self.BUSY
        for bench in (False, True):
            red = {"sha": "b" * 40, "issue": "PLA-9", "at": 0, "smoke": False, "bench": bench}
            st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": red, "main_checked": "a" * 40}
            with mock.patch("review.close_issue") as close:
                self.run_gate(st, now=100)
            self.assertEqual(close.called, not bench)
            self.assertEqual(st["main_red"], red if bench else None)

    def test_busy_benchmark_with_a_real_failure_is_still_red(self):
        self.LOG = self.BUSY.replace("PASS         9 app smoke (reports: dist/smoke/)", "FAIL: cutscene-intro")
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": None,
              "main_checked": "a" * 40}
        create, _, _ = self.run_gate(st, now=100)
        create.assert_called_once()

    def test_locked_screen_with_a_real_failure_is_still_red(self):
        self.LOG = "FAIL         2 swift test (1 failed)\n" + self.LOCKED
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": None,
              "main_checked": "a" * 40}
        create, _, _ = self.run_gate(st, now=100)
        create.assert_called_once()

    # 2026-12-19 Redgrain: main went red on a benchmark step; the next gate passed every code step but the
    # screen was locked. The old red stayed, so merges stayed paused all night. A locked-screen gate now ends a
    # red that was not the app smoke.
    def test_locked_screen_gate_ends_an_earlier_code_red(self):
        import review
        self.LOG = self.LOCKED
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_checked": "a" * 40,
              "main_red": {"sha": "b" * 40, "issue": "PLA-1", "at": 0}}
        with mock.patch.object(review, "close_issue") as close:
            self.run_gate(st, now=100)
        close.assert_called_once()
        self.assertIsNone(st["main_red"])

    def test_locked_screen_gate_keeps_an_app_smoke_red(self):
        import review
        self.LOG = self.LOCKED
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_checked": "a" * 40,
              "main_red": {"sha": "b" * 40, "issue": "PLA-1", "at": 0, "smoke": True}}
        with mock.patch.object(review, "close_issue") as close:
            self.run_gate(st, now=100)
        close.assert_not_called()
        self.assertEqual(st["main_red"]["issue"], "PLA-1")

    def test_red_issue_records_an_app_smoke_failure(self):
        self.LOG = "FAIL         9 app smoke (menu-journey)\nGATE: FAIL\n"
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "status_set": True}, "main_red": None,
              "main_checked": "a" * 40}
        self.run_gate(st, now=100)
        self.assertTrue(st["main_red"]["smoke"])


class GateLeftoverTests(unittest.TestCase):
    # 2026-12-08: main gates on d6cbe399 and 80c974dc gave up after 60 minutes. Each left its xcodebuild test
    # running without the simulator lock (parent gone, ppid 1), so the next gate and the builder tests ran on
    # the same simulator at once and hung. A gate that ends or gives up stops everything left in its session.
    def test_gate_that_gives_up_stops_its_session(self):
        import review
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "pid": 4242}, "main_red": None, "main_checked": "a" * 40}
        with mock.patch.object(review, "read_text", return_value=None), \
             mock.patch.object(review.os, "killpg", side_effect=ProcessLookupError) as killpg, \
             mock.patch.object(review.subprocess, "Popen"), \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="a" * 40)):
            review.main_gate(st, [], now=review.GATE_GIVE_UP + 1)
        killpg.assert_called_once_with(4242, review.signal.SIGTERM)  # a session that is gone is no error

    def test_gate_that_gives_up_stops_a_real_leftover(self):
        # macOS pkill has no -s: "pkill -TERM -s <pid>" printed "illegal option -- s" and stopped nothing.
        import review, subprocess, time as _t
        gate = subprocess.Popen(["sh", "-c", "sleep 60 & wait"], start_new_session=True)
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "pid": gate.pid}, "main_red": None,
              "main_checked": "a" * 40}
        try:
            with mock.patch.object(review, "read_text", return_value=None), \
                 mock.patch.object(review.subprocess, "Popen"), \
                 mock.patch.object(review, "sh", return_value=mock.Mock(stdout="a" * 40)):
                review.main_gate(st, [], now=review.GATE_GIVE_UP + 1)
            self.assertIsNotNone(gate.wait(timeout=5), "the gate's session is stopped")
        finally:
            gate.kill()

    # 2026-12-18 Jukedrops: the gate on 5b155d94 gave up after 60 minutes under load 40-130, and main stayed
    # unchecked: a gate that gives up must run again once, but not loop on a commit that always times out.
    def test_gate_that_gives_up_runs_again_once(self):
        import review
        sha = "a" * 40

        def give_up(st):
            with mock.patch.object(review, "read_text", return_value=None), \
                 mock.patch.object(review.os, "killpg"), \
                 mock.patch.object(review, "checkout_detached", return_value=True), \
                 mock.patch.object(review.os.path, "isdir", return_value=True), \
                 mock.patch.object(review.os, "getloadavg", return_value=(1.0, 1.0, 1.0)), \
                 mock.patch.object(review.subprocess, "Popen", return_value=mock.Mock(pid=777)) as popen, \
                 mock.patch.object(review, "sh", return_value=mock.Mock(stdout=sha)):
                review.main_gate(st, [], now=review.GATE_GIVE_UP + 1)
            return popen

        st = {"main_gate": {"sha": sha, "started": 0, "pid": 4242}, "main_red": None, "main_checked": sha}
        give_up(st).assert_called_once()  # the same commit gates again
        st["main_gate"]["started"] = 0
        give_up(st).assert_not_called()  # a second timeout on the same commit waits for a new commit
        self.assertIsNone(st["main_gate"])

    def test_new_gate_records_its_pid(self):
        import review
        st = {"main_gate": None, "main_red": None, "main_checked": "a" * 40}
        with mock.patch.object(review, "read_text", return_value=None), \
             mock.patch.object(review, "checkout_detached", return_value=True), \
             mock.patch.object(review.os.path, "isdir", return_value=True), \
             mock.patch.object(review.os, "getloadavg", return_value=(1.0, 1.0, 1.0)), \
             mock.patch.object(review.subprocess, "Popen", return_value=mock.Mock(pid=777)), \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="b" * 40)):
            review.main_gate(st, [], now=100)
        self.assertEqual(st["main_gate"]["pid"], 777)


class StaleRedGateTests(unittest.TestCase):
    # 2026-12-20 Redgrain: main was red; fix PR #63 merged at 14:02, but the gate kept testing the old red commit
    # until 14:07. While main is red, a running gate on an old commit stops and the new main gates at once.
    def run_gate(self, st):
        import review
        with mock.patch.object(review, "read_text", return_value=None), \
             mock.patch.object(review.os, "killpg") as killpg, \
             mock.patch.object(review, "create_issue") as create, \
             mock.patch.object(review, "checkout_detached", return_value=True), \
             mock.patch.object(review.os.path, "isdir", return_value=True), \
             mock.patch.object(review.os, "getloadavg", return_value=(1.0, 1.0, 1.0)), \
             mock.patch.object(review.subprocess, "Popen", return_value=mock.Mock(pid=779)) as popen, \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="b" * 40)):
            review.main_gate(st, [{"identifier": "PLA-1"}], now=100)  # the red issue is open
        return killpg, create, popen

    def test_red_main_restarts_a_gate_on_an_old_commit(self):
        import review
        red = {"sha": "a" * 40, "issue": "PLA-1", "at": 0}
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "pid": 4242}, "main_red": dict(red), "main_checked": "a" * 40}
        killpg, create, popen = self.run_gate(st)
        killpg.assert_called_once_with(4242, review.signal.SIGTERM)
        popen.assert_called_once()
        create.assert_not_called()
        self.assertEqual(st["main_gate"]["sha"], "b" * 40)
        self.assertEqual(st["main_checked"], "b" * 40)
        self.assertEqual(st["main_red"], red, "a cancelled gate is no pass and no fail")
        self.assertNotIn("main_timeout_sha", st)

    def test_green_main_lets_the_gate_finish(self):
        st = {"main_gate": {"sha": "a" * 40, "started": 0, "pid": 4242}, "main_red": None, "main_checked": "a" * 40}
        killpg, _, popen = self.run_gate(st)
        killpg.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(st["main_gate"]["sha"], "a" * 40)


class StopGateTests(unittest.TestCase):
    # 2026-12-29: a stopped main gate lived on. GNU `timeout` puts itself in a new process group, so killpg on the
    # gate's bash left `timeout` and gate.sh running in the shared gate tree, queued for the simulator lock.
    def test_stop_gate_also_stops_child_process_groups(self):
        import review
        killpg = mock.Mock()
        review.stop_gate(4242, children_text="4243\n", killpg=killpg)
        killpg.assert_any_call(4243, review.signal.SIGTERM)
        killpg.assert_any_call(4242, review.signal.SIGTERM)

    def test_stop_gate_ignores_a_child_that_is_gone(self):
        import review
        killpg = mock.Mock(side_effect=ProcessLookupError)
        review.stop_gate(4242, children_text="4243\n", killpg=killpg)  # no error
        self.assertEqual(killpg.call_count, 2)


class GateKilledTests(unittest.TestCase):
    # 2026-12-08 Appfour: a builder (PLA-1269) ran "pkill -f swift-test; pkill -f xctest" for its own run and
    # killed the main gate's swift test on 9cca141 (exit 143). The factory filed PLA-1295 "main is red" and
    # started an Opus fix session for code that was fine. A gate killed by a signal runs again; it files nothing.
    def test_signal_exit_is_killed_not_red(self):
        from review import gate_state
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "143\n", 100), "killed")  # SIGTERM
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "137\n", 100), "killed")  # SIGKILL
        self.assertEqual(gate_state({"sha": "a", "started": 0}, "1\n", 100), "red")

    def test_killed_gate_files_no_issue_and_runs_again(self):
        import review
        st = {"main_gate": {"sha": "a" * 40, "started": 0}, "main_red": None, "main_checked": "a" * 40}
        with mock.patch.object(review, "read_text", return_value="143\n"), \
             mock.patch.object(review.os, "remove"), \
             mock.patch.object(review, "create_issue") as create, \
             mock.patch.object(review, "checkout_detached", return_value=True), \
             mock.patch.object(review.os.path, "isdir", return_value=True), \
             mock.patch.object(review.os, "getloadavg", return_value=(1.0, 1.0, 1.0)), \
             mock.patch.object(review.subprocess, "Popen", return_value=mock.Mock(pid=778)) as popen, \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="a" * 40)):
            review.main_gate(st, [], now=100)
        create.assert_not_called()
        popen.assert_called_once()
        self.assertEqual(st["main_gate"]["sha"], "a" * 40, "the same commit gets a new gate")


class UnsavedWorkTests(unittest.TestCase):
    def test_clean_tree_with_nothing_ahead(self):
        from review import unsaved_work
        self.assertFalse(unsaved_work("", 0))

    def test_modified_or_added_files(self):
        from review import unsaved_work
        self.assertTrue(unsaved_work(" M Appone/A.swift\n", 0))
        self.assertTrue(unsaved_work("A  Appone/B.swift\n", 0))
        self.assertTrue(unsaved_work("?? Appone/New.swift\n", 0))

    def test_factory_files_do_not_count(self):
        from review import unsaved_work
        self.assertFalse(unsaved_work("?? .factory/\n?? .factory/ISSUE.md\n", 0))

    def test_commits_not_on_the_remote(self):
        from review import unsaved_work
        self.assertTrue(unsaved_work("", 2))

    def test_file_list_is_capped_and_skips_factory_files(self):
        from review import unsaved_files
        status = "?? .factory/ISSUE.md\n" + "".join(f" M F{i}.swift\n" for i in range(15))
        files = unsaved_files(status)
        self.assertEqual(len(files), 10)
        self.assertEqual(files[0], "F0.swift")


class StampTest(unittest.TestCase):
    def test_each_line_gets_the_time(self):
        import io
        from review import Stamp
        out = io.StringIO()
        s = Stamp(out, clock=lambda: "19:18:31")
        s.write("review PR #90: fail\nfix round")
        s.write(" sent\n")
        self.assertEqual(out.getvalue(), "19:18:31 review PR #90: fail\n19:18:31 fix round sent\n")


class ArbiterFinalTest(unittest.TestCase):
    def test_second_arbiter_run_after_its_fix_round(self):
        from review import arbiter_due
        self.assertTrue(arbiter_due({"arbitrated": ["sha1"], "arbiter_fixed": [5]}, 5, "sha2"))
        self.assertFalse(arbiter_due({"arbitrated": ["sha2"], "arbiter_fixed": [5]}, 5, "sha2"))

    def test_second_fix_becomes_merge_with_followup(self):
        from review import final_decision
        v = {"decision": "fix", "reason": "art gaps", "followups": [{"title": "a", "text": "b"}], "fix": "Repaint X"}
        self.assertEqual(final_decision(v, fixed_before=False), v)
        out = final_decision(v, fixed_before=True)
        self.assertEqual(out["decision"], "merge")
        self.assertEqual([f["title"] for f in out["followups"]][0], "a")
        self.assertIn("Repaint X", out["followups"][1]["text"])
        owner = dict(v, decision="owner")
        self.assertEqual(final_decision(owner, fixed_before=True)["decision"], "owner")

    def test_merge_of_a_conflicting_pr_becomes_a_merge_main_round(self):
        """Demo Game PR #282, Dec 7: the arbiter said merge, the branch conflicted with main, and the card went to the owner."""
        from review import conflict_first
        v = {"decision": "merge", "reason": "art gaps only", "followups": [{"title": "a", "text": "b"}], "fix": ""}
        out = conflict_first(v, {"mergeable": "CONFLICTING"})
        self.assertEqual(out["decision"], "fix")
        self.assertIn("origin/main", out["fix"])
        self.assertIn("a: b", out["fix"])  # the follow-ups ride along, so the second look can file them
        self.assertEqual(conflict_first(v, {"mergeable": "MERGEABLE"}), v)
        fix = dict(v, decision="fix", fix="Repaint X")
        self.assertEqual(conflict_first(fix, {"mergeable": "CONFLICTING"}), fix)


class CleanupTests(unittest.TestCase):
    def test_due_hourly_or_when_disk_low(self):
        from review import cleanup_due
        self.assertFalse(cleanup_due(last=1000, free_gb=100, now=1000 + 3599))
        self.assertTrue(cleanup_due(last=1000, free_gb=100, now=1000 + 3600))
        self.assertTrue(cleanup_due(last=1000, free_gb=24, now=1001))

    def test_stale_entries_by_age(self):
        from review import stale_entries
        self.assertEqual(stale_entries([("a", 0), ("b", 9000)], now=10000, max_age=7200), ["a"])

    def test_done_worktrees_skip_live_and_open(self):
        from review import done_worktrees
        states = {"PLA-1": "completed", "PLA-2": "canceled", "PLA-3": "started", "PLA-4": "completed", "x.log": None}
        self.assertEqual(done_worktrees(states, live={"PLA-4"}), ["PLA-1", "PLA-2"])

    def test_disk_low_pauses_under_10gb(self):
        from review import disk_low
        self.assertTrue(disk_low(9.9))
        self.assertFalse(disk_low(10))


class ArtReviewTests(unittest.TestCase):
    def test_prompt_demands_strict_art_check(self):
        p = prompt("PLA-1", "Fix the Ash Sprite down pose.", 5)
        self.assertIn("look at every changed image", p)
        self.assertIn("same creature", p)


class SoundReviewTests(unittest.TestCase):
    def test_prompt_demands_sound_matches_the_creature(self):
        p = prompt("PLA-1", "Give Spore Herald a bell signature.", 5)
        self.assertIn("no new or changed audio file", p)
        self.assertIn("look and lore", p)
        self.assertIn("docs/creature-sounds.md", p)

    def test_prompt_exempts_a_spec_that_uses_existing_sound_files(self):
        # PR #25: the spec said "use the existing sound files; a review must not ask for one", the reviewer failed it anyway.
        p = prompt("PLA-1", "Sound: use the existing sound files in Resources/.", 5)
        self.assertIn("uses sound files that are already in the repo", p)

    def test_spec_includes_the_issue_title(self):
        p = prompt("PLA-1", "And as some of her battle sounds", 5, title="Spore Herald need bell signature sound")
        self.assertIn("Spore Herald need bell signature sound", p)


class MotionGuardTests(unittest.TestCase):
    """Owner 2026-12-05: PR #842 (Crystal Caves winch) passed on two stills of a 32 s turn; nobody saw it move."""

    DIFF = ("diff --git a/Appone/MapPainting.swift b/Appone/MapPainting.swift\n--- a/Appone/MapPainting.swift\n"
            "+++ b/Appone/MapPainting.swift\n+        wheel.run(.repeatForever(SKAction.rotate(byAngle: -.pi * 2, duration: 32)))\n")

    def test_animation_change_with_only_stills_fails(self):
        from review import motion_guard
        body = "![winch](https://github.com/user-attachments/assets/3b5909f0-4428-40f8-b8ef-a83067efc5f4)"
        out = motion_guard(self.DIFF, body, {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "fail")
        self.assertIn("recording", out["findings"][0]["text"])

    def test_animation_change_with_video_keeps_verdict(self):
        from review import motion_guard
        for body in ("Recording:\nhttps://github.com/user-attachments/assets/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab\n",
                     "[clip](https://example.com/winch.mp4)", "[clip](https://example.com/winch.mov)"):
            out = motion_guard(self.DIFF, body, {"verdict": "pass", "findings": []})
            self.assertEqual(out["verdict"], "pass", body)

    def test_no_motion_change_claim_keeps_verdict(self):
        from review import motion_guard
        out = motion_guard(self.DIFF, "No motion change: the duration constant is renamed only.", {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "pass")

    def test_test_file_and_removed_lines_need_no_video(self):
        from review import motion_guard
        diff = ("diff --git a/ApponeTests/MapLifeTests.swift b/ApponeTests/MapLifeTests.swift\n+++ b/ApponeTests/MapLifeTests.swift\n"
                "+    node.run(SKAction.rotate(byAngle: 1, duration: 1))\n"
                "diff --git a/Appone/MapPainting.swift b/Appone/MapPainting.swift\n+++ b/Appone/MapPainting.swift\n"
                "-        wheel.run(SKAction.rotate(byAngle: 1, duration: 1))\n")
        out = motion_guard(diff, "Tests pass.", {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "pass")

    def test_swiftui_animation_in_appfour_needs_video(self):
        from review import motion_guard
        diff = ("diff --git a/Appfour/Play/PlayView.swift b/Appfour/Play/PlayView.swift\n+++ b/Appfour/Play/PlayView.swift\n"
                "+            withAnimation(.spring) { scale = 1.4 }\n")
        out = motion_guard(diff, "![shot](https://github.com/user-attachments/assets/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab)", {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "fail")


class UiGuardTests(unittest.TestCase):
    """PR #523: a Duo screen merged-ready with the menu under the strip; no one looked at the screen."""

    def test_view_change_with_no_screenshot_fails(self):
        from review import ui_guard
        out = ui_guard(["Appone/GameView.swift", "ApponeTests/DuoLayoutTests.swift"], "Tests pass.", {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "fail")
        self.assertIn("screenshot", out["findings"][0]["text"])

    def test_deletion_only_view_change_needs_no_screenshot(self):
        from review import ui_guard
        diff = "diff --git a/Appone/GameView.swift b/Appone/GameView.swift\n--- a/Appone/GameView.swift\n+++ b/Appone/GameView.swift\n-    private enum UnusedHelper {}\n"
        out = ui_guard(["Appone/GameView.swift"], "Tests pass.", {"verdict": "pass", "findings": []}, diff)
        self.assertEqual(out["verdict"], "pass")

    def test_view_change_with_added_code_still_needs_screenshot(self):
        from review import ui_guard
        diff = "diff --git a/Appone/GameView.swift b/Appone/GameView.swift\n--- a/Appone/GameView.swift\n+++ b/Appone/GameView.swift\n+    Text(\"New screen content\")\n"
        out = ui_guard(["Appone/GameView.swift"], "Tests pass.", {"verdict": "pass", "findings": []}, diff)
        self.assertEqual(out["verdict"], "fail")

    def test_view_change_with_screenshot_keeps_verdict(self):
        from review import ui_guard
        body = "![duo](https://github.com/user-attachments/assets/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab)"
        out = ui_guard(["Appone/FightStrip.swift"], body, {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "pass")

    def test_a_stated_no_screen_change_skips_the_screenshot(self):
        """PR #639 (2026-11-28): a one-line sound hook in BoardScene.swift failed three times for a screenshot
        of a screen that does not change. The reviewer still checks the claim."""
        from review import ui_guard
        body = "## Screens\nNo screen changes: BoardScene.swift only sets the sound zone."
        out = ui_guard(["Appone/BoardScene.swift"], body, {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "pass")

    def test_singular_no_screen_change_with_reason_skips_screenshot(self):
        from review import ui_guard
        body = "## Screens\nNo screen change: physics and contact only; the spinner draws the same turn."
        out = ui_guard(["Appone/BoardScene.swift"], body, {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "pass")

    def test_a_bulleted_no_screen_change_skips_the_screenshot(self):
        """A product PR: PR lint passed this list line, the guard still asked for a screenshot."""
        from review import ui_guard
        for mark in ("-", "*"):
            body = f"## Picks\n\n{mark} No screen change: contact-shape fix only."
            out = ui_guard(["Appone/BoardScene.swift"], body, {"verdict": "pass", "findings": []})
            self.assertEqual(out["verdict"], "pass", mark)

    def test_non_ui_change_needs_no_screenshot(self):
        from review import ui_guard
        out = ui_guard(["Appone/Store.swift", "Sources/GameCore/Run.swift"], "", {"verdict": "pass", "findings": []})
        self.assertEqual(out["verdict"], "pass")

    def test_image_urls_from_body(self):
        from review import pr_image_urls
        body = ("see ![a](https://github.com/user-attachments/assets/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab) and "
                "<img src=\"https://raw.githubusercontent.com/o/r/sha/shots/duo.png\"> and https://example.com/page")
        self.assertEqual(pr_image_urls(body), [
            "https://github.com/user-attachments/assets/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab",
            "https://raw.githubusercontent.com/o/r/sha/shots/duo.png"])

    def test_builders_are_told_to_attach_screenshots(self):
        from review import BUILDER_PR_RULE
        self.assertIn("screenshot", BUILDER_PR_RULE)

    def test_prompt_asks_to_judge_screens(self):
        from review import prompt
        self.assertIn("Screens are judged hard", prompt("PLA-1", "d", 1))


class SoundGuardTests(unittest.TestCase):
    def test_forbidding_a_new_sound_file_is_not_a_request(self):
        # Two specs forbade a new file and still failed on "no audio file" (3 rounds on one PR).
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        for text in ("Use the lose sounds that exist. No new or changed sound file.",
                     "reuse the existing `sfx-record-flip` sound without adding new audio files.",
                     "Do not add a second sound on top."):
            self.assertEqual(sound_guard({"title": "t", "description": text}, ["App/Audio.swift"], v)["verdict"], "pass", text)
        self.assertEqual(sound_guard({"title": "t", "description": "No crash. Add a new hit sound."}, ["App/a.swift"], v)["verdict"], "fail")

    def test_zero_new_audio_files_is_not_a_request(self):
        # 2026-12-23: a mashup spec said "reusing existing bundled audio files; zero new or modified audio files"
        # and still failed on "no audio file".
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        text = ("Add live **Side Mashup Audio** (reusing existing bundled audio files; zero new or modified audio files).\n"
                "* No `.m4a` or `.wav` files are added, deleted, or modified.")
        self.assertEqual(sound_guard({"title": "t", "description": text}, ["App/Audio.swift"], v)["verdict"], "pass")
        self.assertEqual(sound_guard({"title": "t", "description": "Zero crashes. Add a new hit sound."}, ["App/a.swift"], v)["verdict"], "fail")

    def test_music_tests_are_not_a_sound_request(self):
        # 2026-12-23: an echo bug fix said "passes all existing + new music tests" and failed 3 reviews on "no audio file".
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        for text in ("`xcodebuild test` passes all existing + new music tests cleanly.", "Add audio test coverage."):
            self.assertEqual(sound_guard({"title": "t", "description": text}, ["App/Music.swift"], v)["verdict"], "pass", text)
        self.assertEqual(sound_guard({"title": "t", "description": "Add new music for the boss."}, ["App/a.swift"], v)["verdict"], "fail")

    def test_audio_path_is_not_a_sound_request(self):
        # Demo Game #220/#222: "add scripts/core/audio.gd" asked for code, the guard read it as "add audio".
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        for text in ("Only file to add scripts/core/audio.gd", "add scripts/audio/music_test.gd checks"):
            self.assertEqual(sound_guard({"title": "t", "description": text}, ["scripts/core/audio.gd"], v)["verdict"], "pass")
        self.assertEqual(sound_guard({"title": "t", "description": "add a new hit sound"}, ["scripts/a.gd"], v)["verdict"], "fail")

    def test_wiring_already_imported_sounds_needs_no_file(self):
        # Demo Game #223: play the imported Bulwark hit and creature signature SFX; assets/ was off limits.
        from review import sound_guard
        iss = {"title": "M4-09: play the imported Bulwark hit and creature signature SFX",
               "description": "The sounds are already imported under assets/audio."}
        v = {"verdict": "pass", "findings": []}
        self.assertEqual(sound_guard(iss, ["scripts/view3d/sfx_view_3d.gd"], v)["verdict"], "pass")

    def test_ogg_counts_as_an_audio_file(self):
        from review import sound_guard
        iss = {"title": "t", "description": "add a new hit sound"}
        v = {"verdict": "pass", "findings": []}
        self.assertEqual(sound_guard(iss, ["assets/audio/sfx/hit.ogg"], v)["verdict"], "pass")

    def test_docs_only_pr_needs_no_audio(self):
        # 2026-12-04: Appfour PR #7 (music shortlist, one .md file) got "the spec asks for a sound".
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Finish 1950s music shortlist", "description": "Shortlist a new match sound and groove stems."}
        self.assertEqual(sound_guard(iss, ["docs/music/fifties-shortlist.md"], v)["verdict"], "pass")
        self.assertEqual(sound_guard(iss, ["docs/a.md", "App/Audio.swift"], v)["verdict"], "fail")

    def test_music_table_change_needs_no_audio(self):
        # 2026-12-04: PR #833 (PLA-1131) mapped existing tracks in music.json and failed two times
        # with "the spec asks for a sound".
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Add the act 5 and act 6 map rules to the shared music table (music.json)",
               "description": "Add music rules so the new maps play the right zone music."}
        self.assertEqual(sound_guard(iss, ["Appone/Resources/music.json", "ApponeTests/MusicTests.swift"], v)["verdict"], "pass")
        self.assertEqual(sound_guard(iss, ["ApponeTests/MusicTests.swift"], v)["verdict"], "fail")

    def test_music_trivia_facts_need_no_audio(self):
        # 2026-12-30: a card to "Replace 23 music trivia facts" (JSON text only) got "the spec asks for a sound"
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Replace 23 non-4+ music trivia facts across 1960s-2010s", "description": "Keep 40 facts per era."}
        self.assertEqual(sound_guard(iss, ["Core/Resources/facts-sixties.json"], v)["verdict"], "pass")

    def test_sound_issue_with_no_audio_in_diff_fails(self):
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Spore Herald need bell signature sound", "description": "And as some of her battle sounds"}
        out = sound_guard(iss, ["Appone/Feel.swift", "ApponeTests/SporeHeraldAudioTests.swift"], v)
        self.assertEqual(out["verdict"], "fail")
        self.assertIn("no audio", out["findings"][0]["text"])

    def test_sound_issue_with_audio_keeps_the_verdict(self):
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Spore Herald need bell signature sound", "description": ""}
        self.assertEqual(sound_guard(iss, ["Appone/Audio/signature-spore-herald.caf"], v)["verdict"], "pass")

    def test_physics_words_are_not_a_sound_request(self):
        # PR #292 (PLA-330, string catalog) got a false "spec asks for a sound" blocker and two
        # fix rounds: the guard used the routing words, which include "physics".
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Move player text to a string catalog",
               "description": "Add Localizable.xcstrings. Shot physics is SpriteKit and not reproducible."}
        self.assertEqual(sound_guard(iss, ["Appone/Localizable.xcstrings"], v)["verdict"], "pass")

    def test_out_of_scope_sound_does_not_ask_for_one(self):
        # PR #440: "Out of scope: menus, map, shop, art polish, sound, Play services." failed the review.
        from review import sound_guard
        iss = {"title": "Android phase 1: the board",
               "description": "Add a new board scene.\n\n* Out of scope: menus, map, shop, art polish, sound, Play services."}
        self.assertEqual(sound_guard(iss, ["android/app/BoardView.kt"], {"verdict": "pass", "findings": []})["verdict"], "pass")

    def test_music_playback_change_is_not_a_sound_request(self):
        # PR #441 (PLA-467): a Jukebox playback change got the "make the sound" blocker. "music" and "new"
        # were far apart in the issue; the guard needs a make-a-sound phrase.
        from review import sound_guard
        iss = {"title": "Jukebox plays the next track when a song ends, instead of looping one song",
               "description": "Music.play sets numberOfLoops on every track. Give Music a jukebox mode. "
                              "No new player-facing strings are expected."}
        self.assertEqual(sound_guard(iss, ["Appone/Music.swift"], {"verdict": "pass", "findings": []})["verdict"], "pass")

    def test_command_flag_is_not_a_sound_request(self):
        # Demo Game #259 (PR #262): "add `--sfx` to the factory's check list" named a test flag;
        # the guard read it as "add sfx" and a test-only PR went to the owner.
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Confirm the factory runs `uv run pytest tools/tests` for every card",
               "description": "If pytest is not always run, either make it unconditional or add `--sfx` to the "
                              "factory's check list directly when the diff touches `data/audio/`."}
        self.assertEqual(sound_guard(iss, ["tools/tests/test_sfx_gate.py"], v)["verdict"], "pass")
        self.assertEqual(sound_guard({"title": "t", "description": "add --audio to the run"}, ["a.py"], v)["verdict"], "pass")
        self.assertEqual(sound_guard({"title": "t", "description": "add a hit-sound"}, ["a.py"], v)["verdict"], "fail")

    def test_code_issue_is_untouched(self):
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {"title": "Fix the shop button", "description": ""}
        self.assertEqual(sound_guard(iss, ["Appone/Shop.swift"], v)["verdict"], "pass")

    def test_local_model_plan_code_edit_is_not_a_sound_request(self):
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        iss = {
            "title": "Decouple AudioSettings.set_volume from the Audio autoload",
            "description": (
                "Pass the optional duck offset in so AudioSettings does not depend on the Audio autoload.\n\n"
                "## Local model plan\n\n"
                "### Steps\n\n"
                "1. Edit `scripts/audio/audio_settings.gd` and replace lines 71-73 (`# Music and Ambience...`) "
                "with `apply_channel(channel, extra_db)`."
            ),
        }
        self.assertEqual(sound_guard(iss, ["scripts/audio/audio_settings.gd"], v)["verdict"], "pass")

    def test_volume_slider_settings_are_not_a_sound_request(self):
        from review import sound_guard
        v = {"verdict": "pass", "findings": []}
        sliders = {
            "title": "Add separate Music, Environment, and Attack/SFX volume sliders in Pause Menu settings",
            "description": "Add clean Music, Environment, and Attack / SFX sliders (0%-100%) that persist in settings.",
        }
        self.assertEqual(sound_guard(sliders, ["scripts/ui/pause_menu.gd"], v)["verdict"], "pass")
        mute = {"title": "Add audio settings and SFX mute toggle", "description": ""}
        self.assertEqual(sound_guard(mute, ["scripts/ui/pause_menu.gd"], v)["verdict"], "pass")
        real = {"title": "Add a click sound for the volume slider", "description": ""}
        self.assertEqual(sound_guard(real, ["scripts/ui/pause_menu.gd"], v)["verdict"], "fail")


class GateCheckoutTests(unittest.TestCase):
    def test_checkout_moves_a_dirty_gate_tree_to_the_new_commit(self):
        import tempfile
        from review import checkout_detached
        with tempfile.TemporaryDirectory() as d:
            git = lambda *a: subprocess.run(["git", *a], cwd=d, capture_output=True, text=True, check=True).stdout.strip()
            git("init", "-q")
            git("config", "user.email", "t@t"); git("config", "user.name", "t")
            open(os.path.join(d, "project.pbxproj"), "w").write("old")
            git("add", "."); git("commit", "-q", "-m", "old")
            old = git("rev-parse", "HEAD")
            open(os.path.join(d, "project.pbxproj"), "w").write("new")
            git("commit", "-qam", "new")
            new = git("rev-parse", "HEAD")
            git("checkout", "-q", "--detach", old)
            open(os.path.join(d, "project.pbxproj"), "w").write("xcodegen output")
            from unittest import mock
            real_sh = lambda *a, cwd=None, **k: subprocess.run(a, cwd=cwd, capture_output=True, text=True)
            with mock.patch.object(_review, "sh", real_sh):
                self.assertTrue(checkout_detached(d, new))
                self.assertEqual(git("rev-parse", "HEAD"), new)
                self.assertFalse(checkout_detached(d, "0" * 40), "a bad commit reports failure")


class MergeDueTests(unittest.TestCase):
    def test_arbiter_merge_on_a_draft_still_merges_once_main_is_green(self):
        from review import merge_due
        ok = [{"state": "success", "description": "antigravity: pass"}]
        arb = [{"state": "success", "description": "arbiter: merge"}]
        pr = {"mergeable": "MERGEABLE", "isDraft": False}
        self.assertTrue(merge_due(pr, ok))
        self.assertTrue(merge_due(dict(pr, isDraft=True), arb), "fix rounds leave PRs as drafts")
        self.assertFalse(merge_due(dict(pr, isDraft=True), ok), "a draft is still being worked on")
        self.assertFalse(merge_due(dict(pr, mergeable="CONFLICTING"), ok))
        self.assertFalse(merge_due(pr, [{"state": "failure", "description": "x"}]))
        self.assertFalse(merge_due(pr, []))

    def test_merge_note_names_the_arbiter_when_it_decided(self):
        from review import merge_note
        self.assertEqual(merge_note(5, [{"state": "success", "description": "antigravity: pass"}]),
                         "Review passed, so the factory merged PR #5.")
        self.assertIn("arbiter decided", merge_note(5, [{"state": "success", "description": "arbiter: merge"}]))
        self.assertNotIn("Review passed", merge_note(5, [{"state": "success", "description": "arbiter: merge"}]))


class GateRerunTests(unittest.TestCase):
    def test_rerun_when_red_issue_closed(self):
        from review import gate_rerun_due
        st = {"main_red": {"sha": "abc", "issue": "PLA-9", "at": time.time()}, "main_checked": "abc"}
        self.assertTrue(gate_rerun_due(st, issues=[{"identifier": "PLA-1"}]))
        self.assertFalse(gate_rerun_due(st, issues=[{"identifier": "PLA-9"}]))
        self.assertFalse(gate_rerun_due(st, issues=None))
        self.assertFalse(gate_rerun_due({"main_red": None}, issues=[]))


class LinuxboxThinkingTests(unittest.TestCase):
    # Measured 2026-11-24: labeling with thinking off is 3 s vs 11 s (42 s worst), same labels.
    def test_issue_labeling_turns_qwen_thinking_off(self):
        sent = {}

        class Reply(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_urlopen(req, timeout):
            sent.update(json.loads(req.data))
            return Reply(b'{"choices":[{"message":{"content":"ok"}}]}')

        box = _review.localcfg.BOX  # not this machine's OpenCode config: its provider may have another name
        cfg = {"provider": {box: {"options": {"baseURL": "http://127.0.0.1:1/v1"}, "models": {}}}}
        with mock.patch.object(_review.urllib.request, "urlopen", fake_urlopen), \
                mock.patch.object(_review, "opencode_config", return_value=cfg):
            self.assertEqual(_real_ask_linuxbox("t", "d"), "ok")
        self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": False})


class RouterTests(unittest.TestCase):
    def test_parse_label_accepts_json_and_fences(self):
        from review import parse_label
        self.assertEqual(parse_label('{"kind":"art","difficulty":"hard","reason":"rig"}'),
                         {"kind": "art", "difficulty": "hard", "reason": "rig"})
        self.assertEqual(parse_label('```json\n{"kind": "code", "difficulty": "easy"}\n```')["kind"], "code")
        self.assertEqual(parse_label('<think>hmm {x}</think> {"kind":"sound","difficulty":"medium","reason":"r"}')["kind"], "sound")

    def test_parse_label_rejects_bad_output(self):
        from review import parse_label
        for bad in ["", "no json", '{"kind":"music","difficulty":"easy"}', '{"kind":"art","difficulty":"huge"}',
                    '{"kind":"art"}', "[1]"]:
            self.assertIsNone(parse_label(bad), bad)

    def test_tier_order_haiku_then_linuxbox_then_keywords(self):
        from unittest import mock
        import review
        good = '{"kind":"art","difficulty":"hard","reason":"rig"}'
        with mock.patch.object(review, "ask_haiku", return_value=good) as h, \
             mock.patch.object(review, "ask_linuxbox", return_value='{"kind":"code","difficulty":"easy","reason":"b"}') as b:
            self.assertEqual(review.classify_issue("t", "d")["source"], "haiku")
            b.assert_not_called()
        with mock.patch.object(review, "ask_haiku", return_value="garbage"), \
             mock.patch.object(review, "ask_linuxbox", return_value='{"kind":"code","difficulty":"easy","reason":"b"}'):
            self.assertEqual(review.classify_issue("t", "d")["source"], "linuxbox")
        with mock.patch.object(review, "ask_haiku", side_effect=OSError), \
             mock.patch.object(review, "ask_linuxbox", return_value="nope"):
            r = review.classify_issue("the oil up sound is gone", "")
            self.assertEqual((r["source"], r["kind"]), ("keywords", "sound"))

    def test_linuxbox_decide_first_when_confident(self):
        # 2026-11-18 comparison with Haiku on 28 issues: decide agreed 19 of 20 times at kind
        # confidence >= 0.8, and 4 of 8 below it, so low-confidence answers go to Haiku.
        from unittest import mock
        import review
        sure = {"decisions": {"kind": "art", "difficulty": "easy"}, "confidence": {"kind": 0.93, "difficulty": 0.9}}
        unsure = {"decisions": {"kind": "code", "difficulty": "easy"}, "confidence": {"kind": 0.55, "difficulty": 0.9}}
        haiku = '{"kind":"writing","difficulty":"easy","reason":"h"}'
        with mock.patch.object(review, "ask_decide", return_value=sure), \
             mock.patch.object(review, "ask_haiku", return_value=haiku) as h:
            r = review.classify_issue("t", "d")
            self.assertEqual((r["source"], r["kind"], r["difficulty"]), ("decide", "art", "easy"))
            h.assert_not_called()
        with mock.patch.object(review, "ask_decide", return_value=unsure), \
             mock.patch.object(review, "ask_haiku", return_value=haiku):
            self.assertEqual(review.classify_issue("t", "d")["source"], "haiku")
        with mock.patch.object(review, "ask_decide", side_effect=OSError("502")), \
             mock.patch.object(review, "ask_haiku", return_value=haiku):
            self.assertEqual(review.classify_issue("t", "d")["source"], "haiku")

    def test_classifier_default_chain_unchanged(self):
        from unittest import mock
        import projectcfg, review
        self.assertIn("classifier", projectcfg.KNOWN)
        self.assertEqual(review.CLASSIFIER, "")
        self.assertEqual(review.parse_classifier_chain(""), [("decide", None), ("haiku", None), ("local", None), ("keywords", None)])
        self.assertEqual(review.parse_classifier_chain("gemini-api:gemini-2.5-flash-lite, agy:gemini-helium, keywords"),
                         [("gemini-api", "gemini-2.5-flash-lite"), ("agy", "gemini-helium"), ("keywords", None)])
        haiku = '{"kind":"writing","difficulty":"easy","reason":"h"}'
        with mock.patch.object(review, "CLASSIFIER", ""), \
             mock.patch.object(review, "ask_decide", side_effect=OSError("down")), \
             mock.patch.object(review, "ask_haiku", return_value=haiku) as h, \
             mock.patch.object(review, "ask_gemini_api") as g, \
             mock.patch.object(review, "ask_agy") as a:
            r = review.classify_issue("t", "d")
            self.assertEqual((r["source"], r["kind"]), ("haiku", "writing"))
            h.assert_called_once()
            g.assert_not_called()
            a.assert_not_called()

    def test_classifier_gemini_api_structured_json_and_missing_key_fallback(self):
        import io, json
        from unittest import mock
        import review
        captured = {}

        def fake_urlopen(req, timeout=30):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode())
            payload = {"candidates": [{"content": {"parts": [{"text": '{"kind":"art","difficulty":"hard","reason":"rig"}'}]}}]}
            return io.BytesIO(json.dumps(payload).encode())

        secret = "test-secret-gemini-key-xyz"
        with mock.patch.object(review, "CLASSIFIER", "gemini-api:gemini-2.5-flash-lite,agy:gemini-helium,keywords"), \
             mock.patch.object(review, "get", return_value=secret), \
             mock.patch.object(review.urllib.request, "urlopen", side_effect=fake_urlopen), \
             mock.patch.object(review, "ask_agy") as a:
            r = review.classify_issue("Hero sprite", "Draw hero")
            self.assertEqual((r["source"], r["kind"], r["difficulty"], r["reason"]), ("gemini-api", "art", "hard", "rig"))
            a.assert_not_called()
            self.assertIn("generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-lite:generateContent", captured["url"])
            self.assertNotIn(secret, captured["url"])
            self.assertEqual(captured["headers"].get("x-goog-api-key"), secret)
            gen_cfg = captured["body"]["generationConfig"]
            self.assertEqual(gen_cfg["responseMimeType"], "application/json")
            self.assertEqual(gen_cfg["responseSchema"]["required"], ["kind", "difficulty", "reason"])

        # Missing GEMINI_API_KEY falls through to next tier and never prints any key
        stderr = io.StringIO()
        with mock.patch.object(review, "CLASSIFIER", "gemini-api,keywords"), \
             mock.patch.object(review, "get", return_value=""), \
             mock.patch("sys.stderr", stderr):
            r = review.classify_issue("the oil up sound is gone", "")
            self.assertEqual((r["source"], r["kind"]), ("keywords", "sound"))
            self.assertIn("gemini-api failed", stderr.getvalue())

        # Error text containing the key is never logged for gemini-api (type + HTTP status only)
        stderr = io.StringIO()
        with mock.patch.object(review, "CLASSIFIER", "gemini-api,keywords"), \
             mock.patch.object(review, "get", return_value=secret), \
             mock.patch.object(review, "ask_gemini_api", side_effect=OSError(f"boom {secret}")), \
             mock.patch("sys.stderr", stderr):
            r = review.classify_issue("the oil up sound is gone", "")
            self.assertEqual(r["source"], "keywords")
            self.assertNotIn(secret, stderr.getvalue())
            self.assertNotIn("boom", stderr.getvalue())
            self.assertIn("OSError", stderr.getvalue())

        # Real ask_gemini_api with embedded CR/LF in GEMINI_API_KEY rejects before urlopen and never leaks key
        import urllib.error
        for bad_key in (f"part1\r{secret}", f"part1\n{secret}"):
            stderr = io.StringIO()
            with mock.patch.object(review, "CLASSIFIER", "gemini-api,keywords"), \
                 mock.patch.object(review, "get", return_value=bad_key), \
                 mock.patch("sys.stderr", stderr):
                r = review.classify_issue("the oil up sound is gone", "")
                self.assertEqual(r["source"], "keywords")
                self.assertNotIn(secret, stderr.getvalue())
                self.assertNotIn("part1", stderr.getvalue())
                self.assertIn("gemini-api failed", stderr.getvalue())

        # Trailing whitespace on a valid key is stripped before calling urlopen
        captured.clear()
        with mock.patch.object(review, "CLASSIFIER", "gemini-api,keywords"), \
             mock.patch.object(review, "get", return_value=f"{secret}\r\n"), \
             mock.patch.object(review.urllib.request, "urlopen", side_effect=fake_urlopen):
            r = review.classify_issue("Hero sprite", "Draw hero")
            self.assertEqual(r["source"], "gemini-api")
            self.assertEqual(captured["headers"].get("x-goog-api-key"), secret)

        # HTTPError logs status code only
        stderr = io.StringIO()
        http_err = urllib.error.HTTPError("https://example.invalid", 403, f"bad {secret}", {}, io.BytesIO(b""))
        with mock.patch.object(review, "CLASSIFIER", "gemini-api,keywords"), \
             mock.patch.object(review, "get", return_value=secret), \
             mock.patch.object(review, "ask_gemini_api", side_effect=http_err), \
             mock.patch("sys.stderr", stderr):
            r = review.classify_issue("the oil up sound is gone", "")
            self.assertEqual(r["source"], "keywords")
            self.assertNotIn(secret, stderr.getvalue())
            self.assertIn("HTTPError 403", stderr.getvalue())

    def test_classifier_agy_model(self):
        import subprocess
        from unittest import mock
        import review
        ans = '{"kind":"code","difficulty":"medium","reason":"bug fix"}'
        proc = subprocess.CompletedProcess(args=[], returncode=0, stdout=ans, stderr="")
        with mock.patch.object(review, "CLASSIFIER", "agy:gemini-helium,decide"), \
             mock.patch.object(review, "sh", return_value=proc) as mock_sh, \
             mock.patch.object(review, "ask_decide") as d, \
             mock.patch.object(review, "ask_haiku") as h:
            r = review.classify_issue("Fix pause", "Menu bug")
            self.assertEqual((r["source"], r["kind"], r["difficulty"]), ("agy", "code", "medium"))
            d.assert_not_called()
            h.assert_not_called()
            args = mock_sh.call_args[0]
            self.assertEqual(args[:6], ("agy", "--model", "gemini-helium", "--output-format", "text", "-p"))
            self.assertIn("Fix pause", args[6])

        # Default agy model when omitted, and fallback to decide when agy fails
        fail_proc = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="err")
        sure = {"decisions": {"kind": "sound", "difficulty": "easy"}, "confidence": {"kind": 0.95, "difficulty": 0.9}}
        with mock.patch.object(review, "CLASSIFIER", "agy,decide"), \
             mock.patch.object(review, "sh", return_value=fail_proc) as mock_sh, \
             mock.patch.object(review, "ask_decide", return_value=sure):
            r = review.classify_issue("sfx", "missing")
            self.assertEqual((r["source"], r["kind"]), ("decide", "sound"))
            self.assertEqual(mock_sh.call_args[0][:3], ("agy", "--model", "gemini-helium"))

        # Even without trailing keywords, failing all configured tiers falls back to keywords
        with mock.patch.object(review, "CLASSIFIER", "agy:gemini-helium"), \
             mock.patch.object(review, "sh", return_value=fail_proc):
            r = review.classify_issue("the oil up sound is gone", "")
            self.assertEqual((r["source"], r["kind"]), ("keywords", "sound"))

    def test_classifier_unknown_entry_falls_through(self):
        import io
        from unittest import mock
        import review
        stderr = io.StringIO()
        with mock.patch.object(review, "CLASSIFIER", "bogus,keywords"), \
             mock.patch("sys.stderr", stderr):
            r = review.classify_issue("the oil up sound is gone", "")
            self.assertEqual((r["source"], r["kind"]), ("keywords", "sound"))
            self.assertIn("unknown classifier: bogus", stderr.getvalue())

    def test_label_is_cached_until_text_changes(self):
        from unittest import mock
        import review
        st, issue = {}, {"identifier": "PLA-9", "id": "u1", "title": "t", "description": "d"}
        ans = '{"kind":"art","difficulty":"easy","reason":"r"}'
        with mock.patch.object(review, "ask_haiku", return_value=ans) as h:
            review.issue_label(issue, st)
            review.issue_label(issue, st)
            self.assertEqual(h.call_count, 1)
            issue["description"] = "changed"
            review.issue_label(issue, st)
            self.assertEqual(h.call_count, 2)

    def test_hero_defeat_is_art_not_opencode(self):
        label = {"kind": "art", "difficulty": "medium", "reason": "rig"}
        self.assertEqual(route_agent("The defeat of heroes is jenk", "they fall over backwards", label), "codex")
        self.assertTrue(review_no_opencode(label))

    def test_label_routing_rules(self):
        r = lambda kind, diff="medium": route_agent("t", "d", {"kind": kind, "difficulty": diff, "reason": ""})
        self.assertEqual(r("design"), "antigravity")
        self.assertEqual(r("sound"), "antigravity")
        self.assertEqual(r("writing"), "opencode")
        self.assertEqual(r("writing", "hard"), "codex")
        self.assertEqual(r("art"), "codex")
        self.assertEqual(r("code"), "codex")
        self.assertEqual(route_agent("t", "[agent=claude] x", {"kind": "art", "difficulty": "easy", "reason": ""}), "claude")

    def test_hard_and_art_never_reach_opencode(self):
        for diff in ("easy", "hard"):
            for kind in ("art", "code", "writing"):
                label = {"kind": kind, "difficulty": diff, "reason": ""}
                agent = review_balance(label)
                if kind == "art" or diff == "hard":
                    self.assertNotEqual(agent, "opencode", label)

    def test_dispatch_uses_label_and_logs(self):
        from unittest import mock
        import review, io, contextlib
        calls = []
        issue = {"identifier": "PLA-8", "id": "z", "title": "heroes fall over", "delegate": None,
                 "description": "animation is jenky", "state": {"type": "unstarted"}}
        ans = '{"kind":"art","difficulty":"medium","reason":"hero rig animation"}'
        out = io.StringIO()
        with mock.patch.object(review, "ask_haiku", return_value=ans), \
             mock.patch.object(review, "linear", lambda q, v, **k: calls.append(v) or {}), \
             mock.patch.object(review, "codex_ok", lambda st: False), \
             mock.patch.object(review, "agy_ok", lambda st: False), \
             mock.patch.object(review, "grok_ok", lambda st: False), \
             mock.patch.object(review, "opencode_up", lambda st: True), \
             contextlib.redirect_stdout(out):
            review.dispatch([issue], {})
        self.assertIn("agent=claude", calls[-1]["d"].replace("\\", ""))  # art never opencode; codex and agy out
        self.assertIn("PLA-8: haiku art/medium", out.getvalue())


def review_no_opencode(label):
    import review
    return review.no_opencode(label)


def review_balance(label):
    import review
    agent = route_agent("t", "d", label)
    return balance(agent, review.no_opencode(label), codex_ok=False, loads={"antigravity": 9, "opencode": 0}) \
        if agent == "codex" else agent


class RelayPrCommentsTests(unittest.TestCase):
    PR = {"number": 206, "headRefName": "examplefactory/pla-231-oak"}

    def run_relay(self, rows, st, pr_open=True):
        from unittest import mock
        import review, io, contextlib
        sent, out = [], io.StringIO()
        with mock.patch.object(review, "OWNER_LOGIN", "owner-login"), mock.patch.object(review, "pr_comment_rows", lambda n: rows), \
             mock.patch.object(review, "pr_open", lambda n: pr_open), \
             mock.patch.object(review, "issue", lambda key: {"id": "iid", "description": ""}), \
             mock.patch.object(review, "comment", lambda i, b, as_owner=False: sent.append((i, b, as_owner))), \
             contextlib.redirect_stdout(out):
            review.relay_pr_comments([self.PR], st)
        return sent, out.getvalue()

    @staticmethod
    def row(id, body, author="owner-login", where=None):
        return {"id": id, "author": author, "body": body, "where": where}

    def test_first_run_seeds_without_relaying_then_relays_new_once(self):
        st = {}
        sent, _ = self.run_relay([self.row("c1", "old")], st)
        self.assertEqual(sent, [])
        rows = [self.row("c1", "old"), self.row("c2", "those are ugly")]
        sent, out = self.run_relay(rows, st)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "iid")
        self.assertTrue(sent[0][2])
        self.assertIn("@examplefactory Owner comment on PR #206 (GitHub): those are ugly", sent[0][1])
        self.assertIn("PR #206", out)
        sent, _ = self.run_relay(rows, st)
        self.assertEqual(sent, [])

    def test_skips_factory_marked_adversarial_and_other_authors(self):
        st = {"pr_relay": {"seen": [], "sent": {}}}
        rows = [self.row("c1", "shots <!-- factory -->"), self.row("c2", "**Adversarial review (x): FAIL**"),
                self.row("c3", "hi", author="linear-code"), self.row("c4", "  ")]
        sent, _ = self.run_relay(rows, st)
        self.assertEqual(sent, [])

    def test_skips_unmarked_builder_evidence_but_keeps_owner_images(self):
        # appthree #69: the builder posted screenshots without the factory mark, four times; each woke the builder again
        st = {"pr_relay": {"seen": [], "sent": {}}}
        shot = "![x](https://github.com/user-attachments/assets/4ecd721d-952a-4399-89a0-72e60dd00a42)"
        rows = [self.row("c1", f"Head ce343eb. New simulator screenshots (iPhone 17 Pro): map.\n\n{shot}"),
                self.row("c2", f"Screenshots, iPhone 17 Pro simulator, from `NinetiesFlowTests` at head 0061c74: map\n\n{shot}"),
                self.row("c3", f"the sign is cut off here\n\n{shot}"),
                self.row("c4", "head ce343eb still has the old frame")]
        sent, _ = self.run_relay(rows, st)
        self.assertEqual([b.split("(GitHub): ")[1][:12] for _, b, _ in sent], ["the sign is ", "head ce343eb"])

    def test_skips_builder_evidence_with_the_head_sha_in_backticks(self):
        # appthree #97 (PLA-1239): "head `32c52e0`" was relayed after the merge and reopened the Done issue
        st = {"pr_relay": {"seen": [], "sent": {}}}
        body = ("Screen recording of the full power-up chain on the iPhone 17 Pro test simulator (`-uiTesting`, "
                "head `32c52e0`).\n\nhttps://github.com/user-attachments/assets/624fd244-591d-41fb-9207-1e0c25c20cec")
        sent, _ = self.run_relay([self.row("c1", body)], st)
        self.assertEqual(sent, [])

    def test_skips_builder_report_with_uploads_and_code_names(self):
        # a builder fix-round report with two audio uploads, code names, no head SHA: relayed, it woke the builder again
        st = {"pr_relay": {"seen": [], "sent": {}}}
        clip = "https://github.com/user-attachments/assets/7b0f2a98-cc9d-4aa3-8d22-29ca987b8d30"
        body = ("Fix round: new test `testNotesCoverEveryPitch` (fires 0..30 in `gameplayNotes`). Clips: `chain-before`, "
                f"`chain-after`.\n\n{clip}")
        sent, _ = self.run_relay([self.row("c1", body), self.row("c2", f"the `after` clip is too loud\n\n{clip}")], st)
        self.assertEqual([b.split("(GitHub): ")[1][:9] for _, b, _ in sent], ["the `afte"])

    def test_a_pr_merged_in_this_pass_gets_no_relay(self):
        # appthree #97: merged 8 s before the relay step; the relay woke the builder and reopened the Done issue
        st = {"pr_relay": {"seen": [], "sent": {}}}
        sent, out = self.run_relay([self.row("c1", "nice work")], st, pr_open=False)
        self.assertEqual(sent, [])
        self.assertIn("c1", st["pr_relay"]["seen"])
        self.assertIn("not open", out)

    def test_inline_comment_includes_path_and_line(self):
        st = {"pr_relay": {"seen": [], "sent": {}}}
        sent, _ = self.run_relay([self.row("i9", "move this", where="Appone/Tube.swift:42")], st)
        self.assertIn("Appone/Tube.swift:42", sent[0][1])
        self.assertIn("move this", sent[0][1])

    def test_rate_limit_three_per_pr_per_hour(self):
        st = {"pr_relay": {"seen": [], "sent": {}}}
        rows = [self.row(f"c{n}", f"note {n}") for n in range(5)]
        sent, out = self.run_relay(rows, st)
        self.assertEqual(len(sent), 3)
        self.assertIn("rate limit", out)

    def test_failed_first_run_seeds_again_later(self):
        from unittest import mock
        import review
        st = {}
        with mock.patch.object(review, "pr_comment_rows", mock.Mock(side_effect=RuntimeError("gh down"))):
            review.relay_pr_comments([self.PR], st)
        self.assertNotIn("pr_relay", st)


class LocalTrialTests(unittest.TestCase):
    def setUp(self):
        from review import local_trial
        self.trial = local_trial


    def test_easy_work_goes_local_without_trial_slots(self):
        # Owner 2026-11-21: route more easy work to linuxbox, always, not only in a counted trial.
        self.assertEqual(self.trial({}, "codex", "Fix typo in settings label", "", {"kind": "code"}), "opencode")
        self.assertEqual(self.trial({}, "codex", "Add a row to the end card", "",
                                    {"kind": "code", "difficulty": "easy"}), "opencode")
        self.assertEqual(self.trial({}, "codex", "Add a row to the end card", "",
                                    {"kind": "code", "difficulty": "medium"}), "codex")

    def test_easy_claude_work_goes_local_first(self):
        # Owner 2026-12-08: route all small, easy issues to linuxbox first; a stall falls back to Claude.
        self.assertEqual(self.trial({}, "claude", "Fix typo in settings label", "", {"kind": "code"}), "opencode")
        self.assertEqual(self.trial({}, "claude", "Add a row to the end card", "[model=haiku]",
                                    {"kind": "code", "difficulty": "easy"}), "opencode")
        self.assertEqual(self.trial({}, "claude", "Add a row to the end card", "[model=sonnet]",
                                    {"kind": "code", "difficulty": "easy"}), "claude")
        self.assertEqual(self.trial({}, "claude", "Fix typo", "[agent=claude]", {"kind": "code", "difficulty": "easy"}), "claude")
        self.assertEqual(self.trial({}, "claude", "Add a row to the end card", "",
                                    {"kind": "code", "difficulty": "medium"}), "claude")

    def test_work_that_needs_a_screenshot_stays_off_linuxbox(self):
        # linuxbox log 11-13..11-24: qwen3.8-flash-next cannot view images; 4 runs failed on PNG/JPG evidence.
        # Fixed: a local model with no image input, so the live OpenCode config does not decide the result.
        import review
        with mock.patch.object(review, "sees_images", lambda m: False):
            for title, desc in [("Fix typo in settings label", "Attach a screenshot of the Settings screen."),
                                ("Move the hint label up", "See the attached image: ![x](https://x/a.png)"),
                                ("Make the end card banner visible", "")]:
                self.assertEqual(self.trial({}, "codex", title, desc, {"kind": "code", "difficulty": "easy"}), "codex", title)
            self.assertEqual(self.trial({}, "codex", "Fix typo in a code comment", "", {"kind": "code"}), "opencode")

    def test_screenshot_work_goes_local_when_the_local_model_sees_images(self):
        # Owner 2026-12-05: Qwen4-35B-A3B reads images; art work still stays off linuxbox.
        import review
        with mock.patch.object(review, "sees_images", lambda m: True):
            self.assertEqual(self.trial({}, "codex", "Fix typo in settings label", "Attach a screenshot of the Settings screen.",
                                        {"kind": "code", "difficulty": "easy"}), "opencode")
            self.assertEqual(self.trial({}, "codex", "Make the end card banner visible", "", {"kind": "code", "difficulty": "easy"}), "opencode")
            self.assertEqual(self.trial({}, "codex", "Small tweak to boss art", "", {"kind": "code", "difficulty": "easy"}), "codex")

    def test_hard_tagged_art_and_sound_work_keep_agent(self):
        st = {}
        self.assertEqual(self.trial(st, "codex", "Rework the physics step", "", {"kind": "code"}), "codex")
        self.assertEqual(self.trial(st, "codex", "Fix typo", "[agent=codex]", {"kind": "code"}), "codex")
        self.assertEqual(self.trial(st, "codex", "Small tweak to boss art", "", {"kind": "art"}), "codex")
        self.assertEqual(self.trial(st, "antigravity", "Small sound tweak", "", {"kind": "sound"}), "antigravity")


class MediumTrialTests(unittest.TestCase):
    """Owner 2026-12-28: the local model tries medium code cards, always with a step plan, one at a time per project."""
    MODEL = "linuxbox/linuxbox-model"

    def run_dispatch(self, cards, plan="1. Edit A.swift.", on=True, up=True, difficulty="medium", kind="code"):
        import review
        sent = {}
        plans = []

        def make_plan(title, desc, key=""):
            plans.append(key)
            return plan
        patches = dict(
            LOCAL_MEDIUM=on, oc_local_model=lambda: self.MODEL, sees_images=lambda m: False,
            issue_label=lambda i, st: {"kind": kind, "difficulty": difficulty, "reason": "", "source": "decide"},
            log_label=lambda *a: None, check_model=lambda st, m: up if m == self.MODEL else False,
            codex_ok=lambda st: False, agy_ok=lambda st: False, grok_ok=lambda st: False, other_vendor_counts=lambda: {},
            local_plan=make_plan, delegate_to_factory=lambda iid, desc: sent.__setitem__(iid, desc))
        with mock.patch.multiple(review, create=True, **patches):
            review.dispatch(cards, {})
        return sent, plans

    def card(self, key="PLA-1", desc="The score resets on resume. Keep it in GameState.", **kw):
        return {"identifier": key, "id": key, "title": "Rework the score reset", "delegate": None, "priority": 3,
                "description": desc, "state": {"type": "unstarted"}, **kw}

    def test_medium_code_goes_local_with_a_plan(self):
        import review
        sent, _ = self.run_dispatch([self.card()])
        desc = sent["PLA-1"]
        self.assertEqual(review.builder_for(desc), "opencode")
        self.assertEqual(review.desc_model(desc), self.MODEL)
        self.assertEqual(desc.count(f"## {review.PLAN_MARK}"), 1)
        self.assertIn("1. Edit A.swift.", desc)

    def test_one_trial_at_a_time_per_project(self):
        import review
        sent, plans = self.run_dispatch([self.card("PLA-1"), self.card("PLA-2")])
        self.assertEqual([review.builder_for(sent[k]) for k in ("PLA-1", "PLA-2")], ["opencode", "claude"])
        self.assertEqual(plans, ["PLA-1"])
        running = self.card("PLA-0", sent["PLA-1"], delegate={"id": "x"}, state={"type": "started"})
        again, _ = self.run_dispatch([running, self.card("PLA-3")])
        self.assertEqual(review.builder_for(again["PLA-3"]), "claude")

    def test_no_plan_means_no_local_build(self):
        import review
        sent, _ = self.run_dispatch([self.card()], plan=None)
        self.assertEqual(review.builder_for(sent["PLA-1"]), "claude")
        self.assertNotIn(self.MODEL, sent["PLA-1"])

    def test_cards_that_stay_with_the_strong_builders(self):
        import review
        cases = [("off", {}, {"on": False}), ("model down", {}, {"up": False}), ("hard", {}, {"difficulty": "hard"}),
                 ("sound", {}, {"kind": "sound"}), ("urgent", {"priority": 1}, {}), ("no spec", {"desc": ""}, {}),
                 ("tagged", {"desc": "[agent=claude]\n\nKeep the score."}, {}),
                 ("model tag", {"desc": "[model=opus]\n\nKeep the score."}, {}),
                 ("needs eyes", {"desc": "Attach a screenshot of the end card."}, {})]
        for name, card, setup in cases:
            with self.subTest(name):
                sent, plans = self.run_dispatch([self.card(**card)], **setup)
                self.assertEqual(review.builder_for(sent["PLA-1"]), "claude")
                self.assertEqual(plans, [])

    def test_a_failed_review_leaves_the_local_model(self):
        import review
        sent, _ = self.run_dispatch([self.card()])
        trial = sent["PLA-1"]
        self.assertEqual(review.trial_fix_builder("opencode", trial), "claude")
        linear_escaped = trial.replace("[", "\\[").replace("]", "\\]")
        self.assertEqual(review.trial_fix_builder("opencode", linear_escaped), "claude")
        self.assertEqual(review.trial_fix_builder("opencode", "[agent=opencode] easy card"), "opencode")
        self.assertEqual(review.trial_fix_builder("codex", trial), "codex")


class FixBuilderTests(unittest.TestCase):
    def test_fix_round_with_image_findings_leaves_the_local_model(self):
        # PR #558 (2026-11-24): a stale-screenshot blocker went to linuxbox, which cannot view images.
        import review
        from review import fix_builder
        with mock.patch.object(review, "opencode_config", lambda: {}):
            self.assertEqual(fix_builder("opencode", "**blocker** `docs/screenshots/a.png:1` Stale screenshot.", "linuxbox/linuxbox-model"), "claude")
        self.assertEqual(fix_builder("opencode", "**major** `Foo.swift:3` wrong count"), "opencode")
        self.assertEqual(fix_builder("codex", "**blocker** stale screenshot"), "codex")

    def test_image_findings_stay_with_an_opencode_model_that_sees_images(self):
        import review
        with mock.patch.object(review, "opencode_config", lambda: {"provider": {"linuxbox": {"models": {
                "qwen4": {"modalities": {"input": ["text", "image"]}}, "old": {}}}}}):
            self.assertTrue(review.sees_images("linuxbox/qwen4"))
            self.assertFalse(review.sees_images("linuxbox/old"))
            self.assertFalse(review.sees_images(None))
            f = "**blocker** `docs/screenshots/a.png:1` Stale screenshot."
            self.assertEqual(review.fix_builder("opencode", f, "linuxbox/qwen4"), "opencode")
            self.assertEqual(review.fix_builder("opencode", f, "linuxbox/old"), "claude")


class LinearStatsTests(unittest.TestCase):
    def test_stats(self):
        import calendar as cal
        from review import linear_stats
        now = cal.timegm((2026, 11, 18, 18, 0, 0))
        open_issues = [
            {"identifier": "PLA-1", "title": "A", "state": {"type": "unstarted"}, "createdAt": "2026-11-10T18:00:00Z"},
            {"identifier": "PLA-2", "title": "B", "state": {"type": "started"}, "createdAt": "2026-11-18T10:00:00Z"},
            {"identifier": "PLA-3", "title": "C (owner)", "state": {"type": "backlog"}, "createdAt": "2026-11-17T18:00:00Z"},
        ]
        done = [
            {"createdAt": "2026-11-18T08:00:00Z", "completedAt": "2026-11-18T10:00:00Z"},   # 2 h, today
            {"createdAt": "2026-11-16T00:00:00Z", "completedAt": "2026-11-16T04:00:00Z"},   # 4 h
            {"createdAt": "2026-11-15T00:00:00Z", "completedAt": "2026-11-15T10:00:00Z"},   # 10 h
            {"createdAt": "2026-11-01T00:00:00Z", "completedAt": "2026-11-05T00:00:00Z"},   # older than 7 days
        ]
        s = linear_stats(open_issues, done, now, today_start=cal.timegm((2026, 11, 18, 6, 0, 0)))
        self.assertEqual(s["todo"], 1)
        self.assertEqual(s["in_progress"], 1)
        self.assertEqual(s["owner"], 1)
        self.assertEqual(s["done_today"], 1)
        self.assertEqual(s["done_7d"], 3)
        self.assertEqual(s["cycle_hours"], 4.0)
        self.assertEqual(s["oldest"], ["PLA-1", 8])


class DoneThisWeekTests(unittest.TestCase):
    def test_counts_only_this_lanes_project(self):
        import review as r
        seen = []

        def fetch(q, v, as_owner=False):
            seen.append((q, v))
            return {"issues": {"nodes": [{"createdAt": "a", "completedAt": "b"}], "pageInfo": {"hasNextPage": False, "endCursor": None}}}

        self.assertEqual(len(r.done_this_week(fetch)), 1)
        self.assertIn("project:{name:{eq:$p}}", seen[0][0])
        self.assertEqual(seen[0][1]["p"], r.PROJECT)


class LinearStatsDuplicateTests(unittest.TestCase):
    def test_duplicates_are_not_open_work(self):
        from review import linear_stats
        open_issues = [{"identifier": "PLA-221", "title": "x", "state": {"type": "duplicate"}, "createdAt": "2026-11-16T00:49:00Z"},
                       {"identifier": "PLA-348", "title": "y", "state": {"type": "started"}, "createdAt": "2026-11-18T18:31:00Z"}]
        s = linear_stats(open_issues, [], 1795030000)
        self.assertEqual(s["oldest"][0], "PLA-348")
        self.assertEqual((s["todo"], s["in_progress"]), (0, 1))


class PrNotesTests(unittest.TestCase):
    def test_keeps_clarifications_and_drops_reviews_and_bot_noise(self):
        from review import pr_notes
        comments = [
            "**Adversarial review (codex): FAIL**\n- x\n\n<!-- factory -->",
            "<!-- factory -->\nClarification from the issue author: keep the first sentence.",
            "> **Tip:** I will respond to comments\n<!-- generated-by-cyrus -->",
            "Please also keep the haiku as is.",
        ]
        self.assertEqual(pr_notes(comments), "Clarification from the issue author: keep the first sentence.\n\n"
                                              "Please also keep the haiku as is.")
        self.assertEqual(pr_notes([]), "")


class CodexOutRerouteTests(unittest.TestCase):
    def test_art_moves_to_antigravity_and_code_to_claude(self):
        from review import codex_out_desc
        art = "\\[agent=codex\\] \\[model=gpt-6.1-terra\\]\n\nPaint the poses."
        new = codex_out_desc(art, art=True).replace("\\", "")
        self.assertIn("[agent=antigravity]", new)
        self.assertNotIn("codex", new)
        self.assertIn("Paint the poses.", new)
        code = "[agent=codex] [model=gpt-6.1-terra]\n\nFix the test."
        new = codex_out_desc(code, art=False)
        self.assertNotIn("codex", new)
        self.assertIn("[agent=opencode]", new)  # owner 2026-11-19: give linuxbox more LLM work
        self.assertIn(f"[model={TIERS['opencode']['easy']}]", new)

    def test_art_waiting_on_a_down_antigravity_returns_to_codex(self):
        # PLA-496, Nov 22: art moved to Antigravity when Codex ran out; Antigravity then went down for 2 days and
        # Codex came back, but nothing moved the issue back, so it sat idle.
        from review import agy_returns
        issues = [
            {"identifier": "PLA-1", "state": {"type": "started"}, "description": "[agent=antigravity] x"},
            {"identifier": "PLA-2", "state": {"type": "started"}, "description": "[agent=codex] x"},
            {"identifier": "PLA-3", "state": {"type": "completed"}, "description": "[agent=antigravity] x"},
        ]
        got = [i["identifier"] for i in agy_returns(issues, live=set(), codex_up=True, agy_up=False)]
        self.assertEqual(got, ["PLA-1"])
        self.assertEqual(agy_returns(issues, live=set(), codex_up=True, agy_up=True), [])

    def test_art_goes_to_linuxbox_when_codex_and_antigravity_are_both_out(self):
        # Owner, Nov 22: "why do I have to ask to use linuxbox for art?" Never stall art on a down provider.
        from review import codex_out_desc, agy_returns, agy_return_desc
        new = codex_out_desc("[agent=codex] Coal scarab legs", art=True, agy_up=False).replace("\\", "")
        self.assertIn("[agent=claude]", new)
        self.assertIn("[model=opus]", new)
        issues = [{"identifier": "PLA-1", "state": {"type": "started"}, "description": "[agent=antigravity] x"}]
        self.assertEqual([i["identifier"] for i in agy_returns(issues, set(), codex_up=False, agy_up=False)], ["PLA-1"])
        self.assertIn("[model=opus]", agy_return_desc("[agent=antigravity] x", codex_up=False))
        self.assertIn("[agent=codex]", agy_return_desc("[agent=antigravity] x", codex_up=True))

    def test_fix_round_drops_open_blockers_so_cyrus_does_not_park_it(self):
        # PR #481, Nov 22: Cyrus parked the fix round for an hour because PLA-510 was still blocked by PLA-509.
        # The PR already exists, so the blocker no longer orders the work.
        from review import open_blocker_relations
        iss = {"inverseRelations": {"nodes": [
            {"id": "r1", "type": "blocks", "issue": {"identifier": "PLA-509", "state": {"type": "started"}}},
            {"id": "r2", "type": "blocks", "issue": {"identifier": "PLA-500", "state": {"type": "completed"}}},
            {"id": "r3", "type": "related", "issue": {"identifier": "PLA-501", "state": {"type": "started"}}},
        ]}}
        self.assertEqual(open_blocker_relations(iss), [("r1", "PLA-509")])
        self.assertEqual(open_blocker_relations({}), [])

    def test_agent_build_dirs_in_tmp_are_cleanup_targets(self):
        # Nov 22: agents' -derivedDataPath folders (/tmp/pla454, /tmp/pla-488-main-…) held ~15 GB; cleanup never saw them.
        from review import is_agent_tmp
        for name in ("pla454", "pla-488-main-2b1bb8be", "pla417dd", "PLA-12-x"):
            self.assertTrue(is_agent_tmp(name), name)
        for name in ("claude-501", "appone-testflight.abc", "x.wav", "plan.txt"):
            self.assertFalse(is_agent_tmp(name), name)

    def test_dead_simulator_containers_are_cleanup_targets(self):
        # Nov 29: each test install left the old app container in the test simulator's containermanagerd/Dead
        # folder: 296 entries, 32 GB, and the Mac disk reached 99%.
        import tempfile
        from review import dead_sim_containers
        with tempfile.TemporaryDirectory() as root:
            dead = os.path.join(root, "UDID-1", "data", "Library", "Caches", "com.apple.containermanagerd", "Dead")
            os.makedirs(os.path.join(dead, "A"))
            os.makedirs(os.path.join(root, "UDID-2", "data"))
            self.assertEqual([p for p, _ in dead_sim_containers(root)], [os.path.join(dead, "A")])
        self.assertEqual(dead_sim_containers("/no/such/dir"), [])

    def test_live_session_with_no_cyrus_event_for_45_minutes_is_hung(self):
        # PLA-515, Nov 22: the session process lived 88 minutes at 0% CPU, silent for 75; it held one of 5 slots
        # while 10 jobs waited. Busy sessions log tool_progress every few seconds, even during long test runs.
        from review import silent_sessions
        log = ("2026-11-22T18:06:18.754Z [INFO ] [EdgeWorker] {session=a, platform=linear, issue=PLA-515} [event:message_emitted]\n"
               "2026-11-22T19:20:00.000Z [INFO ] [EdgeWorker] {session=b, platform=linear, issue=PLA-531} [event:message_emitted]\n")
        now = epoch_of("2026-11-22T19:21:00Z")
        self.assertEqual(silent_sessions(log, {"PLA-515", "PLA-531", "PLA-9"}, now), ["PLA-515"])
        self.assertEqual(silent_sessions(log, {"PLA-515"}, epoch_of("2026-11-22T18:40:00Z")), [])

    def test_hung_check_stops_only_this_lanes_sessions(self):
        # Dec 15: two other lane loops each killed a hung session of a third lane; the issue was not in their
        # list, so nobody woke it and its own loop had to rescue it later. Each lane heals its own issues.
        from unittest import mock
        import review
        log = "2026-12-15T06:00:00.000Z [INFO ] [EdgeWorker] {session=a, platform=linear, issue=PLA-9} [event:x]\n"
        lsof = "p4242\ncclaude\nn/Users/x/.cyrus/worktrees/PLA-9\n"
        killed = []
        with mock.patch.object(review, "read_cyrus_log", return_value=log), \
                mock.patch.object(review, "sh", return_value=mock.Mock(stdout=lsof)), \
                mock.patch.object(review, "stop_idle_opencode"), \
                mock.patch.object(review, "comment"), \
                mock.patch.object(review.os, "kill", side_effect=lambda pid, sig: killed.append(pid)):
            review.stop_hung({}, [{"identifier": "PLA-1", "id": "i1", "description": ""}], {"PLA-9"},
                             epoch_of("2026-12-15T07:00:00Z"))
        self.assertEqual(killed, [])

    def test_silent_session_that_waits_for_the_test_lock_is_not_hung(self):
        # Dec 28: a session waited 45 minutes in line for the one simulator and was killed as hung. `lockf` has its own
        # time limit, so a session with a `lockf` in its worktree is busy. A silent one without it still stops.
        from unittest import mock
        import review
        log = "".join(f"2026-12-28T06:00:00.000Z [INFO ] [EdgeWorker] {{session=a, platform=linear, issue={k}}} [event:x]\n"
                      for k in ("PLA-1", "PLA-2"))
        lsof = ("p41\ncclaude\nn/Users/x/.cyrus/worktrees/PLA-1\np42\nclockf\nn/Users/x/.cyrus/worktrees/PLA-1\n"
                "p51\ncclaude\nn/Users/x/.cyrus/worktrees/PLA-2\n")
        killed, issues = [], [{"identifier": k, "id": k, "description": ""} for k in ("PLA-1", "PLA-2")]
        with mock.patch.object(review, "read_cyrus_log", return_value=log), \
                mock.patch.object(review, "sh", return_value=mock.Mock(stdout=lsof)), \
                mock.patch.object(review, "stop_idle_opencode"), \
                mock.patch.object(review, "comment"), \
                mock.patch.object(review.os, "kill", side_effect=lambda pid, sig: killed.append(pid)):
            review.stop_hung({}, issues, {"PLA-1", "PLA-2"}, epoch_of("2026-12-28T07:00:00Z"))
        self.assertEqual(killed, [51])

    def test_older_duplicate_session_in_one_worktree_is_stopped(self):
        # Nov 22: PLA-526, 531, 532 and 515 each ran two Claude sessions in one worktree after a second @mention;
        # they fight over the same files. Keep the newest, which has the latest instructions.
        from review import duplicate_session_pids
        procs = [(10, 1000.0, "PLA-531"), (11, 1030.0, "PLA-531"), (12, 900.0, "PLA-515"),
                 (13, 950.0, "PLA-515"), (14, 990.0, "PLA-515"), (15, 500.0, "PLA-538")]
        self.assertEqual(sorted(duplicate_session_pids(procs)), [10, 12, 13])

    def test_older_opencode_sessions_in_one_worktree_are_duplicates_too(self):
        # PLA-1637, Dec 21: three OpenCode sessions and one Claude session worked in one folder and held all 4 slots
        # for an hour while 12 starts waited. Only Claude processes counted. The server child goes with its session.
        import review
        run = "opencode run --standalone --format json --print-logs --title Cyrus OpenCode session --model brainiac/m"
        claude = "/x/node_modules/@anthropic-ai/claude-agent-sdk-darwin-arm64/claude --output-format stream-json"
        ps = "\n".join([f"  10 Mon Dec 21 19:47:00 2026 {run}",
                        "  11 Mon Dec 21 19:47:01 2026 /u/.opencode/bin/opencode serve --stdio --port 0",
                        f"  12 Mon Dec 21 20:30:00 2026 {run}",
                        f"  13 Mon Dec 21 20:39:00 2026 {claude}",
                        "  14 Mon Dec 21 20:41:00 2026 opencode run --title my own work"])
        lsof = "".join(f"p{p}\nn/Users/u/.cyrus/worktrees/PLA-1637\n" for p in (10, 11, 12, 13, 14))
        with mock.patch.object(review, "sh", lambda *a, **k: mock.Mock(stdout=ps if a[0] == "ps" else lsof)):
            self.assertEqual(sorted(review.duplicate_session_pids(review.agent_session_procs())), [10, 12])

    def test_only_claude_sessions_count_as_hung(self):
        # PLA-537, Nov 22: an OpenCode session logs nothing to Cyrus until it ends; the hung check killed it mid-edit.
        from review import hung_kill_target
        self.assertTrue(hung_kill_target("claude"))
        for c in ("opencode", "codex", "node", "adb"):
            self.assertFalse(hung_kill_target(c), c)

    def test_stop_idle_opencode_posts_one_comment_for_two_pids(self):
        import review
        lsof = "p1\ncopencode\nn" + review.WORKTREES + "/PLA-5\np2\ncopencode\nn" + review.WORKTREES + "/PLA-5\n"
        issue = {"identifier": "PLA-5", "id": "i5", "description": "[agent=opencode] x"}
        posted, killed = [], []
        with mock.patch.object(review, "worktree_newest", lambda path: 0), \
                mock.patch.object(review.os.path, "isdir", lambda p: True), \
                mock.patch.object(review, "process_starts", lambda pids: {}), \
                mock.patch.object(review.os, "kill", lambda pid, sig: killed.append(pid)), \
                mock.patch.object(review, "comment", lambda i, b, as_owner=False: posted.append(b)):
            review.stop_idle_opencode([issue], {"PLA-5"}, 10 ** 9, lsof)
        self.assertEqual(sorted(killed), [1, 2])
        self.assertEqual(len(posted), 1)

    def test_opencode_that_waits_for_a_test_run_is_not_idle(self):
        # PLA-1637, Dec 21: stopped 3 times while its tests waited in line for the simulator lock. The clock starts
        # again after the run, so the session has time to use the result.
        import review
        with tempfile.TemporaryDirectory() as d:
            tree = os.path.join(d, ".cyrus", "worktrees", "PLA-5")
            os.makedirs(tree)
            open(os.path.join(tree, ".git"), "w").close()
            os.utime(os.path.join(tree, ".git"), (1000, 1000))
            session = f"p1\ncopencode\nn{tree}\n"
            issue = {"identifier": "PLA-5", "id": "i5", "description": "[agent=opencode] x"}
            killed, now = [], 1000 + review.OPENCODE_IDLE + 60
            with mock.patch.object(review, "WORKTREES", os.path.dirname(tree)), \
                    mock.patch.object(review, "changed_paths", lambda s: []), \
                    mock.patch.object(review, "sh", lambda *a, **k: mock.Mock(stdout="0")), \
                    mock.patch.object(review, "process_starts", lambda pids: {}), \
                    mock.patch.object(review.os, "kill", lambda pid, sig: killed.append(pid)), \
                    mock.patch.object(review, "comment"):
                review.stop_idle_opencode([issue], {"PLA-5"}, now, session + f"p2\nclockf\nn{tree}\n")
                self.assertEqual(killed, [])
                review.stop_idle_opencode([issue], {"PLA-5"}, now + 120, session)  # the run just ended
                self.assertEqual(killed, [])
                review.stop_idle_opencode([issue], {"PLA-5"}, now + review.OPENCODE_IDLE + 60, session)
                self.assertEqual(killed, [1])

    def test_idle_opencode_sessions_are_stopped_by_worktree_age(self):
        # Nov 25: two linuxbox OpenCode sessions held 2 of 3 Cyrus slots for 3 h (PLA-692 idle, 0% CPU) while 14 starts
        # queued. OpenCode logs nothing to Cyrus, so judge it by its worktree: no file change for an hour = hung.
        from review import idle_opencode, OPENCODE_IDLE
        now = 100000.0
        procs = [(1, "opencode", "PLA-692"), (2, "opencode", "PLA-693"), (3, "claude", "PLA-697"), (4, "opencode", "PLA-700")]
        newest = {"PLA-692": now - OPENCODE_IDLE - 5, "PLA-693": now - 180, "PLA-697": now - 99999}
        self.assertEqual(idle_opencode(procs, newest, now), [(1, "PLA-692")])  # no change time known: leave it

    def test_idle_opencode_leaves_another_projects_sessions_alone(self):
        # Nov 29: the Apptwo factory killed four processes of Appone's PLA-862 OpenCode session. Each factory
        # stops only sessions for its own project's issues.
        from review import idle_opencode, OPENCODE_IDLE
        now = 100000.0
        procs = [(1, "opencode", "PLA-862"), (2, "opencode", "PLA-919")]
        newest = {"PLA-862": now - OPENCODE_IDLE - 5, "PLA-919": now - OPENCODE_IDLE - 5}
        self.assertEqual(idle_opencode(procs, newest, now, keys={"PLA-919"}), [(2, "PLA-919")])

    def test_idle_opencode_spares_a_session_that_just_started(self):
        # Nov 29: PLA-932's worktree was 74 min old. Each kill woke a new OpenCode session, and the next pass killed it
        # within 3 minutes, because only the worktree age counted. A session gets OPENCODE_IDLE from its own start.
        from review import idle_opencode, OPENCODE_IDLE
        now = 100000.0
        procs = [(1, "opencode", "PLA-932"), (2, "opencode", "PLA-933")]
        newest = {"PLA-932": now - OPENCODE_IDLE - 900, "PLA-933": now - OPENCODE_IDLE - 900}
        started = {1: now - 150, 2: now - OPENCODE_IDLE - 60}
        self.assertEqual(idle_opencode(procs, newest, now, started=started), [(2, "PLA-933")])

    def test_cloud_gate_reads_the_xcode_cloud_check_run(self):
        # Owner, Nov 25: Appfive's main gate moves to Xcode Cloud, so main gates stop queueing on the Mac's
        # simulator lock. Xcode Cloud posts one GitHub check run per commit; auto-cancel cancels older ones.
        from review import cloud_verdict, cloud_gate_log, failing_tests
        name = "Appfive | Default | Test - iOS"
        def run(status, conclusion=None, n=name, text=""):
            return {"name": n, "status": status, "conclusion": conclusion, "output": {"text": text}}
        self.assertEqual(cloud_verdict([], name), "running")  # not posted yet
        self.assertEqual(cloud_verdict([run("queued")], name), "running")
        self.assertEqual(cloud_verdict([run("in_progress")], name), "running")
        self.assertEqual(cloud_verdict([run("completed", "success")], name), "green")
        self.assertEqual(cloud_verdict([run("completed", "failure")], name), "red")
        self.assertEqual(cloud_verdict([run("completed", "action_required")], name), "red")  # test failures
        self.assertEqual(cloud_verdict([run("completed", "cancelled")], name), "superseded")
        self.assertEqual(cloud_verdict([run("completed", "success", n="Other")], name), "running")
        # Nov 25: a newer push replaced 84b4627's queued run before it started, so no check run ever came.
        self.assertEqual(cloud_verdict([], name, newer=True), "superseded")
        self.assertEqual(cloud_verdict([run("in_progress")], name, newer=True), "running")  # started: let it end
        text = ('## 1 Test Failure <dd><img src="x.png">  InnerPanelUITests.testLateJob() | UITests/InnerPanelUITests.swift:29'
                '<br>XCTAssertTrue failed</dd> ## 24 Warnings <dd>Tests/A.swift:3 warning</dd>')
        log = cloud_gate_log(run("completed", "action_required", text=text))
        self.assertEqual(failing_tests(log), ["InnerPanelUITests.testLateJob"])

    def test_session_slots_follow_the_macs_load(self):
        # Owner, Nov 22: "if have resource issues need to go down a slot" / "too bad it's not dynamic".
        # macOS keeps swap used long after pressure ends (89% at load 14), so free memory is the signal, not swap.
        from review import slot_target
        self.assertEqual(slot_target(load=160, free=0.40, current=5), 4)  # overloaded: one down
        self.assertEqual(slot_target(load=10, free=0.10, current=4), 3)   # low memory: one down
        self.assertEqual(slot_target(load=60, free=0.30, current=3), 3)   # floor
        self.assertEqual(slot_target(load=14, free=0.46, current=3), 4)   # calm: one up
        self.assertEqual(slot_target(load=12, free=0.46, current=5), 5)   # ceiling
        self.assertEqual(slot_target(load=30, free=0.30, current=4), 4)  # in between: hold

    def test_only_stuck_codex_issues_move(self):
        from review import codex_reroutes
        issues = [
            {"identifier": "PLA-1", "state": {"type": "started"}, "description": "[agent=codex] x"},
            {"identifier": "PLA-2", "state": {"type": "started"}, "description": "[agent=claude] x"},
            {"identifier": "PLA-3", "state": {"type": "completed"}, "description": "[agent=codex] x"},
            {"identifier": "PLA-4", "state": {"type": "started"}, "description": "[agent=codex] x"},
        ]
        got = [i["identifier"] for i in codex_reroutes(issues, live={"PLA-4"}, codex_up=False)]
        self.assertEqual(got, ["PLA-1"])
        self.assertEqual(codex_reroutes(issues, live=set(), codex_up=True), [])


class CodexOutWithPrTests(unittest.TestCase):
    def test_codex_out_art_uses_the_router_label(self):
        """PLA-1065 (2026-12-03): router said art/medium, but the text had no art words, so Codex-out sent it to opencode, then Sonnet."""
        from review import codex_out_art
        i = {"id": "x", "title": "Turn the Crystal Caves winch, walk miners on bridges", "description": "Light flicker effect"}
        self.assertTrue(codex_out_art({"router": {"x": {"label": {"kind": "art"}}}}, i))
        self.assertFalse(codex_out_art({"router": {"x": {"label": {"kind": "code"}}}}, i))

    def test_issue_with_open_pr_keeps_its_delegate(self):
        from review import codex_out_update
        self.assertEqual(codex_out_update(art=True, has_pr=True), {"delegate": "keep"})
        self.assertEqual(codex_out_update(art=True, has_pr=False), {"delegate": "clear"})
        self.assertEqual(codex_out_update(art=False, has_pr=False), {"delegate": "keep", "wake": True})

    def test_art_moved_to_opus_queues_instead_of_waking(self):
        # 2026-11-28: Codex out + Antigravity down woke 11 art batches on Opus at once; they took every Cyrus slot
        # past the Claude cap and starved urgent work. Art going to Opus waits in Todo for dispatch and its caps.
        from review import codex_out_update
        self.assertEqual(codex_out_update(art=False, has_pr=False, to_opus=True), {"delegate": "clear", "todo": True})
        self.assertEqual(codex_out_update(art=False, has_pr=True, to_opus=True), {"delegate": "keep", "wake": True})


class NewCreatureSoundMergeTests(unittest.TestCase):
    def test_new_signature_sound_merges_but_changed_sound_waits(self):
        from review import auto_merge_ok
        new = {"path": "Appone/Audio/signature-firebrick-badger.caf", "changeType": "ADDED"}
        changed = {"path": "Appone/Audio/signature-firebrick-badger.caf", "changeType": "MODIFIED"}
        other = {"path": "Appone/Audio/bumper.caf", "changeType": "ADDED"}
        self.assertTrue(auto_merge_ok([new]))
        self.assertFalse(auto_merge_ok([changed]))
        self.assertFalse(auto_merge_ok([other]))
        call = {"path": "Appone/Audio/hit-callShell-2.caf", "changeType": "ADDED"}
        self.assertTrue(auto_merge_ok([call]))
        self.assertFalse(auto_merge_ok([dict(call, changeType="MODIFIED")]))
        script = {"path": "scripts/generate_firebrick_badger_signature.py", "changeType": "ADDED"}
        self.assertTrue(auto_merge_ok([new, script]))
        ogg_new = {"path": "assets/pack/audio/signature-clockwork-bug.ogg", "changeType": "ADDED"}
        ogg_changed = {"path": "assets/pack/audio/signature-clockwork-bug.ogg", "changeType": "MODIFIED"}
        ogg_other = {"path": "assets/pack/audio/theme.ogg", "changeType": "ADDED"}
        self.assertTrue(auto_merge_ok([ogg_new]))
        self.assertFalse(auto_merge_ok([ogg_changed]))
        self.assertFalse(auto_merge_ok([ogg_other]))


class AgyConflictTests(unittest.TestCase):
    def test_fix_rounds_go_to_the_oldest_pr_first(self):
        # gh lists the newest PR first, so #867 waited behind the later #869 for the one lane (2026-12-06)
        from review import fix_round_order
        prs = [{"number": 869}, {"number": 867}, {"number": 868}]
        self.assertEqual([p["number"] for p in fix_round_order(prs)], [867, 868, 869])

    def test_the_last_fixed_pr_waits_behind_the_others(self):
        # #956 took the one lane for round after round, so #957 waited 44 minutes with no builder (2027-01-01)
        from review import fix_round_order
        prs = [{"number": 957, "headRefName": "antigravity/pla-1847"}, {"number": 956, "headRefName": "antigravity/pla-1842"}]
        self.assertEqual([p["number"] for p in fix_round_order(prs, last="PLA-1842")], [957, 956])
        self.assertEqual([p["number"] for p in fix_round_order(prs)], [956, 957])

    def test_conflicting_antigravity_pr_gets_a_fix_round(self):
        from review import agy_round_due
        pr = {"isDraft": False, "headRefOid": "abc", "mergeable": "CONFLICTING"}
        self.assertEqual(agy_round_due(pr, "pending", "antigravity", []), "conflict")
        self.assertIsNone(agy_round_due(pr, "pending", "antigravity", ["abc:conflict"]))
        self.assertIsNone(agy_round_due(pr, "pending", "codex", []))

    def test_passed_fixed_head_that_conflicts_gets_a_conflict_round(self):
        """Demo Game PR #418, Dec 9: a fix round's head passed review, main moved, the merge failed, and the
        head sat in fx:review for hours because it was already in the fixed list."""
        from review import agy_round_due
        pr = {"isDraft": False, "headRefOid": "abc", "mergeable": "CONFLICTING"}
        self.assertEqual(agy_round_due(pr, "success", "claude", ["abc"], lane="claude"), "conflict")
        self.assertIsNone(agy_round_due(pr, "success", "claude", ["abc", "abc:conflict"], lane="claude"))

    def test_failed_draft_still_gets_a_fix_round(self):
        from review import agy_round_due
        pr = {"isDraft": True, "headRefOid": "abc", "mergeable": "MERGEABLE"}
        self.assertEqual(agy_round_due(pr, "failure", "antigravity", []), "fix")
        self.assertIsNone(agy_round_due(dict(pr, isDraft=False), "success", "antigravity", []))


class AgyLateFixTests(unittest.TestCase):
    def test_fix_round_without_open_pr_does_not_open_a_new_pr(self):
        from review import agy_finish_action
        self.assertEqual(agy_finish_action({"base": "origin/main"}, open_pr=None), "create")
        self.assertEqual(agy_finish_action({"base": "origin/main"}, open_pr={"number": 1}), "ready")
        self.assertEqual(agy_finish_action({"base": "origin/antigravity/pla-1"}, open_pr={"number": 1}), "ready")
        self.assertEqual(agy_finish_action({"base": "origin/antigravity/pla-1"}, open_pr=None), "drop")


class MissingPrMergedTests(unittest.TestCase):
    def test_branch_whose_pr_merged_gets_no_new_pr(self):
        from review import missing_prs
        issues = [{"identifier": "PLA-1", "state": {"type": "started"}}]
        b = "examplefactory/pla-1-x"
        self.assertEqual(missing_prs(issues, [], [b], set()), [("PLA-1", b)])
        self.assertEqual(missing_prs(issues, [], [b], set(), merged={b}), [])


class AgyQueueOrderTests(unittest.TestCase):
    def test_oldest_issue_starts_first(self):
        from review import agy_queue
        issues = [{"identifier": k} for k in ("PLA-380", "PLA-9", "PLA-354", "PLA-100")]
        self.assertEqual([i["identifier"] for i in agy_queue(issues)], ["PLA-9", "PLA-100", "PLA-354", "PLA-380"])


class AgyHungTests(unittest.TestCase):
    def test_job_with_quiet_log_and_tree_is_hung(self):
        from review import agy_hung
        self.assertFalse(agy_hung(last_change=1000, now=1000 + 19 * 60))
        self.assertTrue(agy_hung(last_change=1000, now=1000 + 21 * 60))

    def test_claude_session_transcript_counts_as_activity(self):
        """DR-335: a Claude fix round tried seeds in /tmp for 20 minutes (empty -p log, no worktree write) and was
        stopped as hung. Its session transcript was being written the whole time."""
        import tempfile
        from review import agy_last_change
        with tempfile.TemporaryDirectory() as home:
            tree = os.path.join(home, ".forgewright", "p", "claude-worktrees", "DR-335")
            os.makedirs(tree)
            log = tree + "-cl.log"
            open(log, "w").close()
            os.utime(log, (1000, 1000))
            os.utime(tree, (1000, 1000))
            job = {"tree": tree, "log": log}
            self.assertEqual(agy_last_change(job, home=home), 1000)
            slug = re.sub(r"[^A-Za-z0-9]", "-", tree)
            os.makedirs(os.path.join(home, ".claude", "projects", slug))
            t = os.path.join(home, ".claude", "projects", slug, "s.jsonl")
            open(t, "w").close()
            os.utime(t, (5000, 5000))
            self.assertEqual(agy_last_change(job, home=home), 5000)


class AgyNeonArtTests(unittest.TestCase):
    def test_antigravity_art_runs_on_neon(self):
        from review import agent_config
        self.assertEqual(agent_config("antigravity", "New creature: Lamplighter", "Paint the poses.", art=True)["model"], "gemini-4-neon")
        self.assertEqual(agent_config("antigravity", "Fix a test", "Change the assertion.")["model"], "gemini-helium")


class ClaudeArtBackTests(unittest.TestCase):
    def test_art_stranded_on_haiku_moves_to_opus(self):
        from review import claude_art_reroutes
        art = "[model=haiku]\n\nRepaint the down pose image."
        issues = [
            {"identifier": "PLA-1", "title": "Lantern Angler: repaint down pose", "state": {"type": "started"}, "description": art},
            {"identifier": "PLA-2", "title": "Fix a test", "state": {"type": "started"}, "description": "[model=haiku]\n\nFix it."},
            {"identifier": "PLA-3", "title": "Lantern Angler: repaint down pose", "state": {"type": "started"}, "description": art},
            {"identifier": "PLA-4", "title": "Lantern Angler: repaint down pose", "state": {"type": "started"},
             "description": "[model=opus]\n\nRepaint the down pose image."},
        ]
        got = [i["identifier"] for i in claude_art_reroutes(issues, live=set(), open_keys={"PLA-3"})]
        self.assertEqual(got, ["PLA-1"])

    def test_claude_art_never_gets_haiku(self):
        from review import agent_config
        self.assertEqual(agent_config("claude", "Fix typo in pose image", "Small fix, easy.", art=True)["model"], "opus")



class OwnerHeldNeverMovesTests(unittest.TestCase):
    def test_art_reroute_trusts_the_router_label(self):
        # 2026-11-24: heal moved Appfive PLA-622 (lid button + flip animation, labelled code) to Opus as art.
        from review import claude_art_reroutes
        i = {"id": "u622", "identifier": "PLA-622", "title": "Lid button UI + 0.35 s flip; Reduce Motion = crossfade",
             "state": {"type": "started"}, "description": "[agent=claude] [model=sonnet]\n\nAdd the flip animation."}
        st = {"router": {"u622": {"hash": "x", "label": {"kind": "code", "difficulty": "medium"}}}}
        self.assertEqual(claude_art_reroutes([i], live=set(), open_keys=set(), st=st), [])
        self.assertEqual(len(claude_art_reroutes([i], live=set(), open_keys=set(), st={})), 1)  # no label: words decide

    def test_art_reroute_skips_blocked_issues(self):
        # 2026-11-24: heal woke Appfive PLA-669 (art pass) while the owner's art-style decision still blocked it.
        from review import claude_art_reroutes
        blocked = {"identifier": "PLA-669", "title": "Art pass", "state": {"type": "backlog"},
                   "description": "[model=haiku]\n\nRepaint the device sprites.",
                   "inverseRelations": {"nodes": [{"type": "blocks", "issue": {"state": {"type": "backlog"}}}]}}
        self.assertEqual(claude_art_reroutes([blocked], live=set(), open_keys=set()), [])

    def test_reroutes_skip_owner_held_issues(self):
        from review import claude_art_reroutes, codex_reroutes
        held = {"identifier": "PLA-303", "title": "Replace build 894 with latest main (owner)", "state": {"type": "unstarted"},
                "description": "[model=haiku]\n\nRepaint the down pose image."}
        self.assertEqual(claude_art_reroutes([held], live=set(), open_keys=set()), [])
        self.assertEqual(codex_reroutes([dict(held, description="[agent=codex] x")], live=set(), codex_up=False), [])

    def test_antigravity_queue_skips_owner_held_issues(self):
        from review import agy_queue
        held = {"identifier": "PLA-303", "title": "Release (owner)"}
        free = {"identifier": "PLA-354", "title": "New creature"}
        self.assertEqual([i["identifier"] for i in agy_queue([held, free])], ["PLA-354"])


class CreatureIsArtTests(unittest.TestCase):
    def test_creature_with_poses_and_sound_is_art(self):
        from review import is_art_issue
        creature = {"title": "New creature: Cogshell Snail (Rustwood)",
                    "description": "[agent=antigravity]\n\nPaint five poses: idle, windup, strike, hurt, down. Give it its own signature sound."}
        self.assertTrue(is_art_issue(creature))

    def test_release_task_is_not_art(self):
        from review import is_art_issue
        release = {"title": "Replace v1.0 build 894 with latest stable main (owner)",
                   "description": "Build 894 is in App Review. Upload a TestFlight build. Owner plays it on the phone."}
        self.assertFalse(is_art_issue(release))


class AgyPushBehindTests(unittest.TestCase):
    """PLA-357, Nov 19: the fix round started from an old branch head, the push was rejected, and the repaint was lost."""

    def setUp(self):
        import tempfile, subprocess
        self.run = lambda *a, cwd: subprocess.run(a, cwd=cwd, capture_output=True, text=True, check=True)
        root = tempfile.mkdtemp()
        self.origin, self.a, self.b = (os.path.join(root, n) for n in ("origin.git", "a", "b"))
        self.run("git", "init", "-q", "--bare", "-b", "main", self.origin, cwd=root)
        for d in (self.a, self.b):
            self.run("git", "clone", "-q", self.origin, d, cwd=root)
            self.run("git", "config", "user.email", "t@t", cwd=d)
            self.run("git", "config", "user.name", "t", cwd=d)
        self.commit(self.a, "base.txt")
        self.run("git", "push", "-q", "origin", "HEAD:refs/heads/fix", cwd=self.a)
        self.run("git", "fetch", "-q", cwd=self.b)
        self.run("git", "checkout", "-q", "-b", "work", "origin/fix", cwd=self.b)
        import review  # local temp repos only: allow real git here
        saved = review.sh
        review.sh = lambda *a, cwd=None, timeout=60, input=None: subprocess.run(a, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        self.addCleanup(setattr, review, "sh", saved)

    def commit(self, d, name):
        open(os.path.join(d, name), "w").write(name)
        self.run("git", "add", "-A", cwd=d)
        self.run("git", "commit", "-q", "-m", name, cwd=d)

    def test_push_merges_a_newer_remote_head_first(self):
        import review
        self.commit(self.a, "merged-main.txt")  # the branch moves on after the fix round starts
        self.run("git", "push", "-q", "origin", "HEAD:refs/heads/fix", cwd=self.a)
        self.commit(self.b, "repaint.txt")
        self.assertTrue(review.push_branch(self.b, "fix"))
        files = self.run("git", "ls-tree", "--name-only", "fix", cwd=self.origin).stdout.split()
        self.assertEqual(sorted(files), ["base.txt", "merged-main.txt", "repaint.txt"])

    def test_push_reports_a_conflict(self):
        import review
        open(os.path.join(self.a, "base.txt"), "w").write("theirs")
        self.run("git", "commit", "-qam", "theirs", cwd=self.a)
        self.run("git", "push", "-q", "origin", "HEAD:refs/heads/fix", cwd=self.a)
        open(os.path.join(self.b, "base.txt"), "w").write("ours")
        self.run("git", "commit", "-qam", "ours", cwd=self.b)
        self.assertFalse(review.push_branch(self.b, "fix"))

    def test_push_when_github_is_down_is_not_a_conflict(self):
        """Dec 9: a TLS timeout made two fix rounds report a conflict and go to the owner."""
        import review
        self.commit(self.b, "repaint.txt")
        self.run("git", "remote", "set-url", "origin", "/nonexistent/origin.git", cwd=self.b)
        self.assertIsNone(review.push_branch(self.b, "fix"))

    def test_hung_push_is_retried_not_a_crash(self):
        """2026-12-23: a git push hung 30 minutes, timed out and failed the whole Linear step."""
        import review, subprocess
        hung = subprocess.TimeoutExpired(("git", "push"), 600)
        with mock.patch.object(review, "sh", side_effect=hung):
            self.assertIsNone(review.push_branch(self.b, "fix"))

    def test_new_work_replaces_a_branch_left_by_a_closed_pr(self):
        """Dec 14: a card restarted from main after its PR closed; the old branch blocked the push and it went to the owner."""
        import review
        open(os.path.join(self.a, "base.txt"), "w").write("old closed-PR work")
        self.run("git", "commit", "-qam", "old", cwd=self.a)
        self.run("git", "push", "-q", "origin", "HEAD:refs/heads/fix", cwd=self.a)
        open(os.path.join(self.b, "base.txt"), "w").write("new work")
        self.run("git", "commit", "-qam", "new", cwd=self.b)
        self.assertTrue(review.push_branch(self.b, "fix", replace=True))
        self.assertEqual(self.run("git", "show", "fix:base.txt", cwd=self.origin).stdout, "new work")

    def test_fix_round_that_rewrote_its_branch_replaces_it(self):
        """Dec 14: the arbiter told a fix round to reset its branch to main; the push could not fast-forward,
        the merge conflicted, and the finished work went to the owner. Nobody else had moved the branch."""
        import review
        open(os.path.join(self.b, "base.txt"), "w").write("stray")
        self.run("git", "commit", "-qam", "stray", cwd=self.b)
        self.run("git", "push", "-q", "origin", "HEAD:refs/heads/fix", cwd=self.b)
        start = self.run("git", "rev-parse", "HEAD", cwd=self.b).stdout.strip()  # the PR head the round starts from
        self.run("git", "reset", "-q", "--hard", "HEAD~1", cwd=self.b)
        open(os.path.join(self.b, "base.txt"), "w").write("redo")
        self.run("git", "commit", "-qam", "redo", cwd=self.b)
        self.assertTrue(review.push_branch(self.b, "fix", lease=start))
        self.assertEqual(self.run("git", "show", "fix:base.txt", cwd=self.origin).stdout, "redo")

    def test_lease_does_not_overwrite_a_branch_someone_else_moved(self):
        import review
        start = self.run("git", "rev-parse", "HEAD", cwd=self.b).stdout.strip()
        open(os.path.join(self.a, "base.txt"), "w").write("theirs")
        self.run("git", "commit", "-qam", "theirs", cwd=self.a)
        self.run("git", "push", "-q", "origin", "HEAD:refs/heads/fix", cwd=self.a)
        open(os.path.join(self.b, "base.txt"), "w").write("ours")
        self.run("git", "commit", "-qam", "ours", cwd=self.b)
        self.assertFalse(review.push_branch(self.b, "fix", lease=start))
        self.assertEqual(self.run("git", "show", "fix:base.txt", cwd=self.origin).stdout, "theirs")


class AgyJobQuotaTests(unittest.TestCase):
    """Nov 19: a job hit "Individual quota reached ... Resets in 126h58m23s"; only the 30-min probe would notice."""

    def test_job_log_quota_pauses_antigravity(self):
        import review
        st = {}
        review.note_agy_quota(st, 'AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 1h2m3s."}', now=1000)
        self.assertEqual(st["agy_down_until"], 1000 + 3723)

    def test_other_errors_do_not_pause(self):
        import review
        st = {}
        review.note_agy_quota(st, "error: model overloaded", now=1000)
        self.assertNotIn("agy_down_until", st)


class SoundScriptEditMergeTests(unittest.TestCase):
    """Nov 19: #363 and #364 only added a creature to scripts/generate_creature_signatures.py and were held for the owner."""

    def test_new_sound_with_shared_script_edit_merges(self):
        from review import auto_merge_ok
        self.assertTrue(auto_merge_ok([
            {"path": "Appone/Audio/signature-gramophone-herald.caf", "changeType": "ADDED"},
            {"path": "scripts/generate_creature_signatures.py", "changeType": "MODIFIED"}]))

    def test_changed_existing_sound_still_waits(self):
        from review import auto_merge_ok
        self.assertFalse(auto_merge_ok([
            {"path": "Appone/Audio/signature-copper-crow.caf", "changeType": "MODIFIED"},
            {"path": "scripts/generate_creature_signatures.py", "changeType": "MODIFIED"}]))


class ClaudeLimitRetryTests(unittest.TestCase):
    """Nov 19: Claude sessions stopped with "You've hit your 5-hour limit · resets 11:30am (America/Chicago)" and
    nothing restarted them: the parser knew only Codex wording, and issues with an open PR (fix rounds) were skipped."""
    CHI = zoneinfo.ZoneInfo("America/Chicago")

    def setUp(self):
        # No real CLI probe and no live sibling state files: a Linux box had no cached probe, so probe_cached ran
        # a real command and the test guard fired (2026-12-12).
        import review
        for name, fake in (("probe", lambda *a, **k: (True, "")), ("sibling_states", lambda *a, **k: [])):
            patcher = mock.patch.object(review, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def at(self, hour, minute=0):
        return datetime.datetime(2026, 11, 19, hour, minute, tzinfo=self.CHI).timestamp()

    def test_claude_limit_message_is_parsed(self):
        body = "You've hit your 5-hour limit · resets 11:30am (America/Chicago)"
        self.assertEqual(limit_reset(body, self.at(11, 20)), self.at(11, 30))

    def test_fix_round_with_open_pr_is_resumed(self):
        import review
        sent = []
        saved = review.linear, review.comment
        review.linear = lambda q, v=None, **k: {"issue": {"comments": {"nodes": [
            {"id": "c9", "createdAt": "2026-11-19T17:20:00.000Z", "body": "You've hit your 5-hour limit · resets 11:30am (America/Chicago)"}]}}}
        review.comment = lambda iid, body, **k: sent.append(body)
        self.addCleanup(lambda: (setattr(review, "linear", saved[0]), setattr(review, "comment", saved[1])))
        issue = {"identifier": "PLA-360", "id": "x", "description": "[model=opus]\n\nBuild.", "delegate": {"id": "d"},
                 "state": {"type": "started"}, "relations": {"nodes": []}, "inverseRelations": {"nodes": []}}
        pr = {"headRefName": "examplefactory/pla-360-new-creature"}
        review.retry_limited({"claude_checked": self.at(11, 40), "claude_ok": True}, [pr], [issue], now=self.at(11, 40))
        self.assertEqual(len(sent), 1)


class LimitRetryNoDelegateTests(ClaudeLimitRetryTests):
    """Fix rounds start by mention, so the issue has no delegate; an open factory PR is enough."""

    def test_fix_round_with_open_pr_is_resumed(self):
        import review
        sent = []
        saved = review.linear, review.comment
        review.linear = lambda q, v=None, **k: {"issue": {"comments": {"nodes": [
            {"id": "c9", "createdAt": "2026-11-19T17:20:00.000Z", "body": "You've hit your 5-hour limit · resets 11:30am (America/Chicago)"}]}}}
        review.comment = lambda iid, body, **k: sent.append(body)
        self.addCleanup(lambda: (setattr(review, "linear", saved[0]), setattr(review, "comment", saved[1])))
        issue = {"identifier": "PLA-360", "id": "x", "description": "[model=opus]\n\nBuild.", "delegate": None,
                 "state": {"type": "started"}, "relations": {"nodes": []}, "inverseRelations": {"nodes": []}}
        pr = {"headRefName": "examplefactory/pla-360-new-creature"}
        review.retry_limited({"claude_checked": self.at(11, 40), "claude_ok": True}, [pr], [issue], now=self.at(11, 40))
        self.assertEqual(len(sent), 1)


class ClaudeLimitNotToSpentCodexTests(ClaudeLimitRetryTests):
    """PLA-1250, 2026-12-09: the Claude probe was still cached as down after the reset, so the retry moved the fix
    round to Codex, which was out of quota until the next day. The round died in 5 s and PR #885 sat 2 hours."""

    def test_claude_retry_stays_on_claude_when_codex_is_out(self):
        import review
        sent, descs = [], []
        for name, value in {"linear": lambda q, v=None, **k: {"issue": {"comments": {"nodes": [
                                {"id": "c9", "createdAt": "2026-11-19T17:20:00.000Z",
                                 "body": "You've hit your 5-hour limit · resets 11:30am (America/Chicago)"}]}}},
                            "comment": lambda iid, body, **k: sent.append(body),
                            "set_description": lambda iid, d: descs.append(d),
                            "claude_ok": lambda st: False, "codex_ok": lambda st: False}.items():
            self.addCleanup(setattr, review, name, getattr(review, name))
            setattr(review, name, value)
        issue = {"identifier": "PLA-1250", "id": "x", "description": "[model=opus]\n\nBuild.", "delegate": None,
                 "state": {"type": "started"}, "relations": {"nodes": []}, "inverseRelations": {"nodes": []}}
        review.retry_limited({}, [{"headRefName": "examplefactory/pla-1250-x"}], [issue], now=self.at(11, 40))
        self.assertEqual(len(sent), 1)
        self.assertNotIn("moves to codex", sent[0])
        self.assertEqual(descs, [])


class OpenCodeOutTests(unittest.TestCase):
    """appthree PR #107, 2026-12-08: OpenCode Go hit its monthly limit. The owner's PR comment was relayed to the
    OpenCode builder, both sessions died in 30 s, and nothing moved the round to Claude."""
    DESC = "\\[agent=opencode\\] \\[model=opencode-go/kimi-k3.1-pro\\]\n\nBuild."
    LIMIT = "OpenCode exited with code 1: AI.Error: OpenCode Go usage limit reached (monthly, resets in 26d 8h)."

    def patch(self, **kw):
        import review
        for name, value in kw.items():
            saved = getattr(review, name)
            setattr(review, name, value)
            self.addCleanup(setattr, review, name, saved)

    def test_limited_fix_round_moves_to_claude_at_once(self):
        import review
        sent, descs = [], []
        self.patch(linear=lambda q, v=None, **k: {"issue": {"comments": {"nodes": [
                       {"id": "c9", "createdAt": "2026-12-08T12:43:41.000Z", "body": self.LIMIT}]}}},
                   comment=lambda iid, body, **k: sent.append(body), set_description=lambda iid, d: descs.append(d))
        now = review.epoch("2026-12-08T12:55:00")
        issue = {"identifier": "PLA-1254", "id": "x", "description": self.DESC, "delegate": None,
                 "state": {"type": "started"}, "relations": {"nodes": []}, "inverseRelations": {"nodes": []}}
        st = {"model_down": {"opencode-go/kimi-k3.1-pro": now + 80000}}
        review.retry_limited(st, [{"headRefName": "examplefactory/pla-1254-cd-skip"}], [issue], now=now)
        self.assertEqual(len(sent), 1)
        self.assertIn("moves to claude", sent[0])
        self.assertEqual(review.builder_for(descs[0]), "claude")
        review.retry_limited(st, [{"headRefName": "examplefactory/pla-1254-cd-skip"}], [issue], now=now + 60)
        self.assertEqual(len(sent), 1)

    def test_owner_pr_comment_goes_to_claude_when_the_opencode_model_is_down(self):
        import review, io, contextlib, time
        sent, descs = [], []
        self.patch(OWNER_LOGIN="owner-login", pr_open=lambda n: True,
                   pr_comment_rows=lambda n: [{"id": "c1", "author": "owner-login", "body": "try harder", "where": None}],
                   issue=lambda key: {"id": "iid", "description": self.DESC},
                   comment=lambda i, b, as_owner=False: sent.append(b), set_description=lambda iid, d: descs.append(d))
        st = {"pr_relay": {"seen": [], "sent": {}}, "model_down": {"opencode-go/kimi-k3.1-pro": time.time() + 80000}}
        with contextlib.redirect_stdout(io.StringIO()):
            review.relay_pr_comments([{"number": 107, "headRefName": "examplefactory/pla-1254-cd-skip"}], st)
        self.assertIn("[agent=claude]", sent[0])
        self.assertEqual(review.builder_for(descs[0]), "claude")


class ModelSplitTests(unittest.TestCase):
    """Owner 2026-11-19: the Claude 5-hour limit ran out on Opus. Sonnet builds, fixes and reviews;
    Opus plans, arbitrates and drives `paint`; Haiku takes easy work; Fable only when the owner asks."""

    def test_art_still_uses_opus(self):
        self.assertEqual(agent_config("claude", "Repaint pose", "Paint the idle pose.", art=True)["model"], "opus")

    def test_reviews_use_sonnet(self):
        import review
        seen = []
        saved = review.sh
        review.sh = lambda *a, **k: seen.append(a) or type("R", (), {"returncode": 0, "stdout": "VERDICT: PASS", "stderr": ""})()
        self.addCleanup(setattr, review, "sh", saved)
        review.run_reviewer("claude", "/tmp", "review this")
        self.assertIn("sonnet", seen[0])

    def test_no_fable_anywhere(self):
        import review
        self.assertNotIn("fable", repr(review.TIERS).lower())


class MainGateLoadTests(unittest.TestCase):
    # 2026-12-08: the gate on 98e40fa1 started at 5-minute load 166. Four timing tests read 0 (no action ran, no
    # frame drew), main went "red" and an Opus fix session started. All four passed on the same commit at load 8.
    def _start(self, load):
        import review
        st = {"main_gate": None, "main_red": None, "main_checked": "a" * 40}
        with mock.patch.object(review, "read_text", return_value=None), \
             mock.patch.object(review, "checkout_detached", return_value=True), \
             mock.patch.object(review.os.path, "isdir", return_value=True), \
             mock.patch.object(review.os, "getloadavg", return_value=(load, load, load)), \
             mock.patch.object(review.subprocess, "Popen", return_value=mock.Mock(pid=777)) as popen, \
             mock.patch.object(review, "sh", return_value=mock.Mock(stdout="b" * 40)):
            review.main_gate(st, [], now=100)
        return st, popen

    def test_gate_waits_while_the_host_is_overloaded(self):
        st, popen = self._start(166.0)
        popen.assert_not_called()
        self.assertIsNone(st["main_gate"])
        self.assertEqual(st["main_checked"], "a" * 40, "the next pass tries again")

    def test_gate_starts_on_a_calm_host(self):
        st, popen = self._start(8.0)
        popen.assert_called_once()
        self.assertEqual(st["main_checked"], "b" * 40)


class MainGatePriorityTests(unittest.TestCase):
    """Nov 19: builder gates kept the simulator lock; the main gate waited 40 min and gave up."""

    def test_main_gate_asks_for_lock_priority(self):
        from review import main_gate_command
        self.assertIn("SIM_LOCK_PRIORITY=1", main_gate_command("/w", "/log", "/done"))


class SoundGuardNegationTests(unittest.TestCase):
    """PR #390: the spec said "No sound." and the guard failed it for having no audio file."""

    def test_no_sound_spec_is_not_a_sound_ask(self):
        from review import sound_guard
        iss = {"title": "Bring the zone maps to life", "description": "Add motion to each map.\n\n* No sound."}
        self.assertEqual(sound_guard(iss, ["Appone/MapLife.swift"], {"verdict": "pass"})["verdict"], "pass")

    def test_real_sound_ask_still_fails_without_audio(self):
        from review import sound_guard
        iss = {"title": "Give the owl a new sound", "description": "Make a hoot."}
        self.assertEqual(sound_guard(iss, ["Appone/Feel.swift"], {"verdict": "pass"})["verdict"], "fail")


class ClaudeArtFableTests(unittest.TestCase):
    """PLA-441: the owner tagged model=fable; the art heal moved it to Opus."""

    def test_fable_art_issue_is_not_rerouted(self):
        from review import claude_art_reroutes
        i = {"identifier": "PLA-441", "title": "Zone board liquids", "description": "[agent=claude] [model=fable]\n\nRepaint water art.",
             "state": {"type": "started"}, "delegate": {"name": "Example Factory"}, "labels": {"nodes": []}}
        self.assertEqual(claude_art_reroutes([i], [], set()), [])


class OwnerApprovesBeforeMergeTests(unittest.TestCase):
    """PR #411: the spec said "The owner approves the look before merge." and it auto-merged."""

    def test_owner_approves_before_merge_blocks_auto_merge(self):
        from review import auto_merge_ok
        files = [{"path": "Appone/BoardArt.swift"}]
        self.assertFalse(auto_merge_ok(files, "* The owner approves the look before merge."))
        self.assertFalse(auto_merge_ok(files, "Owner approval is needed before merging."))
        self.assertTrue(auto_merge_ok(files, "Fix the board."))


class OwnerMailPromiseTests(unittest.TestCase):
    """The mail said the factory installs main on the phone; no code does that."""

    def test_owner_mail_does_not_promise_phone_install(self):
        from review import owner_mail
        pr = {"number": 1, "title": "t", "url": "u", "headRefName": "b", "body": ""}
        _, body = owner_mail([pr], "look")
        self.assertNotIn("installs main on your phone", body)


class LinearRetry5xxTests(unittest.TestCase):
    """2026-11-20 17:00: one Linear 503 crashed the whole factory pass."""

    def test_linear_retries_a_503_once(self):
        import io, urllib.error, review
        calls = []
        def fake_urlopen(req, timeout=30):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(b""))
            return io.BytesIO(b'{"data": {"ok": true}}')
        with mock.patch.object(_review.urllib.request, "urlopen", fake_urlopen), \
             mock.patch.object(review, "CONFIG", self._cfg()), mock.patch.object(review.time, "sleep", lambda s: None), \
             mock.patch.object(review, "linear", _real_linear):
            self.assertEqual(_real_linear("query{x}", {}), {"ok": True})
        self.assertEqual(len(calls), 2)

    def _cfg(self):
        import tempfile, json
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"linearWorkspaces": {"w": {"linearToken": "t"}}}, f); f.close()
        return f.name


class ToOwnerOnceTest(unittest.TestCase):
    """A PR already waiting for the owner gets no new mail or @mention on each later failed review."""
    def run_to_owner(self, labels):
        import review
        sent, mailed = [], []
        pr = {"number": 527, "headRefOid": "abc", "labels": labels}
        with mock.patch.object(review, "pr_open", lambda n: True), \
             mock.patch.object(review, "comment", lambda i, b, as_owner=False: sent.append(b)), \
             mock.patch.object(review, "ask_owner", lambda p, r: mailed.append(r)):
            review.to_owner(pr, {"id": "iss"}, "review body", 4)
        return sent, mailed

    def test_first_escalation_mails_and_mentions(self):
        sent, mailed = self.run_to_owner([])
        self.assertEqual(len(mailed), 1)
        self.assertIn("@", sent[0])

    def test_issue_moves_to_needs_owner(self):
        """DR #254 (Dec 7): the PR got needs-owner but the issue stayed fx:review, so the supervisor saw a stuck stage."""
        import review
        for labels in ([], [{"name": "needs-owner"}]):
            moved = []
            with mock.patch.object(review, "set_state", lambda i, s: moved.append((i, s))):
                self.run_to_owner(labels)
            self.assertEqual(moved, [("iss", "fx:needs-owner")])

    def test_already_waiting_pr_is_quiet(self):
        sent, mailed = self.run_to_owner([{"name": "needs-owner"}])
        self.assertEqual(mailed, [])
        self.assertNotIn(f"@{__import__('review').OWNER}", sent[0])
        self.assertIn("review body", sent[0])


class OwnerApprovalTest(unittest.TestCase):
    def test_owner_approval_merges_issue_with_no_delegate(self):
        # PLA-801/802 (2026-11-27): Opus builds outside Cyrus, so the issue has no delegate. The owner's
        # "approved" comment was skipped and the review-passed PR sat with needs-owner.
        import review
        c = {"id": "c1", "body": "approved — looks great", "createdAt": "2026-11-27T13:00:00Z",
             "user": {"id": review.OWNER_ID}}
        i = {"id": "i1", "identifier": "PLA-1", "delegate": None, "description": "",
             "comments": {"nodes": [c]}}
        st = {"done": [], "since": "2026-11-01T00:00:00Z"}
        pr = {"number": 7, "headRefOid": "abc", "headRefName": "b"}
        with mock.patch.object(review, "open_pr_for", return_value=pr), \
             mock.patch.object(review, "statuses", return_value=[{"state": "pending"}]), \
             mock.patch.object(review, "comment") as comment, \
             mock.patch.object(review, "merge") as merge:
            review.handle_owner_comments([i], st)
        self.assertEqual(st.get("approved"), ["PLA-1"])
        merge.assert_not_called()
        comment.assert_called_once()

    def approve_failed(self, labels):
        import review
        c = {"id": "c3", "body": f"{review.AT} approved", "createdAt": "2026-12-16T19:15:00Z",
             "user": {"id": review.OWNER_ID}}
        i = {"id": "i1", "identifier": "PLA-1470", "delegate": {"id": "f"}, "description": "", "comments": {"nodes": [c]}}
        st = {"done": [], "since": "2026-11-01T00:00:00Z"}
        pr = {"number": 234, "headRefOid": "abc", "headRefName": "b", "labels": [{"name": l} for l in labels]}
        with mock.patch.object(review, "open_pr_for", return_value=pr), \
             mock.patch.object(review, "statuses", return_value=[{"state": "failure"}]), \
             mock.patch.object(review, "comment"), mock.patch.object(review, "merge") as merge:
            review.handle_owner_comments([i], st)
        return merge, st

    def test_approval_merges_a_failed_review_that_waits_for_the_owner(self):
        # PR #234 (2026-12-16): the arbiter gave the PR to the owner; the owner approved, but the factory
        # waited for a review pass that never came.
        merge, st = self.approve_failed(["needs-owner"])
        merge.assert_called_once()
        self.assertIn("over the failed review", merge.call_args.args[2])

    def test_approval_on_a_failed_review_in_a_fix_round_still_waits(self):
        merge, st = self.approve_failed([])
        merge.assert_not_called()
        self.assertEqual(st.get("approved"), ["PLA-1470"])

    def test_earlier_approval_merges_once_the_pr_waits_for_the_owner(self):
        import review
        st = {"approved": ["PLA-1470"]}
        pr = {"number": 234, "headRefOid": "abc", "headRefName": "b", "labels": [{"name": "needs-owner"}]}
        with mock.patch.object(review, "open_pr_for", return_value=pr), \
             mock.patch.object(review, "statuses", return_value=[{"state": "failure"}]), \
             mock.patch.object(review, "issue", return_value={"id": "i1"}), \
             mock.patch.object(review, "merge") as merge:
            review.merge_owner_approved(st)
        merge.assert_called_once()
        self.assertEqual(st["approved"], [])

    def test_failed_pr_lookup_keeps_the_approval_for_the_next_pass(self):
        import review
        c = {"id": "c4", "body": f"{review.AT} approved", "createdAt": "2026-12-20T10:00:00Z",
             "user": {"id": review.OWNER_ID}}
        i = {"id": "i1", "identifier": "PLA-9", "delegate": {"id": "f"}, "description": "", "comments": {"nodes": [c]}}
        st = {"done": [], "since": "2026-11-01T00:00:00Z", "approved": ["PLA-8"]}
        with mock.patch.object(review, "open_pr_for", side_effect=review.PrLookupFailed("502")), \
             mock.patch.object(review, "comment") as comment, mock.patch.object(review, "merge") as merge:
            review.handle_owner_comments([i], st)
            review.merge_owner_approved(st)  # must not crash the pass
        self.assertNotIn("c4", st["done"])  # read again next pass
        self.assertEqual(st["approved"], ["PLA-8"])
        comment.assert_not_called()
        merge.assert_not_called()

    def test_failed_merge_keeps_an_earlier_approval_queued(self):
        import review
        st = {"approved": ["PLA-1470"]}
        pr = {"number": 234, "headRefOid": "abc", "headRefName": "b", "labels": []}
        with mock.patch.object(review, "open_pr_for", return_value=pr), \
             mock.patch.object(review, "statuses", return_value=[{"state": "success"}]), \
             mock.patch.object(review, "issue", return_value={"id": "i1"}), \
             mock.patch.object(review, "merge", return_value=False):
            review.merge_owner_approved(st)
        self.assertEqual(st["approved"], ["PLA-1470"])

    def test_failed_merge_of_a_new_approval_queues_it(self):
        import review
        c = {"id": "c5", "body": f"{review.AT} approved", "createdAt": "2026-12-20T10:00:00Z",
             "user": {"id": review.OWNER_ID}}
        i = {"id": "i1", "identifier": "PLA-7", "delegate": {"id": "f"}, "description": "", "comments": {"nodes": [c]}}
        st = {"done": [], "since": "2026-11-01T00:00:00Z"}
        pr = {"number": 9, "headRefOid": "abc", "headRefName": "b", "labels": []}
        with mock.patch.object(review, "open_pr_for", return_value=pr), \
             mock.patch.object(review, "statuses", return_value=[{"state": "success"}]), \
             mock.patch.object(review, "comment"), mock.patch.object(review, "merge", return_value=False):
            review.handle_owner_comments([i], st)
        self.assertEqual(st["approved"], ["PLA-7"])


class PassStateSafetyTest(unittest.TestCase):
    def test_save_state_replaces_the_file_whole(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "state.json")
        with open(path, "w") as f:
            f.write('{"old": 1}')
        with mock.patch.object(_review, "STATE", path):
            _review.save_state({"new": 2})
        self.assertEqual(json.load(open(path)), {"new": 2})
        self.assertEqual(os.listdir(d), ["state.json"])  # no temp file left

    def test_save_state_failure_keeps_the_old_file(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "state.json")
        with open(path, "w") as f:
            f.write('{"old": 1}')
        with mock.patch.object(_review, "STATE", path):
            with self.assertRaises(TypeError):
                _review.save_state({"bad": object()})
        self.assertEqual(json.load(open(path)), {"old": 1})

    def test_a_crash_in_the_pass_still_saves_state(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "state.json")
        def boom(st):
            st["marker"] = 1
            raise RuntimeError("rate limit")
        with mock.patch.object(_review, "STATE", path), mock.patch.object(_review, "LOCK", os.path.join(d, "lock")), \
             mock.patch.object(_review, "HOME", d), mock.patch.object(_review, "HOST", "linux"), \
             mock.patch.object(_review, "run_pass", boom):
            with self.assertRaises(RuntimeError):
                _review.main()
        self.assertEqual(json.load(open(path))["marker"], 1)

    def test_one_pr_error_in_the_merge_loop_does_not_stop_the_next(self):
        merged = []
        pr1 = {"number": 1, "headRefOid": "a", "headRefName": "b1", "title": "x", "isDraft": False}
        pr2 = dict(pr1, number=2, headRefOid="b", headRefName="b2")
        def pr_key(p):
            return f"K{p['number']}"
        def pr_files(*a, **k):
            raise ValueError("rate limit")
        def merge(n, *a, **k):
            merged.append(n)
        with mock.patch.object(_review, "statuses", return_value=[]), \
             mock.patch.object(_review, "pr_key", pr_key), \
             mock.patch.object(_review, "merge_due", return_value=True), \
             mock.patch.object(_review, "pr_open", side_effect=[ValueError("rate limit"), True]), \
             mock.patch.object(_review, "issue", return_value={"id": "i", "description": "", "labels": []}), \
             mock.patch.object(_review, "passed_merge_ok", return_value=True), \
             mock.patch.object(_review, "merge_paused", return_value=False), \
             mock.patch.object(_review, "merge_note", return_value="n"), \
             mock.patch.object(_review, "merge", merge):
            _review.merge_passed_prs([pr1, pr2], {}, [], set())
        self.assertEqual(merged, [2])

    def test_plain_owner_note_on_undelegated_issue_is_not_forwarded(self):
        import review
        c = {"id": "c2", "body": "maybe later", "createdAt": "2026-11-27T13:00:00Z", "user": {"id": review.OWNER_ID}}
        i = {"id": "i1", "identifier": "PLA-1", "delegate": None, "description": "", "comments": {"nodes": [c]}}
        st = {"done": [], "since": "2026-11-01T00:00:00Z"}
        with mock.patch.object(review, "comment") as comment:
            review.handle_owner_comments([i], st)
        comment.assert_not_called()


class PreCheckTests(unittest.TestCase):
    def test_lint_verdict_fails_with_blocker_per_finding(self):
        v = _review.lint_verdict(["PR body says 'TODO'.", "Scratch file in diff: run.log."])
        self.assertEqual(v["verdict"], "fail")
        self.assertEqual([f["severity"] for f in v["findings"]], ["blocker", "blocker"])
        self.assertIn("run.log", v["findings"][1]["text"])

    def test_pre_check_lints_the_pr_tree(self):
        def fake_sh(*a, **kw):
            out = {"--name-only": "run.log\n"}.get(a[2] if len(a) > 2 else "", "+x\n")
            return mock.Mock(stdout=out, returncode=0)
        with mock.patch.object(_review, "sh", side_effect=fake_sh):
            found = _review.pre_check({"headRefOid": "abc1234def", "mergeable": "MERGEABLE"}, "/nonexistent", "gate.sh at abc1234")
        self.assertTrue(any("run.log" in f for f in found))

    def test_pre_check_reads_strict_swift_gate_from_tree(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "scripts"))
            with open(os.path.join(d, "scripts", "gate.sh"), "w") as fh:
                fh.write("swift test -c release -Xswiftc -warnings-as-errors\n")
            with mock.patch.object(_review, "sh", return_value=mock.Mock(stdout="Sources/X.swift\n", returncode=0)), \
                    mock.patch.object(_review, "BACKEND", "linear"):
                found = _review.pre_check({"headRefOid": "abc1234def"}, d, "`swift test --filter X` passed at abc1234")
        self.assertTrue(any("-warnings-as-errors" in f for f in found), found)

    def test_pre_check_leaves_conflicts_to_the_rebase_handler(self):
        def fake_sh(*a, **kw):
            return mock.Mock(stdout="", returncode=0)
        with mock.patch.object(_review, "sh", side_effect=fake_sh):
            found = _review.pre_check({"headRefOid": "abc1234def", "mergeable": "CONFLICTING"}, "/nonexistent",
                                      "`scripts/gate.sh` passed at abc1234")
        self.assertFalse(any("onflict" in f for f in found), found)

    def test_review_skips_llm_when_lint_fails(self):
        pr = {"number": 7, "headRefOid": "abc1234def", "body": "TODO", "labels": [], "headRefName": "b", "mergeable": "MERGEABLE"}
        calls = []
        with mock.patch.object(_review, "pr_key", return_value="PLA-1"), \
             mock.patch.object(_review, "issue", return_value={"id": "i", "description": "d", "title": "t"}), \
             mock.patch.object(_review, "set_status"), mock.patch.object(_review, "owner_labeled", return_value=False), \
             mock.patch.object(_review, "pr_tree", side_effect=lambda *a: contextlib.nullcontext("/t")), \
             mock.patch.object(_review, "pre_check", return_value=["PR body says 'TODO'."]), \
             mock.patch.object(_review, "run_reviewer", side_effect=lambda *a: calls.append(a)), \
             mock.patch.object(_review, "pr_open", return_value=True), \
             mock.patch.object(_review, "comment"), mock.patch.object(_review, "linear"), \
             mock.patch.object(_review, "sh", side_effect=lambda *a, **k: mock.Mock(stdout="0" if "length" in " ".join(a) else "[]", returncode=0)) as shm:
            _review.review(pr)
        self.assertEqual(calls, [])
        posted = [c for c in shm.call_args_list if c.args[:3] == ("gh", "pr", "comment")]
        self.assertIn("FAIL", posted[0].args[-1])
        self.assertIn("<!-- factory -->", posted[0].args[-1])

    def test_review_lints_the_current_pr_body(self):  # appthree PR #65: builder edited the body after the PR list was read
        pr = {"number": 65, "headRefOid": "abc1234def", "body": "old body", "labels": [], "headRefName": "b", "mergeable": "MERGEABLE"}
        seen = []

        def sh(*a, **k):
            if a[:3] == ("gh", "pr", "view") and "body" in a:
                return mock.Mock(stdout="new body at abc1234", returncode=0)
            return mock.Mock(stdout="0" if "length" in " ".join(a) else "[]", returncode=0)
        with mock.patch.object(_review, "pr_key", return_value="PLA-1"), \
             mock.patch.object(_review, "issue", return_value={"id": "i", "description": "d", "title": "t"}), \
             mock.patch.object(_review, "set_status"), mock.patch.object(_review, "owner_labeled", return_value=False), \
             mock.patch.object(_review, "pr_tree", side_effect=lambda *a: contextlib.nullcontext("/t")), \
             mock.patch.object(_review, "pre_check", side_effect=lambda pr, tree, body, spec="": seen.append(body) or ["x"]), \
             mock.patch.object(_review.scanners, "scan", return_value={"block": [], "warn": []}), \
             mock.patch.object(_review, "pr_open", return_value=True), \
             mock.patch.object(_review, "comment"), mock.patch.object(_review, "linear"), \
             mock.patch.object(_review, "sh", side_effect=sh):
            _review.review(pr)
        self.assertEqual(seen, ["new body at abc1234"])

    def _review_with_scan(self, scan, pre=()):
        pr = {"number": 7, "headRefOid": "abc1234def", "body": "b", "labels": [], "headRefName": "b", "mergeable": "MERGEABLE"}
        prompts = []
        with mock.patch.object(_review, "pr_key", return_value="PLA-1"), \
             mock.patch.object(_review, "issue", return_value={"id": "i", "description": "d", "title": "t"}), \
             mock.patch.object(_review, "set_status"), mock.patch.object(_review, "owner_labeled", return_value=False), \
             mock.patch.object(_review, "pr_tree", side_effect=lambda *a: contextlib.nullcontext("/t")), \
             mock.patch.object(_review, "pre_check", return_value=list(pre)), \
             mock.patch.object(_review.scanners, "scan", return_value=scan), \
             mock.patch.object(_review, "prompt", return_value="PROMPT"), \
             mock.patch.object(_review, "make_previews", return_value=""), \
             mock.patch.object(_review, "screenshot_previews", return_value=""), \
             mock.patch.object(_review, "run_reviewer", side_effect=lambda r, t, text, *b: prompts.append(text) or "x"), \
             mock.patch.object(_review, "fallback_reviewer", return_value=None), \
             mock.patch.object(_review, "parse_verdict", return_value={"verdict": "error"}), \
             mock.patch.object(_review, "pr_open", return_value=True), \
             mock.patch.object(_review, "comment"), mock.patch.object(_review, "linear"), \
             mock.patch.object(_review, "sh", side_effect=lambda *a, **k: mock.Mock(stdout="0" if "length" in " ".join(a) else "[]", returncode=0)) as shm:
            _review.review(pr)
        posted = [c.args[-1] for c in shm.call_args_list if c.args[:3] == ("gh", "pr", "comment")]
        return prompts, posted

    def test_gitleaks_finding_fails_the_pr_before_the_llm(self):  # owner 2026-11-28: secrets block
        prompts, posted = self._review_with_scan({"block": ["k.py:1 gitleaks github-pat: a secret is in the diff."], "warn": []})
        self.assertEqual(prompts, [])
        self.assertIn("gitleaks github-pat", posted[0])

    def test_scanner_warnings_go_to_the_reviewer_prompt(self):
        prompts, _ = self._review_with_scan({"block": [], "warn": ["x.py:3 ruff F401: unused"]})
        self.assertIn("x.py:3 ruff F401: unused", prompts[0])

    # Dec 14-15: 7 of 10 first fails were pre-check paperwork; each cost a builder session.
    NO_SHA = "No head SHA in PR body. Write the test result as `x` ... at <head sha>."

    def _review_self_check(self, pre, run_code=0, cmds=("swift test --filter FooTests",), body=None):
        pr = {"number": 7, "headRefOid": "abc1234def", "body": "b", "labels": [], "headRefName": "b", "mergeable": "MERGEABLE"}
        prompts, ran, bodies = [], [], []
        calls = iter(pre)

        def sh(*a, **k):
            if a[:3] == ("gh", "pr", "edit"):
                bodies.append(k.get("input"))
            if body is not None and a[:3] == ("gh", "pr", "view") and a[-1] == ".body":
                return mock.Mock(stdout=body, returncode=0)
            return mock.Mock(stdout="0" if "length" in " ".join(a) else "[]", returncode=0)

        def runner(tree):
            return lambda c: ran.append(c) or mock.Mock(returncode=run_code, stdout="Executed 3 tests, 1 failure\nFooTests.testX failed",
                                                        stderr="")
        with mock.patch.object(_review, "pr_key", return_value="PLA-1"), \
             mock.patch.object(_review, "issue", return_value={"id": "i", "description": "d", "title": "t"}), \
             mock.patch.object(_review, "set_status"), mock.patch.object(_review, "owner_labeled", return_value=False), \
             mock.patch.object(_review, "pr_tree", side_effect=lambda *a: contextlib.nullcontext("/t")), \
             mock.patch.object(_review, "pre_check", side_effect=lambda *a: list(next(calls))), \
             mock.patch.object(_review.scanners, "scan", return_value={"block": [], "warn": []}), \
             mock.patch.object(_review, "targeted_commands", return_value=list(cmds)), \
             mock.patch.object(_review, "targeted_runner", side_effect=runner), \
             mock.patch.object(_review, "prompt", side_effect=lambda key, desc, n, body, **k: "PROMPT " + body), \
             mock.patch.object(_review, "make_previews", return_value=""), \
             mock.patch.object(_review, "screenshot_previews", return_value=""), \
             mock.patch.object(_review, "run_reviewer", side_effect=lambda r, t, text, *b: prompts.append(text) or "x"), \
             mock.patch.object(_review, "fallback_reviewer", return_value=None), \
             mock.patch.object(_review, "parse_verdict", return_value={"verdict": "error"}), \
             mock.patch.object(_review, "pr_open", return_value=True), \
             mock.patch.object(_review, "comment"), mock.patch.object(_review, "linear"), \
             mock.patch.object(_review, "sh", side_effect=sh) as shm, \
             mock.patch.multiple(_review, BACKEND="github" if body is not None else _review.BACKEND,
                                 main_fails=lambda *a, **k: set()):
            _review.review(pr)
        posted = [c.args[-1] for c in shm.call_args_list if c.args[:3] == ("gh", "pr", "comment")]
        return prompts, posted, ran, bodies

    def test_old_acceptance_fail_survives_a_passing_targeted_run(self):  # PLA-1610: self_check replaced the section
        old = "## Acceptance (run by the factory at abc1234def)\n\n**FAIL** `make lint` (exit 2)\n"
        prompts, posted, ran, bodies = self._review_self_check([[self.NO_SHA], []], body=old)
        self.assertEqual(ran, ["swift test --filter FooTests"])
        self.assertEqual(prompts, [])
        self.assertIn("Acceptance check `make lint` fails at this head", posted[0])

    def test_paperwork_only_precheck_runs_targeted_tests_and_reviews(self):
        prompts, posted, ran, bodies = self._review_self_check([[self.NO_SHA], []])
        self.assertEqual(ran, ["swift test --filter FooTests"])
        self.assertEqual(len(bodies), 1)
        self.assertIn("## Acceptance (run by the factory at abc1234def)", bodies[0])
        self.assertIn("**PASS** `swift test --filter FooTests` (exit 0)", bodies[0])
        self.assertEqual(len(prompts), 1)  # the LLM review runs, with the factory section in the body
        self.assertIn("## Acceptance (run by the factory at abc1234def)", prompts[0])

    def test_clean_precheck_still_runs_targeted_tests_before_the_llm_review(self):
        prompts, posted, ran, bodies = self._review_self_check([[], []])
        self.assertEqual(ran, ["swift test --filter FooTests"])
        self.assertEqual(len(prompts), 1)

    def test_clean_precheck_with_a_failing_test_skips_the_llm_review(self):
        prompts, posted, ran, bodies = self._review_self_check([[]], run_code=1)
        self.assertEqual(prompts, [])  # owner 2026-12-18: no code review until static checks and unit tests pass
        self.assertIn("FooTests.testX failed", posted[0])

    def test_failing_targeted_test_sends_fix_round_with_output(self):
        prompts, posted, ran, bodies = self._review_self_check([[self.NO_SHA]], run_code=1)
        self.assertEqual(prompts, [])
        self.assertIn("FAIL", posted[0])
        self.assertIn("FooTests.testX failed", posted[0])
        self.assertIn("pre-check", posted[0])

    def test_checklist_finding_still_runs_targeted_tests_and_keeps_checklist_finding(self):
        no_list = "No Acceptance checklist in PR body. Add `## Acceptance checklist` to the PR body."
        prompts, posted, ran, bodies = self._review_self_check([[self.NO_SHA, no_list], [no_list]], run_code=1)
        self.assertEqual(ran, ["swift test --filter FooTests"])
        self.assertEqual(prompts, [])
        self.assertIn("FooTests.testX failed", posted[0])
        self.assertIn("No Acceptance checklist in PR body", posted[0])

    def test_agy_pr_text_strips_attribution_lines(self):
        _, body = _review.agy_pr_text("PLA-9", "Title", ["PLA-9: fix bug"],
                                      "Done.\nCo-authored-by: Bot <b@x>\nGenerated with Foo\nKeep this.", "m")
        self.assertIn("Keep this.", body)
        self.assertNotIn("Co-authored-by", body)
        self.assertNotIn("Generated with", body)

    def test_record_review_tracks_reviewer_and_builder_verdicts(self):
        st = {"reviewer_verdicts": [[100, "codex", "claude", "fail", ["tests"]]]}
        now = 100 + _review.REVIEW_PERIOD + 10
        _review.record_review(st, "PLA-1", "fail", now, "abc1234", ["tests"], reviewer="codex", builder="antigravity")
        self.assertEqual(len(st["reviewer_verdicts"]), 1)
        self.assertEqual(st["reviewer_verdicts"][0], [int(now), "codex", "antigravity", "fail", ["tests"]])

    def test_main_gate_coalesces_early_when_newer_main_lands(self):
        self.assertTrue(_review.gate_superseded({"sha": "aaa111111", "started": 900}, "bbb222222", 1000, main_red=False))
        self.assertFalse(_review.gate_superseded({"sha": "aaa111111", "started": 500}, "bbb222222", 1000, main_red=False))
        self.assertTrue(_review.gate_superseded({"sha": "aaa111111", "started": 500}, "bbb222222", 1000, main_red=True))
        self.assertFalse(_review.gate_superseded({"sha": "aaa111111", "started": 900}, "aaa111111", 1000, main_red=False))

    def test_claim_lease_blocks_duplicate_wake_within_ttl_and_allows_after_expiry(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(_review, "LEASE_DIR", tmp):
            self.assertTrue(_review.claim_lease("PLA-99", "review", ttl=120, now=1000))
            self.assertTrue(_review.lease_active("PLA-99", now=1050))
            self.assertFalse(_review.claim_lease("PLA-99", "heal", ttl=120, now=1050))
            self.assertTrue(_review.claim_lease("PLA-99", "heal", ttl=120, now=1121))

    def test_sync_agent_tags_updates_description_when_comment_changes_agent_or_model(self):
        desc = "[agent=codex] [model=gpt-6.1-terra]\n\nFix balance."
        updated = _review.sync_agent_tags(desc, "@bot [agent=claude] [model=opus] Try again.")
        self.assertIn("[agent=claude]", updated)
        self.assertIn("[model=opus]", updated)
        self.assertNotIn("codex", updated)
        self.assertNotIn("gpt-6.1-terra", updated)
        self.assertIsNone(_review.sync_agent_tags(updated, "@bot [agent=claude] [model=opus] Same tags."))

    def test_testflight_due_checks_command_cooldown_and_app_changes(self):
        st = {"testflight_sha": "old111", "testflight_at": 1000}
        self.assertFalse(_review.testflight_due(st, "new222", ["App/Game.swift"], 20000, cmd=""))
        self.assertFalse(_review.testflight_due(st, "old111", ["App/Game.swift"], 20000, cmd="scripts/testflight.sh"))
        self.assertFalse(_review.testflight_due(st, "new222", ["docs/lessons.md"], 20000, cmd="scripts/testflight.sh"))
        self.assertFalse(_review.testflight_due(st, "new222", ["App/Game.swift"], 2000, cmd="scripts/testflight.sh"))
        self.assertTrue(_review.testflight_due(st, "new222", ["App/Game.swift"], 20000, cmd="scripts/testflight.sh"))

    def test_needs_prebuild_plan_for_underspecified_medium_hard_tickets_when_enabled(self):
        self.assertFalse(_review.needs_prebuild_plan("Fix crash", "medium", "sonnet", enabled=False))
        self.assertTrue(_review.needs_prebuild_plan("Fix crash", "medium", "sonnet", enabled=True))
        self.assertTrue(_review.needs_prebuild_plan("Fix crash", "hard", "opus", enabled=True))
        self.assertFalse(_review.needs_prebuild_plan("Fix crash", "easy", "haiku", enabled=True))
        self.assertFalse(_review.needs_prebuild_plan("Fix `App/Game.swift`\n\n## Acceptance\n- pass", "hard", "opus", enabled=True))
        self.assertFalse(_review.needs_prebuild_plan(f"Fix crash\n\n## {_review.PLAN_MARK}\n1. do it", "hard", "opus", enabled=True))

    def test_dispatch_rules_includes_builder_lessons_when_configured(self):
        with mock.patch.object(_review, "lessons_text", return_value="\n\nLessons:\n- Use targeted tests"):
            text = _review.dispatch_rules("PLA-5")
        self.assertIn(_review.DISPATCH_MARK, text)
        self.assertIn("- Use targeted tests", text)

    def test_side_pre_lint_flags_non_paperwork_blockers_and_ignores_paperwork(self):
        with mock.patch.object(_review, "pre_check", return_value=[self.NO_SHA, "Scratch file in diff: tmp/a.log"]):
            blockers = _review.side_pre_lint({"headRefOid": "abc1234"}, "/t", "body", "spec")
        self.assertEqual(blockers, ["Scratch file in diff: tmp/a.log"])

    def test_agy_concurrency_scales_to_two_under_low_load_and_one_under_high_load(self):
        self.assertEqual(_review.agy_concurrency(load=10), 2)
        self.assertEqual(_review.agy_concurrency(load=30), 1)
        self.assertFalse(_review.agy_elsewhere("123\n", own=None, limit=2))
        self.assertTrue(_review.agy_elsewhere("123\n456\n", own=None, limit=2))
        self.assertEqual(_review.agy_other("gemini-4-neon"), "gemini-helium")
        self.assertEqual(_review.agy_other("gemini-helium"), "gemini-4-neon")

    def _timed_out_check(self, out):
        def runner(tree):
            def run(c):
                raise subprocess.TimeoutExpired(c, 1860, output=out[0], stderr=out[1])
            return run
        with mock.patch.object(_review, "targeted_commands", return_value=["scripts/sim-test.sh -only-testing:T/A"]), \
             mock.patch.object(_review, "targeted_runner", side_effect=runner), mock.patch.object(_review, "doing"), \
             mock.patch.object(_review, "sh"):
            return _review.self_check({"number": 7, "headRefOid": "abc1234def"}, "/t", "b", [])

    def test_tests_that_got_no_turn_are_not_the_builders_failure(self):
        # PR #296, Dec 21: the run waited 31 min for the simulator lock; the builder got a fix round for it.
        for out in ((None, b"Waiting for the simulator test lock (/tmp/boxcart-sim-test.lock)...\n"),
                    (b"gate: waiting for simulator lock /tmp/pegforge-sim-test.lock\n", b""),
                    (b"", b"xcodebuild: waiting for the Mac Xcode lock (/tmp/mac-xcode.lock); another build or test is running...\n")):
            with self.assertRaisesRegex(RuntimeError, "waited for the test lock"):
                self._timed_out_check(out)

    def test_a_repo_scripts_own_timeout_in_line_for_the_lock_is_no_turn(self):
        # Dec 29: the repo script's `timeout 1200` ended (exit 124) while the run waited for the Xcode lock behind a
        # main gate. The builder got a fix round for it. A run whose tests began and then ran out of time still fails.
        wait = "xcodebuild: waiting for the Mac Xcode lock (/tmp/mac-xcode.lock); another build or test is running...\n"
        run = lambda out: (lambda c: subprocess.CompletedProcess(c, 124, stdout=out, stderr=wait))
        self.assertEqual(_review.run_check("scripts/sim-test.sh", run(""), "/t")[0], _review.NO_TURN)
        self.assertEqual(_review.run_check("scripts/sim-test.sh", run("Test Suite 'A' started at 1\n"), "/t")[0], 124)

    def test_targeted_limit_leaves_a_full_run_after_the_longest_lock_wait(self):
        # Raindoku PR #76, Dec 21: every finished test passed, but the wait for the lock had used most of the 1800 s.
        self.assertGreaterEqual(_review.SELF_CHECK_TIMEOUT, 2400 + 1800)  # the scripts wait `lockf -t 2400`

    def test_tests_that_started_and_hung_still_fail(self):
        findings, _ = self._timed_out_check((b"Test Suite 'A' started at 1\n", b"Waiting for the simulator test lock (x)...\n"))
        self.assertIn("no result after 1860 s", findings[0])  # the real limit, not the 600 s of an acceptance check

    def test_non_paperwork_finding_fails_as_before(self):
        prompts, posted, ran, bodies = self._review_self_check([[self.NO_SHA, "Scratch file in diff: run.log. Remove it."]])
        self.assertEqual((prompts, ran, bodies), ([], [], []))
        self.assertIn("run.log", posted[0])
        self.assertIn("No head SHA", posted[0])

    def test_no_targeted_test_fails_as_before(self):
        prompts, posted, ran, bodies = self._review_self_check([[self.NO_SHA]], cmds=())
        self.assertEqual((prompts, ran, bodies), ([], [], []))
        self.assertIn("No head SHA", posted[0])

    def test_targeted_commands_from_package_and_npm_tests(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "Tests", "CoreTests"))
            open(os.path.join(d, "Package.swift"), "w").close()
            with open(os.path.join(d, "Tests", "CoreTests", "FooTests.swift"), "w") as fh:
                fh.write("import XCTest\nfinal class FooTests: XCTestCase {\n    func testNew() {}\n}\n")
            os.makedirs(os.path.join(d, "test"))
            open(os.path.join(d, "package.json"), "w").close()
            open(os.path.join(d, "test", "a.test.ts"), "w").close()
            names = "Tests/CoreTests/FooTests.swift\ntest/a.test.ts\nsrc/a.ts\n"
            diff = "+++ b/Tests/CoreTests/FooTests.swift\n+    func testNew() {}\n"
            with mock.patch.object(_review, "sh", side_effect=lambda *a, **k: mock.Mock(stdout=names if "--name-only" in a else diff)):
                cmds = _review.targeted_commands(d)
        self.assertEqual(cmds, ["swift test --package-path . -c release -Xswiftc -enable-testing -Xswiftc -warnings-as-errors --filter FooTests",
                                "npm ci && npm test -- test/a.test.ts"])

    def test_app_test_needs_the_simulator_so_no_targeted_command(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "AppTests"))
            with open(os.path.join(d, "AppTests", "FooTests.swift"), "w") as fh:
                fh.write("final class FooTests: XCTestCase {\n    func testNew() {}\n}\n")
            names = "AppTests/FooTests.swift\n"
            diff = "+++ b/AppTests/FooTests.swift\n+    func testNew() {}\n"
            with mock.patch.object(_review, "sh", side_effect=lambda *a, **k: mock.Mock(stdout=names if "--name-only" in a else diff)):
                self.assertEqual(_review.targeted_commands(d), [])

    def _targeted(self, files, diff, sim=False):
        with tempfile.TemporaryDirectory() as d:
            for path, text in files.items():
                os.makedirs(os.path.join(d, os.path.dirname(path)), exist_ok=True)
                with open(os.path.join(d, path), "w") as fh:
                    fh.write(text)
            if sim:
                os.makedirs(os.path.join(d, "scripts"))
                open(os.path.join(d, "scripts", "sim-test.sh"), "w").close()
            names = "\n".join(files) + "\n"
            with mock.patch.object(_review, "sh", side_effect=lambda *a, **k: mock.Mock(stdout=names if "--name-only" in a else diff)):
                return _review.targeted_commands(d)

    def test_app_test_runs_on_the_simulator_when_the_repo_has_sim_test(self):
        files = {"AppTests/FooTests.swift": "final class FooTests: XCTestCase {\n    func testNew() {}\n}\n"}
        diff = "+++ b/AppTests/FooTests.swift\n+    func testNew() {}\n"
        self.assertEqual(self._targeted(files, diff, sim=True), ["scripts/sim-test.sh -only-testing:AppTests/FooTests"])

    def test_changed_test_file_without_a_new_test_still_runs_its_classes(self):
        files = {"AppTests/FooTests.swift": "final class FooTests: XCTestCase {\n    func testOld() {\n        XCTAssertTrue(true)\n    }\n}\n"}
        diff = "+++ b/AppTests/FooTests.swift\n+        XCTAssertTrue(true)\n"
        self.assertEqual(self._targeted(files, diff, sim=True), ["scripts/sim-test.sh -only-testing:AppTests/FooTests"])

    def test_app_test_target_comes_from_xcodegen_and_the_script_from_the_lane(self):
        files = {"Tests/FooTests.swift": "final class FooTests: XCTestCase {\n    func testNew() {}\n}\n",
                 "scripts/gate.sh": "", "App.xcodeproj/project.pbxproj": "",
                 "project.yml": "targets:\n  App:\n    sources:\n      - Sources\n  AppTests:\n    sources:\n      - Tests\n"}
        diff = "+++ b/Tests/FooTests.swift\n+    func testNew() {}\n"
        with mock.patch.dict(os.environ, {"FACTORY_APP_TEST_SCRIPT": "scripts/gate.sh"}):
            self.assertEqual(self._targeted(files, diff), ["scripts/gate.sh -only-testing:AppTests/FooTests"])

    def test_app_test_generates_the_missing_xcode_project_first(self):
        files = {"AppTests/FooTests.swift": "final class FooTests: XCTestCase {\n    func testNew() {}\n}\n",
                 "project.yml": "targets:\n  AppTests:\n    sources:\n      - AppTests\n"}
        diff = "+++ b/AppTests/FooTests.swift\n+    func testNew() {}\n"
        self.assertEqual(self._targeted(files, diff, sim=True),
                         ["xcodegen generate --quiet && scripts/sim-test.sh -only-testing:AppTests/FooTests"])

    def test_builders_are_told_to_write_the_acceptance_checklist(self):
        self.assertIn("## Acceptance checklist", _review.BUILDER_PR_RULE)

    def test_pre_check_gives_the_issue_spec_to_pr_lint(self):
        seen = {}
        with mock.patch.object(_review, "sh", return_value=mock.Mock(stdout="")), \
             mock.patch.object(_review.pr_lint, "lint", side_effect=lambda *a, **k: seen.update(k) or []):
            _review.pre_check({"headRefOid": "abc"}, "/t", "body", spec="## Acceptance\n* x\n")
        self.assertEqual(seen.get("spec"), "## Acceptance\n* x\n")

    def test_builders_are_told_to_run_pr_lint(self):
        self.assertIn("pr_lint.py", _review.BUILDER_PR_RULE)
        self.assertIn("pr_lint.py", _review.with_spec("@examplefactory Go.", "Do it"))
        self.assertIn("The reviewer checks", _review.BUILDER_PR_RULE)


class BlockedBuildTests(unittest.TestCase):
    # demogame retro 2026-12-08: PRs #308, #328 and #333 ended in BLOCKED: and still got 2 fix rounds each, all failed
    def test_reason_is_the_last_blocked_line(self):
        body = "Refs #288\n\n## Summary\n\nNot done: the mesh.\n\nBLOCKED: the side view disagrees after 4 seeds.\n\n## Commits\n- x"
        self.assertEqual(_review.blocked_reason(body, "github"), "the side view disagrees after 4 seeds.")
        self.assertEqual(_review.blocked_reason("> **BLOCKED:** needs a card change", "github"), "needs a card change")

    def test_no_blocked_line_or_other_backend_is_not_blocked(self):
        self.assertEqual(_review.blocked_reason("Closes #1\n\nWrite `BLOCKED: <reason>` if stuck. All done.", "github"), "")
        self.assertEqual(_review.blocked_reason("", "github"), "")
        self.assertEqual(_review.blocked_reason("BLOCKED: no simulator", "linear"), "")  # Mac/Linear default unchanged

    def test_arbiter_is_told_the_builder_stopped(self):
        p = _review.arbiter_prompt("DR-288", "spec", 308, ["review"], blocked="the side view disagrees")
        self.assertIn("BLOCKED: the side view disagrees", p)
        self.assertNotIn("BLOCKED", _review.arbiter_prompt("DR-288", "spec", 308, ["review"]))


class TasteOnlyTests(unittest.TestCase):  # owner 2026-11-27: pure taste calls go to the arbiter, not fix rounds
    def test_fail_with_only_taste_findings_is_taste_only(self):
        v = {"verdict": "fail", "findings": [
            {"severity": "major", "text": "Lightning does not read as lightning.", "taste": True},
            {"severity": "minor", "text": "Typo in comment."}]}
        self.assertTrue(_review.taste_only(v))

    def test_one_real_finding_means_fix_round(self):
        v = {"verdict": "fail", "findings": [
            {"severity": "major", "text": "Glow too faint.", "taste": True},
            {"severity": "blocker", "text": "Crash on exit.", "taste": False}]}
        self.assertFalse(_review.taste_only(v))

    def test_pass_or_no_serious_findings_is_not_taste_only(self):
        self.assertFalse(_review.taste_only({"verdict": "pass", "findings": []}))
        self.assertFalse(_review.taste_only({"verdict": "fail", "findings": [{"severity": "minor", "text": "x", "taste": True}]}))

    def test_review_prompt_says_the_factory_sends_sounds_to_the_owner(self):
        # 2026-12-21: two reviews failed a sound PR because the builder had not sent the files; no builder can.
        import review
        with mock.patch.object(review, "BACKEND", "linear"):
            text = " ".join(review.prompt("T-1", "Send the owner each sound.", 5).split())
        self.assertIn("The builder cannot send files to the owner", text)
        self.assertIn("a recording the spec asks for", text)

    def test_review_prompt_asks_for_taste_flag(self):
        self.assertIn('"taste"', _review.prompt("PLA-1", "desc", 1))


class AgyArtStartTests(unittest.TestCase):  # PLA-803 queued on Neon (label art) but started on Hydrogen
    def test_art_label_makes_start_use_art_tier(self):
        i = {"title": "Sparkwright powers: amp up Chain Lightning", "description": "Bigger board effects."}
        self.assertTrue(_review.agy_art(i, {"kind": "art", "difficulty": "medium"}))

    def test_code_label_and_no_art_words_is_not_art(self):
        i = {"title": "Fix save migration", "description": "Default the new field."}
        self.assertFalse(_review.agy_art(i, {"kind": "code", "difficulty": "medium"}))
        self.assertFalse(_review.agy_art(i, None))


def test_parked_session_pids_stops_sessions_for_parked_or_closed_issues():
    # Nov 27: Cyrus queues session starts FIFO. PLA-833 was parked to Backlog and PLA-836's PR merged, but their
    # queued sessions started hours later, held slots and ran an 11 GB paint job.
    procs = [(101, 0, "PLA-833"), (102, 0, "PLA-836"), (103, 0, "PLA-830"), (104, 0, "PLA-999"), (105, 0, "PLA-840")]
    issues = [
        {"identifier": "PLA-833", "state": {"type": "backlog"}},
        {"identifier": "PLA-836", "state": {"type": "completed"}},
        {"identifier": "PLA-830", "state": {"type": "started"}},
        {"identifier": "PLA-840", "state": {"type": "unstarted"}},
    ]
    assert _review.parked_session_pids(procs, issues) == [(101, "PLA-833"), (102, "PLA-836")]


def test_arbiter_fix_pending_holds_owner_escalation_while_the_fix_round_runs():
    # Nov 27: the arbiter sent PR #622 back with a fix plan at 22:15. Five minutes later the next heal pass saw the
    # same old failed head, found it already arbitrated and asked the owner, before the fix round could start.
    st = {}
    _review.mark_arbiter_fix(st, "abc", now=1000)
    assert _review.arbiter_fix_pending(st, "abc", now=1000 + 300)
    assert not _review.arbiter_fix_pending(st, "abc", now=1000 + 7201)
    assert not _review.arbiter_fix_pending(st, "other", now=1300)


def test_arbiter_fix_pending_waits_longer_while_the_fix_session_still_runs():
    # Dec 9, PR #885: the arbiter's fix round queued 40 min in Cyrus, then ran the Android gate on linuxbox. At two
    # hours it had seven local commits and a gate still running, but the owner was asked. A live session gets four.
    st = {}
    _review.mark_arbiter_fix(st, "abc", now=1000)
    assert _review.arbiter_fix_pending(st, "abc", now=1000 + 7201, running=True)
    assert not _review.arbiter_fix_pending(st, "abc", now=1000 + 14401, running=True)
    assert not _review.arbiter_fix_pending(st, "abc", now=1000 + 7201, running=False)


def test_queued_sessions_finds_cyrus_starts_that_wait_for_a_slot():
    # Jan 2: the arbiter's fix round for a PR waited over 2 hours in the Cyrus queue (5 running, 15 waiting).
    # Cyrus logs "Starting agent session" at once, and "[event:session_started]" only when a slot frees.
    log = "\n".join([
        "2027-01-02T07:10:06.794Z [INFO ] [EdgeWorker] {session=aaa, issue=PLA-1} Starting agent session for issue PLA-1",
        "2027-01-02T07:10:07.091Z [INFO ] [EdgeWorker] Session start queued: 5 running at the maxConcurrentSessions limit of 5, 14 waiting",
        "2027-01-02T03:04:00.503Z [INFO ] [EdgeWorker] {session=bbb, issue=PLA-2} Starting agent session for issue PLA-2",
        '2027-01-02T06:11:20.943Z [INFO ] [EdgeWorker] {session=bbb, platform=linear, issue=PLA-2} [event:session_started] {"x":1}',
    ])
    assert _review.queued_sessions(log) == {"PLA-1"}


def test_arbiter_fix_pending_holds_while_the_fix_session_waits_in_the_cyrus_queue():
    st = {}
    _review.mark_arbiter_fix(st, "abc", now=1000)
    assert _review.arbiter_fix_pending(st, "abc", now=1000 + 5 * 3600, queued=True)
    assert not _review.arbiter_fix_pending(st, "abc", now=1000 + 13 * 3600, queued=True)


def test_arbiter_fix_pending_holds_while_queued_behind_busy_github_claude_lane():
    st = {"cl": {"issue": "EX-9", "pid": 123}}
    _review.mark_arbiter_fix(st, "abc", now=1000)
    _review.queue_arbiter_fix(st, "abc", "merge main")
    with mock.patch.object(_review, "BACKEND", "github"):
        assert _review.arbiter_fix_pending(st, "abc", now=1000 + 9000, running=False)
        # Once Claude starts the fix (sha recorded in cl_fixed), normal timeout resumes
        st["cl_fixed"] = ["abc"]
        assert not _review.arbiter_fix_pending(st, "abc", now=1000 + 9000, running=False)
    # Mac/Linear default is unchanged
    st.pop("cl_fixed", None)
    with mock.patch.object(_review, "BACKEND", "linear"):
        assert not _review.arbiter_fix_pending(st, "abc", now=1000 + 9000, running=False)


def test_parked_session_pids_looks_up_closed_issues_missing_from_the_open_list():
    # Nov 27: the open-issue list leaves out Done issues, so a stale PLA-836 session (PR merged, issue Done)
    # was never stopped. Keys missing from the list are looked up; another project's open issue stays.
    procs = [(201, 0, "PLA-836"), (202, 0, "PLA-819")]
    lookup = {"PLA-836": "completed", "PLA-819": "started"}.get
    assert _review.parked_session_pids(procs, [], lookup) == [(201, "PLA-836")]


def test_hung_tests_skips_gates_waiting_in_the_lock_queue():
    # Nov 28: the Apptwo gate waits in `lockf ... sh -c '... exec xcodebuild test ...'` while a Appone gate holds
    # the shared simulator lock. Its command line holds "xcodebuild test", so the watchdog killed it after 25 min
    # in the queue, twice, before it ever ran. Only a running xcodebuild counts.
    ps = "\n".join([
        "  PID ELAPSED COMMAND",
        "65030   26:00 lockf -t 2400 /tmp/appone-sim-test.lock sh -c echo got; exec xcodebuild test -project Apptwo.xcodeproj",
        "65031   26:00 sh -c echo got; exec xcodebuild test -project Apptwo.xcodeproj",
        "65040   30:00 /Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -project Appone.xcodeproj",
        "65041   31:00 xcodebuild test -scheme Appone",
        "65042   05:00 xcodebuild test -scheme Appone",
    ])
    assert _review.hung_tests(ps) == [65040, 65041]


def test_xcode_lock_wrapping_a_simulator_script_is_a_deadlock():
    # Nov 28: PLA-847 ran `lockf /tmp/mac-xcode.lock ./scripts/gate.sh`. gate.sh waited for the simulator lock,
    # whose holder waited for mac-xcode.lock inside the xcodebuild wrapper: both gates hung.
    ps = "\n".join([
        "67303 08:46 lockf -t 2400 /tmp/mac-xcode.lock ./scripts/gate.sh",
        "67400 01:02 lockf -t 2400 /tmp/mac-xcode.lock scripts/sim-test.sh -only-testing:ApponeTests/FightStripTests",
        "69693 06:04 lockf -t 2400 /tmp/mac-xcode.lock /usr/bin/timeout -k 30 2700 /usr/bin/xcodebuild test -project R",
        "59704 13:53 lockf -t 2400 /tmp/appone-sim-test.lock sh -c exec xcodebuild test",
    ])
    assert _review.xcode_lock_deadlocks(ps) == [67303, 67400]


def test_pr_work_runs_targeted_tests_not_the_full_gate():
    # Owner 2026-11-28: full simulator gate only on main and before TestFlight or App Store; PRs test the change.
    assert "targeted" in _review.TARGETED_TESTS
    assert "gate.sh" not in _review.TARGETED_TESTS.replace("Do not run `scripts/gate.sh`", "")
    src = open(_review.__file__).read()
    assert "run scripts/gate.sh, then commit" not in src
    assert "run `scripts/gate.sh`, then mark" not in src
    assert "names the gate result" not in _review.PR_LINT_RULE


def test_builders_wait_for_a_test_lock_and_push_before_they_end():
    # Three builder sessions in one day stopped a test that waited for the shared simulator lock, then ended
    # with work uncommitted or unpushed and no PR; each needed a rescue session.
    assert "wait for it in the foreground" in _review.PR_LINT_RULE
    assert "never end with work uncommitted or unpushed" in _review.PR_LINT_RULE


class SharedProbeTests(unittest.TestCase):
    def test_a_newer_probe_from_another_factory_wins(self):
        """2026-11-28: Apptwo still thought Codex was up (probe 17 min old) after Appone saw it out of quota;
        PLA-897 sessions died at once three times."""
        from review import newest_probe
        now = 1000.0
        mine = {"codex_ok": True, "codex_checked": now - 1000}
        others = [{"codex_ok": False, "codex_checked": now - 400}, {"codex_ok": True, "codex_checked": now - 1500}]
        self.assertEqual(newest_probe("codex", mine, others), (False, now - 400))
        self.assertEqual(newest_probe("codex", {"codex_ok": False, "codex_checked": now}, others), (False, now))
        self.assertEqual(newest_probe("codex", {}, []), (True, 0))


class OwnerWaitSlotTests(unittest.TestCase):
    def test_a_pr_waiting_for_the_owner_holds_no_builder_slot(self):
        """2026-11-29: four PRs labeled needs-owner (#639 #641 #645 #646) held all Claude slots;
        no session ran for 30 min while ten Todo issues waited."""
        from review import owner_waiting_keys
        prs = [{"headRefName": "examplefactory/pla-834-zone-sounds", "labels": [{"name": "needs-owner"}]},
               {"headRefName": "examplefactory/pla-888-elites", "labels": [{"name": "needs-owner"}]},
               {"headRefName": "examplefactory/pla-900-x", "labels": []}]
        self.assertEqual(owner_waiting_keys(prs, live={"PLA-888"}), {"PLA-834"})

    def test_an_owner_waiting_pr_is_not_logged_as_no_pr(self):
        """2026-12-05: apptwo#69 (PLA-1129, needs-owner money path) was logged twice as 'ended with no PR';
        the supervisor read that as a stuck builder and woke for nothing."""
        from review import idle_note
        self.assertEqual(idle_note("PLA-1129", {"PLA-1129"}), "heal: PLA-1129 PR waits for the owner, so it holds no slot")
        self.assertEqual(idle_note("PLA-7", {"PLA-1129"}), "heal: PLA-7 ended with no PR, so it holds no slot")

    def test_a_second_no_pr_end_moves_a_non_claude_builder_to_claude(self):
        """2026-12-22: Codex ended twice with no PR (it found the cause each time, then stopped); the
        supervisor had to move the issue to Claude by hand. Same on 2026-12-13."""
        from review import no_pr_takeover
        counts = {}
        codex = "[agent=codex]\n[model=gpt-6.1-terra]\n\nFix it."
        self.assertFalse(no_pr_takeover(counts, "PLA-1", codex))
        self.assertTrue(no_pr_takeover(counts, "PLA-1", codex))
        self.assertFalse(no_pr_takeover(counts, "PLA-2", "Fix it."))  # Claude already
        self.assertFalse(no_pr_takeover(counts, "PLA-2", "Fix it."))


class ArtIssueTests(unittest.TestCase):
    def test_a_terra_code_issue_is_not_art(self):
        """2026-11-29: Terra builds all Codex work now, so the Terra tag no longer means art. PLA-893, 904 and 906
        (code) moved to 'opus (paint)' when Codex ran out, and the finished ones went back to Todo."""
        from review import is_art_issue
        code = {"title": "linuxbox sshd stopped during the first remote gate",
                "description": "\\[agent=codex\\] \\[model=gpt-6.1-terra\\]\n\nCheck journalctl and the OOM kills."}
        art = {"title": "Crystal Caves creatures 1", "description": "[agent=codex] [model=gpt-6.1-terra]\n\nPaint the idle pose, then four poses."}
        self.assertFalse(is_art_issue(code))
        self.assertTrue(is_art_issue(art))


class CreaturePoseWeightTests(unittest.TestCase):
    # Owner 2026-11-29: players see a creature's idle and its large views (Collection card, painting) up close;
    # windup, strike, hurt and down flash by on the small fight strip, so they need only loose consistency.
    def test_the_prompt_judges_idle_hard_and_strip_poses_loosely(self):
        text = _review.prompt("PLA-1", "Paint the Garnet Toad poses.", 1)
        self.assertIn("idle", text)
        self.assertIn("only on the small fight strip", text)
        self.assertIn("do not fail", text.lower())


def test_targeted_tests_project_setting_replaces_the_default():
    # PLA-930, 2026-11-29: Apptwo has no scripts/sim-test.sh; the builder stopped with "the wrapper does not exist".
    # Such a project sets targeted_tests (project file or FACTORY_TARGETED_TESTS); it replaces the default text.
    own = "Run `scripts/gate.sh -only-testing:<Target>/<Class>`."
    assert _review.targeted_tests("Apptwo", own) == own
    assert "scripts/sim-test.sh -only-testing:<Target>/<Class>" in _review.targeted_tests("Appone")


def test_opencode_pids_in_a_worktree():
    # PLA-930, Nov 29: an OpenCode run outlived its crashed Cyrus session. The issue restarted on sonnet, but the old
    # process stayed in the worktree, so the factory saw the issue as busy and never reviewed PR #41.
    lsof = ("p10\ncopencode\nfcwd\nn/Users/x/.cyrus/worktrees/PLA-930\n"
            "p11\ncopencode-pty\nfcwd\nn/Users/x/.cyrus/worktrees/PLA-930\n"
            "p12\ncclaude\nfcwd\nn/Users/x/.cyrus/worktrees/PLA-930\n"
            "p13\ncopencode\nfcwd\nn/Users/x/.cyrus/worktrees/PLA-931\n")
    assert _review.opencode_pids(lsof, "PLA-930") == [10, 11]


class GrokAgentTests(unittest.TestCase):
    """Owner 2026-11-30: Grok is its own agent with its own side slot, not a stand-in for Antigravity."""

    def test_grok_command(self):
        from review import agy_command
        self.assertEqual(agy_command("grok-4.7", "do it", effort="high", timeout="90m"),
                         ["timeout", "90m", "grok", "-m", "grok-4.7", "--reasoning-effort", "high", "--always-approve",
                          "--no-memory", "--output-format", "plain", "-p", "do it"])

    def test_config_uses_grok_model(self):
        from review import agent_config
        cfg = agent_config("grok", "Fix the menu", "[agent=grok] fix it")
        self.assertEqual((cfg["agent"], cfg["model"]), ("grok", "grok-4.7"))

    def test_fix_round_is_due_only_in_its_own_lane(self):
        from review import agy_round_due
        pr = {"isDraft": True, "headRefOid": "abc"}
        self.assertEqual(agy_round_due(pr, "failure", "grok", [], lane="grok"), "fix")
        self.assertIsNone(agy_round_due(pr, "failure", "grok", [], lane="antigravity"))
        self.assertIsNone(agy_round_due(pr, "failure", "antigravity", [], lane="grok"))

    def test_balance_uses_grok(self):
        from review import balance
        self.assertEqual(balance("codex", False, False, {}, opencode_ok=False, agy_ok=False, grok_ok=True), "grok")
        self.assertEqual(balance("codex", False, False, {}, opencode_ok=False, agy_ok=False, grok_ok=False), "claude")

    def test_lanes_keep_separate_jobs_and_folders(self):
        from review import SIDE_LANES
        self.assertEqual(SIDE_LANES["grok"]["job"], "grok")
        self.assertEqual(SIDE_LANES["antigravity"]["job"], "agy")
        self.assertNotEqual(SIDE_LANES["grok"]["dir"], SIDE_LANES["antigravity"]["dir"])

    def test_antigravity_down_does_not_hand_its_lane_to_grok(self):
        from review import agy_live_model, AGY_MODEL
        self.assertEqual(agy_live_model({"agy_down_until": 2000}, AGY_MODEL, 1000), AGY_MODEL)

    def _dispatch_grok(self, up):
        import review
        calls = []
        for name, val in (("agy_ok", lambda st: False), ("grok_ok", lambda st: up), ("codex_ok", lambda st: True),
                          ("opencode_ok", lambda st: True), ("linear", lambda q, v, **k: calls.append(v) or {}),
                          ("comment", lambda *a, **k: None)):
            self.addCleanup(setattr, review, name, getattr(review, name))
            setattr(review, name, val)
        issue = {"identifier": "PLA-3", "id": "z", "title": "add a powerup", "delegate": None,
                 "description": "[agent=grok] Make it.", "state": {"type": "unstarted"}}
        review.dispatch([issue], {})
        return calls

    def test_grok_issue_is_not_delegated_to_cyrus(self):
        self.assertFalse(any("g" in c for c in self._dispatch_grok(True)))  # the factory runs it, not Cyrus

    def test_grok_issue_goes_to_claude_while_grok_is_out(self):
        calls = self._dispatch_grok(False)
        self.assertIn("g", calls[-1])
        self.assertIn("agent=claude", calls[-1]["d"].replace("\\", ""))

    def test_grok_lane_starts_grok_work(self):
        import review
        started = []
        for name, val in (("grok_ok", lambda st: True), ("comment", lambda *a, **k: None),
                          ("start_agy", lambda *a, **k: started.append((a[0], a[2], k["lane"]))),
                          ("label_for", lambda i, st: None), ("log_label", lambda *a: None)):
            self.addCleanup(setattr, review, name, getattr(review, name))
            setattr(review, name, val)
        st = {}
        issue = {"identifier": "PLA-4", "id": "w", "title": "add a menu", "description": "[agent=grok] Make it.",
                 "delegate": None, "state": {"type": "unstarted"}, "inverseRelations": {"nodes": []}}
        with mock.patch.object(review.subprocess, "run", return_value=mock.Mock(stdout="")):
            review.run_side("grok", [issue], st, [])
        self.assertEqual(started, [("PLA-4", "grok/pla-4", "grok")])
        self.assertEqual(st["grok_done"], ["PLA-4"])


class LowDiskEvidenceTests(unittest.TestCase):
    """2026-12-20: the disk fell from 45 to 2 GB in an hour and came back, and no log said what took the space."""

    def test_names_swap_and_the_biggest_programs(self):
        from review import memory_line
        ps = "   RSS COMM\n1048576 /usr/bin/small\n4194304 /opt/bin/codex\n2097152 /opt/bin/codex\n 1024 /bin/sh\n"
        self.assertEqual(memory_line("total = 8192.00M  used = 7013.38M  free = 1178.62M  (encrypted)", ps),
                         "swap used 7013.38M; memory: codex x2 6.0 GB, small x1 1.0 GB, sh x1 0.0 GB")

    def test_says_so_when_the_values_cannot_be_read(self):
        from review import memory_line
        self.assertEqual(memory_line("", ""), "swap used unknown; memory: unknown")


class ArbiterRestartTests(unittest.TestCase):
    """Owner 2026-11-30: PR #736 (Far Reaches balance) was force-merged on the arbiter's second look and made the
    game easier. A rules or balance change restarts with a fresh builder instead of a forced merge."""

    def test_second_fix_on_rules_change_restarts(self):
        from review import final_decision
        v = {"decision": "fix", "reason": "r", "followups": [], "fix": "do x"}
        self.assertEqual(final_decision(v, fixed_before=True, rules=True)["decision"], "restart")
        self.assertEqual(final_decision(v, fixed_before=True, rules=False)["decision"], "merge")
        self.assertEqual(final_decision(v, fixed_before=False, rules=True)["decision"], "fix")

    def test_second_fix_that_breaks_main_is_not_merged(self):
        """Redgrain PR #43, 2026-12-20: the arbiter wrote "this PR cannot merge as it is" (three red tests), and the
        second look merged it anyway. Main went red."""
        from review import final_decision
        v = {"decision": "fix", "reason": "r", "followups": [], "fix": "do x", "breaks_main": True}
        self.assertEqual(final_decision(v, 1)["decision"], "fix")
        self.assertEqual(final_decision(v, 2)["decision"], "fix")
        self.assertEqual(final_decision(v, 3)["decision"], "owner")
        self.assertEqual(final_decision(v, 1, rules=True)["decision"], "restart")

    def test_a_merge_that_breaks_main_goes_to_the_owner(self):
        from review import final_decision
        v = {"decision": "merge", "reason": "r", "followups": [], "fix": "", "breaks_main": True}
        self.assertEqual(final_decision(v, 0)["decision"], "owner")

    def test_arbiter_reports_breaks_main(self):
        from review import arbiter_prompt, parse_arbiter
        self.assertIn('"breaks_main"', arbiter_prompt("PLA-1", "spec", 5, ["review"]))
        self.assertTrue(parse_arbiter('{"decision": "fix", "fix": "x", "breaks_main": true}')["breaks_main"])
        self.assertFalse(parse_arbiter('{"decision": "fix", "fix": "x", "breaks_main": false}')["breaks_main"])

    def test_rules_files(self):
        from review import touches_rules
        self.assertTrue(touches_rules([{"path": "Sources/GameCore/GameModel.swift"}]))
        self.assertTrue(touches_rules([{"path": "Sources/GameCore/Resources/acts.json"}]))
        self.assertFalse(touches_rules([{"path": "Sources/GameCore/Resources/lore.json"}]))
        self.assertFalse(touches_rules([{"path": "Appone/Assets.xcassets/x.imageset/x.heic"}]))
        self.assertFalse(touches_rules(None))

    def test_escalate_handles_null_files_from_gh(self):
        import contextlib, review
        from unittest import mock

        pr = {"number": 42, "headRefOid": "abc123", "headRefName": "claude/pla-42", "title": "PLA-42: x"}
        iss = {"id": "iss-1", "identifier": "PLA-42", "description": "spec"}
        st = {}
        arbiter_out = '{"decision": "fix", "reason": "r", "fix": "do x", "followups": [], "breaks_main": false}'

        def fake_sh(*args, **kw):
            if "files" in args:
                return mock.Mock(stdout='{"files":null}\n', returncode=0)
            if "comments" in args:
                return mock.Mock(stdout='["**Adversarial review: FAIL**"]', returncode=0)
            return mock.Mock(stdout="", returncode=0)

        @contextlib.contextmanager
        def fake_tree(key, sha):
            yield "/tmp"

        with mock.patch.object(review, "sh", side_effect=fake_sh), \
             mock.patch.object(review, "pr_tree", side_effect=fake_tree), \
             mock.patch.object(review, "run_arbiter", return_value=arbiter_out), \
             mock.patch.object(review, "comment") as m_comment, \
             mock.patch.object(review, "arbiter_fix_to_lane"):
            review.escalate(pr, iss, st, "review body", 3)
        self.assertIn(42, st.get("arbiter_fixed", []))
        self.assertTrue(m_comment.called)


class GrokQuotaTests(unittest.TestCase):
    """2026-11-30: Grok returned "402 Payment Required: Grok Build usage balance exhausted". PLA-980 was marked
    done with no PR, and the probe error would read as a broken CLI, not quota."""
    LOG = 'Error: Internal error: {"message": "API error (status 402 Payment Required): Grok Build usage balance exhausted"}'

    def test_402_is_quota(self):
        from review import parse_quota
        self.assertIsNotNone(parse_quota(self.LOG))

    def test_side_quota_requeues_issue(self):
        from review import side_quota_hit
        st = {"grok_done": ["PLA-980"], "grok_ok": True}
        self.assertTrue(side_quota_hit("grok", st, "PLA-980", self.LOG))
        self.assertNotIn("PLA-980", st["grok_done"])
        self.assertFalse(st["grok_ok"])
        self.assertFalse(side_quota_hit("grok", {"grok_done": ["PLA-1"]}, "PLA-1", "done, no change"))


class SideAuthTests(unittest.TestCase):
    """2026-12-18: an Antigravity job died at Google sign-in; the lane counted the issue done and never ran it again."""
    LOG = "Authentication required. Please visit the URL to log in:\nError: authentication timed out.\nerror: authentication failed or timed out"

    def test_sign_in_failure_requeues_issue_and_marks_lane_out(self):
        from review import side_auth_hit
        st = {"agy_done": ["PLA-1494"], "antigravity_ok": True}
        with mock.patch.object(_review, "alarm") as al:
            self.assertTrue(side_auth_hit("antigravity", st, "PLA-1494", self.LOG))
        self.assertNotIn("PLA-1494", st["agy_done"])
        self.assertFalse(st["antigravity_ok"])
        self.assertIn("sign", al.call_args.args[2].lower())

    def test_other_failures_are_not_sign_in(self):
        from review import side_auth_hit
        self.assertFalse(side_auth_hit("antigravity", {"agy_done": ["PLA-1"]}, "PLA-1", "done, no change"))


class SideLaneFixOwnerTests(unittest.TestCase):
    """2026-11-30: Grok ran out of credits and PR #740's failed review got no fix round: the review path left it
    to run_side(), which waits while the lane is out. An out lane's fix round goes to Claude."""

    def test_out_lane_goes_to_claude(self):
        import review
        with mock.patch.object(review, "lane_ok", return_value=False):
            self.assertEqual(review.fix_owner("grok", {}), "claude")
        with mock.patch.object(review, "lane_ok", return_value=True):
            self.assertIsNone(review.fix_owner("grok", {}))
        self.assertEqual(review.fix_owner("codex", {}), "codex")


class ProbeCreditsTests(unittest.TestCase):
    """2026-11-30: the grok probe's 402 "usage balance exhausted" emailed the owner "grok CLI is broken"."""

    def test_402_is_not_a_problem(self):
        from review import probe_result
        r = subprocess.CompletedProcess([], 1, "", 'Error: {"message": "API error (status 402 Payment Required): '
                                                   'Grok Build usage balance exhausted"}')
        self.assertEqual(probe_result(r), (False, None))


class RescueAgentTests(unittest.TestCase):
    """2026-11-30: PLA-983's opencode fix round crashed (error_during_execution); the rescue sent it back to
    opencode, which crashed again within a minute. A crashed opencode issue is rescued by Claude."""

    def test_crashed_opencode_goes_to_claude(self):
        from review import rescue_agent
        d = "[agent=opencode] [model=opencode-go/kimi-k3.1-pro]"
        self.assertEqual(rescue_agent(d, crashed=True), "claude")
        self.assertEqual(rescue_agent(d, crashed=False), "opencode")
        self.assertEqual(rescue_agent("[agent=codex]", crashed=True), "codex")

    def test_second_rescue_goes_to_claude(self):
        """2026-12-13: a Codex session left unsaved work twice and ended with no PR each time; the second
        rescue went back to Codex, which stopped again. A second rescue goes to Claude."""
        from review import rescue_agent
        self.assertEqual(rescue_agent("[agent=codex]", crashed=False, rescued_before=False), "codex")
        self.assertEqual(rescue_agent("[agent=codex]", crashed=False, rescued_before=True), "claude")
        self.assertEqual(rescue_agent("[agent=opencode]", crashed=False, rescued_before=True), "claude")

    def test_rescue_to_claude_rewrites_the_description(self):
        """2026-12-22: the second rescue's comment said [agent=claude], but the issue description kept
        [agent=codex], so Cyrus ran Codex again and it stopped with no PR. The description must move too."""
        from review import rescue_desc
        d = "[agent=codex] [model=gpt-x]\n\nBuild it."
        new = rescue_desc(d, "claude")
        self.assertIsNotNone(new)
        self.assertNotIn("agent=codex", new)
        self.assertIn("Build it.", new)
        self.assertIsNone(rescue_desc(d, "codex"))
        self.assertIsNone(rescue_desc("Build it.", "claude"))  # already Claude's


class ClaudeLimitProbeTests(unittest.TestCase):
    """2026-11-30: "You've hit your 5-hour limit · resets 1:20am" emailed the owner "claude CLI is broken"."""

    def test_five_hour_limit_is_quota(self):
        from review import probe_result, parse_quota
        text = "You've hit your 5-hour limit · resets 1:20am (America/Chicago)"
        self.assertIsNotNone(parse_quota(text))
        self.assertEqual(probe_result(subprocess.CompletedProcess([], 1, text, "")), (False, None))


class ProbeNetworkTests(unittest.TestCase):
    """2026-12-01 02:59: a DNS outage made codex print "Reconnecting... 5/5" and the owner got "codex CLI is broken"."""

    def test_network_outage_is_not_a_problem(self):
        from review import probe_result
        text = "ERROR: Reconnecting... 5/5\nERROR: workspace routing discovery failed"
        self.assertEqual(probe_result(subprocess.CompletedProcess([], 1, "", text)), (False, None))

    def test_dns_failure_is_not_a_problem(self):
        from review import probe_result
        text = "<urlopen error [Errno 8] nodename nor servname provided, or not known>"
        self.assertEqual(probe_result(subprocess.CompletedProcess([], 1, "", text)), (False, None))

    def test_other_failure_is_still_a_problem(self):
        from review import probe_result
        ok, problem = probe_result(subprocess.CompletedProcess([], 1, "", "unknown flag --sandbox"))
        self.assertIsNotNone(problem)

    def test_timeout_is_not_a_problem(self):
        """2026-12-26: a 180s codex probe timeout emailed "codex CLI is broken" even though codex worked fine."""
        import review
        err = subprocess.TimeoutExpired(("codex", "exec"), 180)
        with mock.patch.object(review, "sh", side_effect=err):
            self.assertEqual(review.probe(["codex", "exec"], cwd="."), (False, None))

    def test_oserror_is_still_a_problem(self):
        import review
        with mock.patch.object(review, "sh", side_effect=FileNotFoundError("no codex")):
            ok, problem = review.probe(["codex", "exec"], cwd=".")
            self.assertFalse(ok)
            self.assertIsNotNone(problem)


class GrokRetiredTests(unittest.TestCase):
    """Owner 2026-12-01: cancelled the Grok plan and removed Grok from the factory."""

    def test_grok_is_never_ok_and_never_probed(self):
        import review
        with mock.patch.object(review, "probe_cached", side_effect=AssertionError("probed")):
            self.assertFalse(review.grok_ok({"grok_ok": True}))


class NoDoneMailTests(unittest.TestCase):
    def test_a_green_main_with_no_open_work_sends_no_mail(self):
        """Owner 2026-12-19: too many mails. The supervisor uploads TestFlight builds, so no "all done" mail."""
        import review
        self.assertFalse(hasattr(review, "done_mail"))


class MailSubjectProjectTests(unittest.TestCase):
    def test_owner_mail_subject_names_the_project(self):
        import review
        from unittest import mock
        with mock.patch.object(review, "BRAND", "Appfour"):
            subject, _ = review.owner_mail([{"number": 1, "title": "Skeleton", "headRefName": "examplefactory/pla-1079-x"}], "r")
            self.assertTrue(subject.startswith("Appfour: PR #1"), subject)
            subject, _ = review.owner_mail([{"number": 1, "headRefName": "a"}, {"number": 2, "headRefName": "b"}], "r")
            self.assertTrue(subject.startswith("Appfour: 2 PRs"), subject)


class FixBranchTest(unittest.TestCase):
    # 2026-12-04: appthree PR #12 (antigravity/pla-1085): a Claude takeover told to fix "on the same branch"
    # pushed to its Cyrus worktree branch examplefactory/pla-1085-..., so the PR head never changed.
    def test_fix_prompt_names_the_pr_branch(self):
        text = _review.on_branch("antigravity/pla-1085")
        self.assertIn("antigravity/pla-1085", text)
        self.assertIn("git push origin HEAD:antigravity/pla-1085", text)


class AlreadyFixedTest(unittest.TestCase):
    """PLA-1098: the builder found the bug already fixed, made no diff and opened no PR. The issue stayed
    In Progress, the factory woke it again, and the supervisor alarm said "builder is stuck"."""

    def issue(self, body, state="started", user=None):
        return {"identifier": "PLA-1098", "state": {"type": state}, "delegate": {"id": "f"},
                "comments": {"nodes": [
                    {"body": "This thread is for an agent session.", "createdAt": "2026-12-04T19:03:00.000Z", "user": None},
                    {"body": body, "createdAt": "2026-12-04T19:06:00.000Z", "user": user}]}}

    REPORT = "**PLA-1098: already fixed. No code changed, no PR opened.** Owner can close the issue."

    def test_builder_report_of_already_fixed_closes_the_issue(self):
        from review import already_fixed
        self.assertEqual(already_fixed([self.issue(self.REPORT)], live=set(), with_pr=set()), ["PLA-1098"])

    def test_report_only_and_pr_body_tasks_close_the_issue(self):
        """PLA-1123 (run the full gate and report) and PLA-1127 (fix a merged PR's body) ended twice
        with no PR: their work needs no diff, so the closer must read these reports too."""
        from review import already_fixed
        for body in ("Both requested runs passed on main commit `3c571f3`. ... **0 failures**. No source files changed.",
                     "PR #827 already has the corrected opening. The PR is merged. No further changes were needed."):
            self.assertEqual(already_fixed([self.issue(body)], live=set(), with_pr=set()), ["PLA-1098"], body)
    def test_evidence_only_tasks_close_the_issue(self):
        """PLA-1135 (attach a Home screenshot to merged PR #831) ended twice with no PR: the builder said
        "already contains" and "No files changed", which the closer did not read."""
        from review import already_fixed
        for body in ("[PR #831](https://x) already contains the requested iPhone 17 Pro screenshot. "
                     "No files changed, and no tests were run for this evidence-only check.",
                     "Added the iPhone 17 Pro Home screenshot to [PR #831](https://x). "
                     "The build succeeded. No repository files changed, and no tests were run for this evidence-only task."):
            self.assertEqual(already_fixed([self.issue(body)], live=set(), with_pr=set()), ["PLA-1098"], body)

    def test_verification_report_with_clean_worktree_closes_the_issue(self):
        """PLA-1157 (run MapFlowTests and the gate after a merge, report totals) ended twice with no PR:
        the builder said "0 failed" and "Worktree clean", which the closer did not read."""
        from review import already_fixed
        body = ("Verified PR #40 merge commit `e098816`.\n- `scripts/sim-test.sh -only-testing:X/MapFlowTests`: "
                "**14 passed, 0 failed**.\n- `scripts/gate.sh`: **160 tests, 1 intentional skip, 0 failed**.\n"
                "PR #40 validation updated; `pr_lint.py` passes. Worktree clean.")
        self.assertEqual(already_fixed([self.issue(body)], live=set(), with_pr=set()), ["PLA-1098"])

    def test_unsaved_work_in_the_worktree_keeps_the_issue_open(self):
        """PLA-1604: "26 passed, 0 failed ... No PR exists" in an incomplete report closed the issue, and the close
        deleted the worktree with the unsaved sprites."""
        body = ("Work remains incomplete. Saved changes remain in worktree; no commit, push, or PR update. "
                "ArtLibraryTests: 26 passed, 0 failed. No PR exists for this branch.")
        with (tempfile.TemporaryDirectory() as root, mock.patch.object(_review, "WORKTREES", root),
              mock.patch.object(_review, "sh", _real_sh)):  # git runs in the temporary folder only
            tree = os.path.join(root, "PLA-1098")
            subprocess.run(["git", "init", "-q", tree], check=True)
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"],
                           cwd=tree, check=True)  # a real worktree always has a HEAD
            subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=tree, check=True)
            self.assertEqual(_review.already_fixed([self.issue(body)], live=set(), with_pr=set()), ["PLA-1098"])
            with open(os.path.join(tree, "unit.svg"), "w") as f:
                f.write("<svg/>")
            self.assertEqual(_review.already_fixed([self.issue(body)], live=set(), with_pr=set()), [])

    def test_failed_report_without_change_stays_open(self):
        from review import already_fixed
        self.assertEqual(already_fixed([self.issue("The gate failed one UI test. No source files changed.")],
                                       live=set(), with_pr=set()), [])

    def test_not_closed_while_running_with_a_pr_or_by_owner_text(self):
        from review import already_fixed, OWNER_ID
        self.assertEqual(already_fixed([self.issue(self.REPORT)], live={"PLA-1098"}, with_pr=set()), [])
        self.assertEqual(already_fixed([self.issue(self.REPORT)], live=set(), with_pr={"PLA-1098"}), [])
        self.assertEqual(already_fixed([self.issue(self.REPORT, user={"id": OWNER_ID})], live=set(), with_pr=set()), [])
        self.assertEqual(already_fixed([self.issue("Fixed the label. PR #14 is open.")], live=set(), with_pr=set()), [])
        self.assertEqual(already_fixed([self.issue(self.REPORT, state="completed")], live=set(), with_pr=set()), [])


def test_arbiter_fix_on_github_goes_to_the_claude_lane():
    # Demo Game PR #252 (2026-12-07): the arbiter posted its fix plan as an @examplefactory comment. A GitHub
    # project has no Cyrus to read it, the issue stayed with Antigravity past MAX_ROUNDS, and no lane ran the fix.
    st = {}
    _review.queue_arbiter_fix(st, "abc", "Do exactly this.")
    assert _review.arbiter_fix_text(st, "abc") == "Do exactly this."
    assert _review.arbiter_fix_text(st, "other") == ""
    pr = {"isDraft": True, "headRefOid": "abc", "mergeable": "MERGEABLE"}
    assert _review.agy_round_due(pr, "failure", "claude", [], fails=3, lane="claude") is None  # past MAX_ROUNDS
    assert _review.agy_round_due(pr, "failure", "claude", [], fails=3, lane="claude", arbiter=True) == "fix"
    assert _review.agy_round_due(pr, "failure", "claude", ["abc"], fails=3, lane="claude", arbiter=True) is None
    assert _review.agy_round_due(pr, "failure", "antigravity", [], fails=3, lane="claude", arbiter=True) is None
    assert _review.agy_round_due(dict(pr, isDraft=False), "failure", "claude", [], fails=3, lane="claude", arbiter=True) is None


def test_arbiter_fix_moves_a_github_issue_to_claude():
    calls = []
    old = (_review.BACKEND, _review.set_description, _review.swap_owner)
    _review.BACKEND = "github"
    _review.set_description = lambda iid, desc, **k: calls.append(("desc", iid, desc))
    _review.swap_owner = lambda iid, a, b: calls.append(("swap", a, b))
    try:
        st = {}
        _review.arbiter_fix_to_lane(st, {"headRefOid": "abc"}, {"id": "7", "description": "[agent=antigravity]\n\nBody"}, "Fix X.")
    finally:
        _review.BACKEND, _review.set_description, _review.swap_owner = old
    assert _review.arbiter_fix_text(st, "abc") == "Fix X."
    desc = next(c[2] for c in calls if c[0] == "desc")
    assert _review.builder_for(desc) == "claude" and "Body" in desc
    assert ("swap", "owner:agy", "owner:claude") in calls and ("swap", "owner:local", "owner:claude") in calls


class GoQuotaTests(unittest.TestCase):
    def test_opencode_runs_two_jobs_so_kimi_is_not_stuck_behind_linuxbox(self):
        # Owner 2026-12-07: "I want to use my Go quota, don't want to waste it."
        from review import VENDOR_CAPS
        self.assertEqual(VENDOR_CAPS["opencode"], 2)


class ForeignWorktreeTests(unittest.TestCase):
    """PLA-1268 (2026-12-08): the owner moved an issue from Appone to Appfour. Cyrus reused the old
    Appone worktree, so the builder ended twice with no PR."""

    def test_worktree_of_another_clone_is_foreign(self):
        from review import foreign_worktree
        self.assertTrue(foreign_worktree("/Users/x/.cyrus/repos/appone/.git\n", "/Users/x/.cyrus/repos/appthree"))

    def test_worktree_of_this_clone_is_not_foreign(self):
        from review import foreign_worktree
        self.assertFalse(foreign_worktree("/Users/x/.cyrus/repos/appthree/.git\n", "/Users/x/.cyrus/repos/appthree/"))

    def test_unreadable_worktree_is_left_alone(self):
        from review import foreign_worktree
        self.assertFalse(foreign_worktree("", "/Users/x/.cyrus/repos/appthree"))

    def test_drop_removes_a_clean_foreign_worktree_and_wakes_the_issue(self):
        calls, said = [], []
        def fake_sh(*a, cwd=None, **k):
            calls.append((a, cwd))
            out = {"rev-parse": "/r/appone/.git\n", "status": "", "rev-list": "0\n", "branch": "factory/pla-9\n"}
            return mock.Mock(returncode=0, stdout=out.get(a[1], ""))
        issues = [{"identifier": "PLA-9", "id": "i9", "description": "d", "state": {"type": "started"}, "delegate": {"id": "f"}}]
        with mock.patch.object(_review, "sh", fake_sh), mock.patch.object(_review, "SOURCE", "/r/appthree"), \
                mock.patch.object(_review.os.path, "isdir", lambda p: True), \
                mock.patch.object(_review, "comment", lambda i, body, as_owner=False: said.append((i, body))), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            _review.drop_foreign_worktrees(issues, set())
        self.assertIn((("git", "worktree", "remove", "--force", _review.os.path.join(_review.WORKTREES, "PLA-9")), "/r/appone"), calls)
        self.assertEqual(said[0][0], "i9")
        self.assertIn("heal: PLA-9 worktree was from another repo", out.getvalue())

    def test_drop_keeps_a_foreign_worktree_with_unsaved_work(self):
        calls = []
        def fake_sh(*a, cwd=None, **k):
            calls.append(a)
            out = {"rev-parse": "/r/appone/.git\n", "status": " M A.swift\n", "rev-list": "0\n"}
            return mock.Mock(returncode=0, stdout=out.get(a[1], ""))
        issues = [{"identifier": "PLA-9", "id": "i9", "description": "d", "state": {"type": "started"}, "delegate": {"id": "f"}}]
        with mock.patch.object(_review, "sh", fake_sh), mock.patch.object(_review, "SOURCE", "/r/appthree"), \
                mock.patch.object(_review.os.path, "isdir", lambda p: True), \
                mock.patch.object(_review, "comment", _no_side_effects):
            _review.drop_foreign_worktrees(issues, set())
        self.assertFalse([c for c in calls if c[1] == "worktree"])


class OpenQuestionWakeTests(unittest.TestCase):
    """2026-12-13: a builder asked the owner which rule to relax, and the rescue and idle wakes sent it back
    to work twice with no answer; each session asked again and ended with no PR."""
    def run_rescue(self, newest):
        import review, tempfile
        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "PLA-9"))
        open(os.path.join(tmp, "PLA-9", "a.json"), "w").close()
        out = {"status": " M a.json\n", "rev-list": "0\n", "rev-parse": "abc\n"}
        saved = review.WORKTREES, review.sh, review.comment, review.issue_comments
        calls = []
        review.WORKTREES = tmp
        review.sh = lambda *a, **k: type("R", (), {"stdout": next((v for k2, v in out.items() if k2 in a), ""), "returncode": 0})()
        review.comment = lambda *a, **k: calls.append(a)
        review.issue_comments = lambda i, with_user=False: [newest]
        try:
            i = {"identifier": "PLA-9", "id": "x", "priority": 2, "delegate": {"name": "bot"},
                 "state": {"type": "started"}, "description": ""}
            review.rescue_stuck({}, [i], set(), 10**10)
        finally:
            review.WORKTREES, review.sh, review.comment, review.issue_comments = saved
        return calls

    def test_rescue_waits_while_the_builder_question_is_open(self):
        import review
        q = {"id": "c", "createdAt": "2026-12-13T10:00:00Z", "body": "Which rule should change?",
             "user": {"name": review.FACTORY_USER}}
        self.assertEqual(self.run_rescue(q), [])

    def test_rescue_runs_after_the_owner_answers(self):
        a = {"id": "c", "createdAt": "2026-12-13T10:00:00Z", "body": "Use 2.5% gaps.", "user": {"name": "Owner"}}
        self.assertEqual(len(self.run_rescue(a)), 1)

    def test_open_question(self):
        import review
        me = {"name": review.FACTORY_USER}
        self.assertTrue(review.open_question([{"createdAt": "1", "body": "x"}, {"createdAt": "2", "body": "Which one?\n", "user": me}]))
        self.assertFalse(review.open_question([{"createdAt": "2", "body": "Which one?", "user": me},
                                               {"createdAt": "3", "body": "Use A.", "user": {"name": "Owner"}}]))
        self.assertFalse(review.open_question([]))


class LinuxMailTests(unittest.TestCase):
    """Linux mail is optional. Without setup the factory queued every owner mail for weeks with a
    misleading Mac-path error, and all of them would go out at once after setup."""

    def run_mail(self, ready):
        import review
        delivered, notified = [], []
        saved = review.HOST, review.mail_ready, review.deliver, review.desktop_notify
        review.HOST, review.mail_ready = "linux", lambda: ready
        review.deliver = lambda s, b: delivered.append(s)
        review.desktop_notify = lambda s, b: notified.append(s)
        try:
            _real_mail("PR #7 waits for you", "body")
        finally:
            review.HOST, review.mail_ready, review.deliver, review.desktop_notify = saved
        return delivered, notified

    def test_mail_not_set_up_is_not_queued_but_still_notifies(self):
        self.assertEqual(self.run_mail(False), ([], ["PR #7 waits for you"]))

    def test_mail_set_up_is_delivered(self):
        self.assertEqual(self.run_mail(True), (["PR #7 waits for you"], ["PR #7 waits for you"]))


class FastTrackTests(unittest.TestCase):
    """Owner-approved: small red-main fixes and `fast-track` issues get one quick review and merge on a pass."""

    def f(self, path, n=12):
        return {"path": path, "additions": n, "deletions": 0}

    def red_st(self):
        return {"main_red": {"issue": "PLA-9", "sha": "abc"}}

    def test_twelve_line_red_main_fix_is_small(self):
        self.assertTrue(_review.fast_track_issue({"labels": []}, "PLA-9", self.red_st()))
        self.assertTrue(_review.small_pr([self.f("Sources/Board.swift")], "+let x = 1\n"))

    def test_fast_track_label_counts_and_other_issues_do_not(self):
        self.assertTrue(_review.fast_track_issue({"labels": ["fast-track"]}, "PLA-3", {}))
        self.assertTrue(_review.fast_track_issue({"labels": {"nodes": [{"name": "fast-track"}]}}, "PLA-3", None))
        self.assertFalse(_review.fast_track_issue({"labels": []}, "PLA-3", self.red_st()))

    def test_twelve_line_pr_with_a_png_is_not_small(self):
        self.assertFalse(_review.small_pr([self.f("Sources/Board.swift", 11), self.f("Art/icon.png", 1)]))

    def test_risky_files_and_storekit_content_are_not_small(self):
        for path in ["Store/Shop.storekit", "App/PurchaseView.swift", "AGENTS.md", "docs/CLAUDE.md",
                     ".github/workflows/ci.yml", "a.svg", "b.webp", "c.heic"]:
            self.assertFalse(_review.small_pr([self.f(path, 1)]), path)
        self.assertFalse(_review.small_pr([self.f("App/Shop.swift")], "+import StoreKit\n"))

    def test_line_count_skips_generated_and_lock_files(self):
        self.assertFalse(_review.small_pr([self.f("Sources/Board.swift", 41)]))
        big = [self.f(p, 500) for p in ["App.xcodeproj/project.pbxproj", "package-lock.json", "Cargo.lock",
                                         "Package.resolved", "src/generated/api.ts"]]
        self.assertTrue(_review.small_pr(big + [self.f("Sources/Board.swift", 40)]))

    def test_owner_supplied_song_merges_after_a_pass(self):
        files = [self.f("App/Audio/theme.m4a", 0)]
        for desc in ["Use the owner's own song for the title.", "The owner sent this sound.", "Owner-supplied music.",
                     "The owner already approved the song. No recording is needed."]:
            self.assertTrue(_review.auto_merge_ok(files, desc), desc)

    def test_factory_made_sound_still_waits_for_the_owner(self):
        self.assertFalse(_review.auto_merge_ok([self.f("App/Audio/theme.m4a", 0)], "Make a new title sound."))

    def _review(self, iss, st, files, diff="+x\n", builder="codex"):
        pr = {"number": 7, "headRefOid": "abc1234def", "body": "b", "labels": [], "headRefName": "examplefactory/pla-9-x",
              "mergeable": "MERGEABLE"}
        reviewers, merged, asked = [], [], []

        def sh(*a, **k):
            if a[:3] == ("gh", "pr", "view") and "files" in a:
                return mock.Mock(stdout=json.dumps({"files": files}), returncode=0)
            if a[:3] == ("gh", "pr", "diff"):
                return mock.Mock(stdout=diff, returncode=0)
            return mock.Mock(stdout="0" if "length" in " ".join(a) else "", returncode=0)
        iss = dict({"id": "i", "description": f"[agent={builder}] d", "title": "t"}, **iss)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(_review, "pr_key", return_value="PLA-9"))
            stack.enter_context(mock.patch.object(_review, "issue", return_value=iss))
            self.statuses = stack.enter_context(mock.patch.object(_review, "set_status"))
            stack.enter_context(mock.patch.object(_review, "owner_labeled", return_value=False))
            stack.enter_context(mock.patch.object(_review, "pr_tree", side_effect=lambda *a: contextlib.nullcontext("/t")))
            stack.enter_context(mock.patch.object(_review, "pre_check", return_value=[]))
            stack.enter_context(mock.patch.object(_review.scanners, "scan", return_value={"block": [], "warn": []}))
            stack.enter_context(mock.patch.object(_review, "prompt", return_value="PROMPT"))
            stack.enter_context(mock.patch.object(_review, "make_previews", return_value=""))
            stack.enter_context(mock.patch.object(_review, "screenshot_previews", return_value=""))
            stack.enter_context(mock.patch.object(_review, "agy_ok", return_value=True))
            stack.enter_context(mock.patch.object(_review, "codex_ok", return_value=True))
            stack.enter_context(mock.patch.object(_review, "claude_ok", return_value=True))
            stack.enter_context(mock.patch.object(_review, "REVIEWER_POOL", _review.REVIEWERS))
            stack.enter_context(mock.patch.object(_review, "BACKEND", "github"))
            stack.enter_context(mock.patch.object(_review, "acceptance_gate", return_value=[]))
            stack.enter_context(mock.patch.object(_review, "run_reviewer", side_effect=lambda r, *a: reviewers.append(r) or "x"))
            stack.enter_context(mock.patch.object(_review, "parse_verdict", return_value={"verdict": "pass"}))
            stack.enter_context(mock.patch.object(_review, "sound_guard", side_effect=lambda i, n, v: v))
            stack.enter_context(mock.patch.object(_review, "ui_guard", side_effect=lambda n, s, v, d=None: v))
            stack.enter_context(mock.patch.object(_review, "motion_guard", side_effect=lambda d, s, v: v))
            stack.enter_context(mock.patch.object(_review, "record_run"))
            stack.enter_context(mock.patch.object(_review, "pr_open", return_value=True))
            stack.enter_context(mock.patch.object(_review, "merge", side_effect=lambda *a, **k: merged.append(a[0]) or True))
            stack.enter_context(mock.patch.object(_review, "ask_owner", side_effect=lambda p, r: asked.append(r)))
            stack.enter_context(mock.patch.object(_review, "comment"))
            stack.enter_context(mock.patch.object(_review, "linear"))
            shm = stack.enter_context(mock.patch.object(_review, "sh", side_effect=sh))
            _review.review(pr, st)
        posted = [c.args[-1] for c in shm.call_args_list if c.args[:3] == ("gh", "pr", "comment")]
        return reviewers, merged, asked, posted

    def test_small_red_main_fix_gets_a_fast_track_review_and_merges(self):
        # Old code: the least-used reviewer reviews and the comment has no fast-track line.
        st = dict(self.red_st(), reviews_today={"day": time.strftime("%Y-%m-%d"), "claude": 9})
        reviewers, merged, asked, posted = self._review({"description": "[agent=codex] Fix it."}, st,
                                                        [self.f("Sources/Board.swift")])
        self.assertEqual(reviewers, ["claude"], "fastest reviewer that is not the builder's vendor")
        self.assertEqual((merged, asked), ([7], []))
        self.assertIn("fast-track review", posted[0])
        self.assertIn("fast-track review", self.statuses.call_args_list[-1].args[-1])

    def test_small_pr_whose_issue_says_do_not_merge_still_goes_to_the_owner(self):
        st = dict(self.red_st(), reviews_today={"day": time.strftime("%Y-%m-%d"), "antigravity": 9})
        reviewers, merged, asked, posted = self._review({"description": "[agent=codex] Fix it. Do not merge."}, st,
                                                        [self.f("Sources/Board.swift")])
        self.assertEqual(merged, [])
        self.assertNotIn("fast-track review", posted[0])

    def test_small_pr_with_a_png_gets_the_normal_review(self):
        st = dict(self.red_st(), reviews_today={"day": time.strftime("%Y-%m-%d"), "antigravity": 9})
        reviewers, merged, asked, posted = self._review({}, st, [self.f("Sources/Board.swift", 11), self.f("a.png", 1)])
        self.assertEqual(reviewers, ["claude"])
        self.assertNotIn("fast-track review", posted[0])

    def test_fast_track_pass_merges_later_once_main_is_green(self):
        # Old code: a passed fast-track PR whose merge waited on red main went to auto_merge_ok again and stayed open.
        files = [self.f("App/Audio/theme.m4a", 0)]
        with mock.patch.object(_review, "pr_files", return_value=files):
            self.assertTrue(_review.passed_merge_ok(7, "d", [{"state": "success", "description": "codex: pass, fast-track review"}]))
            self.assertFalse(_review.passed_merge_ok(7, "d", [{"state": "success", "description": "codex: pass"}]))


class LiveStateGuardTests(unittest.TestCase):
    """A fast-track review test wrote its fixture (red main PLA-9 at sha abc) into the live state file,
    and the supervisor saw a red main that did not exist."""

    def test_unit_tests_never_point_at_the_live_state_file(self):
        self.assertTrue(os.path.realpath(_review.STATE).startswith(os.path.realpath(tempfile.gettempdir())),
                        _review.STATE)


class LoadStateDefaultsTests(unittest.TestCase):
    # 2026-12-15: a test fixture replaced the live state file with a dict that had no "done" or "since".
    # Every linear step then failed with KeyError 'done', so no work was dispatched for an hour.
    def test_a_state_file_without_done_or_since_still_loads_them(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"main_red": None}, f)
        with mock.patch.object(_review, "STATE", f.name):
            st = _review.load_state()
        os.remove(f.name)
        self.assertEqual(st["done"], [])
        self.assertIn("since", st)
        self.assertIsNone(st["main_red"])


class UnknownSettingsTests(unittest.TestCase):
    def test_warns_once_per_unknown_key(self):
        st, sent = {}, []

        def fake_alarm(st_, key, subject, body):
            if key not in st_.setdefault("alarmed", {}):
                st_["alarmed"][key] = 1
                sent.append((subject, body))

        with mock.patch.object(_review.projectcfg, "unknown_keys", return_value=[("lessons_holdut", "lessons_holdout")]), \
             mock.patch("builtins.print") as p:
            _review.warn_unknown_settings(st, fake_alarm)
            _review.warn_unknown_settings(st, fake_alarm)
        self.assertEqual(len(sent), 1)
        self.assertIn("Did you mean lessons_holdout?", sent[0][1])
        self.assertEqual(p.call_count, 1)

    def test_quiet_when_every_key_is_known(self):
        with mock.patch.object(_review.projectcfg, "unknown_keys", return_value=[]):
            _review.warn_unknown_settings({}, lambda *a: self.fail("no alarm"))


class PrKeyRedMainTests(unittest.TestCase):
    """PLA-1609: a red-main fix whose key is only in its PR title must still merge."""

    def test_merge_paused_reads_the_key_from_the_pr_title(self):
        from review import merge_paused
        red = {"main_red": {"sha": "abc", "issue": "PLA-9"}}
        fix = {"headRefName": "plan/fix-main", "title": "Fix main (PLA-9)"}
        other = {"headRefName": "plan/other", "title": "Other (PLA-7)"}
        self.assertFalse(merge_paused(red, fix))
        self.assertTrue(merge_paused(red, other))

    def test_open_pr_keys_use_the_title_too(self):
        from review import open_pr_keys
        prs = [{"headRefName": "x/pla-3-a", "title": "A"}, {"headRefName": "plan/b", "title": "B (PLA-4)"}]
        self.assertEqual(open_pr_keys(prs), {"PLA-3", "PLA-4"})

    def test_work_left_counts_a_failed_git_command_as_work_left(self):
        import review
        from review import unsaved_work, work_left
        fail = mock.Mock(returncode=128, stdout="", stderr="fatal")
        with mock.patch.object(review.os.path, "isdir", return_value=True), \
                mock.patch.object(review, "sh", return_value=fail):
            self.assertTrue(unsaved_work(*work_left("/some/tree")))


def test_reused_side_job_pid_is_treated_as_ended():
    import review
    job = {"tree": "/tree", "key": "PLA-1614", "issue": "id", "pid": 123,
           "pid_start": "old", "log": "/missing"}
    st = {review.SIDE_LANES["antigravity"]["job"]: job}
    with mock.patch.object(review, "BACKEND", "linear"), \
         mock.patch.object(review, "sh", return_value=mock.Mock(stdout="new\n", returncode=0)), \
         mock.patch.object(review.subprocess, "run", return_value=mock.Mock(returncode=0)), \
         mock.patch.object(review, "stop_job") as stop, \
         mock.patch.object(review, "commit_leftovers", return_value=None) as finish:
        review.run_side("antigravity", [], st, [])
    stop.assert_not_called()
    finish.assert_called_once()


def test_reused_gate_pid_is_not_stopped():
    import review
    sha = "a" * 40
    st = {"main_gate": {"sha": sha, "started": 0, "pid": 4242, "pid_start": "old"},
          "main_red": None, "main_checked": sha, "main_timeout_sha": sha}
    def fake_sh(*args, **kwargs):
        return mock.Mock(stdout="new\n" if args[0] == "ps" else sha, returncode=0)
    with mock.patch.object(review, "read_text", return_value=None), \
         mock.patch.object(review.os, "killpg") as killpg, \
         mock.patch.object(review, "sh", side_effect=fake_sh):
        review.main_gate(st, [], now=review.GATE_GIVE_UP + 1)
    killpg.assert_not_called()
    assert st["main_gate"] is None


def test_pid_start_is_saved_for_side_jobs():
    import review
    def fake_sh(*args, **kwargs):
        return mock.Mock(stdout="  Mon Dec  1 12:00:00 2026\n" if args[0] == "ps" else "", stderr="", returncode=0)
    st = {}
    with mock.patch.object(review, "sh", side_effect=fake_sh), \
         mock.patch.object(review.os, "makedirs"), mock.patch("builtins.open", mock.mock_open()), \
         mock.patch.object(review.subprocess, "Popen", return_value=mock.Mock(pid=123)):
        review.start_agy("PLA-1614", "id", "branch", "origin/main", "text", st, model="m", effort="e")
    assert st[review.SIDE_LANES["antigravity"]["job"]]["pid_start"] == "Mon Dec  1 12:00:00 2026"


def test_gate_pid_start_checks_and_storage():
    import review
    sha = "a" * 40
    for current, should_kill in (("old\n", True), ("", False), ("new\n", False)):
        st = {"main_gate": {"sha": sha, "started": 0, "pid": 4242, "pid_start": "old"},
              "main_red": None, "main_checked": sha, "main_timeout_sha": sha}
        def fake_sh(*args, **kwargs):
            return mock.Mock(stdout=current if args[0] == "ps" else sha, returncode=0)
        with mock.patch.object(review, "read_text", return_value=None), \
             mock.patch.object(review.os, "killpg") as killpg, mock.patch.object(review, "sh", side_effect=fake_sh):
            review.main_gate(st, [], now=review.GATE_GIVE_UP + 1)
        assert killpg.called == should_kill
    st = {"main_gate": None, "main_red": None, "main_checked": sha}
    def fake_sh(*args, **kwargs):
        return mock.Mock(stdout="start\n" if args[0] == "ps" else "b" * 40, returncode=0)
    with mock.patch.object(review, "read_text", return_value=None), \
         mock.patch.object(review, "checkout_detached", return_value=True), \
         mock.patch.object(review.os.path, "isdir", return_value=True), \
         mock.patch.object(review.os, "getloadavg", return_value=(1, 1, 1)), \
         mock.patch.object(review.subprocess, "Popen", return_value=mock.Mock(pid=777)), \
         mock.patch.object(review, "sh", side_effect=fake_sh):
        review.main_gate(st, [], now=100)
    assert st["main_gate"]["pid_start"] == "start"


class BackgroundWaitBanTests(unittest.TestCase):
    """2026-12-22: a Cyrus builder started its test run in the background, armed ScheduleWakeup and ended its
    turn. Cyrus ended the session and the test run died with the work uncommitted (DR-420, now on the Mac too)."""

    def test_each_cyrus_repo_bans_monitor_and_schedule_wakeup(self):
        cfg = {"repositories": [{"name": "a", "disallowedTools": ["AskUserQuestion"]}, {"name": "b"}]}
        self.assertTrue(_review.ban_background_waits(cfg))
        for repo in cfg["repositories"]:
            self.assertIn("Monitor", repo["disallowedTools"])
            self.assertIn("ScheduleWakeup", repo["disallowedTools"])
        self.assertIn("AskUserQuestion", cfg["repositories"][0]["disallowedTools"])

    def test_no_change_when_already_banned(self):
        cfg = {"repositories": [{"name": "a", "disallowedTools": ["Monitor", "ScheduleWakeup"]}]}
        self.assertFalse(_review.ban_background_waits(cfg))


class NightlySkipsOpenRedMain(unittest.TestCase):
    """A nightly gate.sh failure while the main gate's red-main card is open files no second card for the same fault."""

    def run_nightly(self, state):
        fail = mock.Mock(returncode=1, stdout="TEST FAILED", stderr="")
        with mock.patch.object(_review, "sh", side_effect=lambda *a, **k: mock.Mock(returncode=0, stdout="abc1234\n", stderr="") if a[:2] in (("git", "fetch"), ("git", "worktree"), ("git", "rev-parse")) else fail), \
                mock.patch.object(_review, "load_state", return_value=state), \
                mock.patch.object(_review.tempfile, "mkdtemp", return_value="/tmp/nightly-x"), \
                mock.patch.object(_review, "file_issue") as filed, contextlib.redirect_stdout(io.StringIO()):
            _review.nightly()
        return filed

    def test_skips_while_red_main_card_open(self):
        self.assertFalse(self.run_nightly({"main_red": {"sha": "abc1234", "issue": "X-1"}}).called)

    def test_files_when_main_not_red(self):
        self.assertTrue(self.run_nightly({"main_red": None}).called)
