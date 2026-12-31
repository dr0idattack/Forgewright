"""The learning loop: each role gets its own lessons, and a weekly review fail rate shows if the lessons work."""
import os
import unittest
from unittest import mock

import ghdash
import ghstatus
import supervise_gh as s
from test_lanes import load_review

LESSONS = ("# L\n\n## For card writers\n- CARD\n\n## For planners\n- PLAN\n\n## For builders\n- BUILD\n\n"
           "## For reviewers\n- REVIEW\n")
DAY = 24 * 3600
NOW = 1_800_000_000


class RoleLessons(unittest.TestCase):
    def setUp(self):
        self.r = load_review("demogame")
        out = mock.Mock(returncode=0, stdout=LESSONS)
        for p in (mock.patch.object(self.r, "LESSONS_FILE", "docs/lessons.md"), mock.patch.object(self.r, "sh", return_value=out)):
            p.start()
            self.addCleanup(p.stop)

    def test_cap_warning_once_per_file_content(self):
        out = self.r.sh.return_value
        out.stdout = LESSONS + "- " + "x" * 100
        with mock.patch.object(self.r, "LESSONS_MAX", 10), mock.patch("builtins.print") as log:
            self.r.lessons_text()
            self.r.lessons_text()
            out.stdout += "changed"
            self.r.lessons_text()
        self.assertEqual(log.call_count, 2)

    def test_reviewer_gets_only_the_reviewer_lessons(self):
        text = self.r.github_prompt("DR-1", "desc", 5, "body", "title")
        self.assertIn("- REVIEW", text)
        for other in ("- PLAN", "- BUILD", "- CARD"):
            self.assertNotIn(other, text)

    def test_builder_gets_only_the_builder_lessons(self):
        text = self.r.builder_prompt("DR-1", "do it")
        self.assertIn("- BUILD", text)
        for other in ("- PLAN", "- REVIEW", "- CARD"):
            self.assertNotIn(other, text)

    def test_planner_keeps_planner_and_builder_lessons(self):
        text = self.r.lessons_text()
        self.assertIn("- PLAN", text)
        self.assertIn("- BUILD", text)
        self.assertNotIn("- REVIEW", text)

    def test_no_lessons_file_no_text(self):
        with mock.patch.object(self.r, "LESSONS_FILE", ""):
            self.assertNotIn("Lessons", self.r.github_prompt("DR-1", "d", 5))
            self.assertNotIn("Lessons", self.r.builder_prompt("DR-1", "do it"))


class SimulatorOff(unittest.TestCase):
    """Owner 2026-12-15: the simulator is down; code now, test later. FACTORY_NO_SIM tells every role to skip it."""
    def setUp(self):
        self.r = load_review("demogame")

    def flag(self, on):
        return mock.patch.object(self.r, "get", lambda k, *a, **kw: "1" if on and k == "FACTORY_NO_SIM" else "")

    def test_every_role_hears_the_simulator_is_off(self):
        with self.flag(True), mock.patch.object(self.r, "LESSONS_FILE", ""):
            for text in (self.r.lessons_text(), self.r.github_prompt("DR-1", "d", 5), self.r.builder_prompt("DR-1", "do it")):
                self.assertIn("simulator is off", text)

    def test_screenshots_that_need_no_simulator_still_run(self):
        # A web lane read "do not run screenshot tests" and skipped a headless-browser screenshot the issue asked
        # for; the reviewer then passed it. Only simulator work is off.
        note = self.r.SIM_OFF.lower()
        self.assertIn("headless browser", note)
        self.assertNotIn("missing simulator tests or screenshots", note)

    def test_no_flag_no_note(self):
        with self.flag(False), mock.patch.object(self.r, "LESSONS_FILE", ""):
            self.assertNotIn("simulator is off", self.r.builder_prompt("DR-1", "do it"))


class NoClone(unittest.TestCase):
    def test_a_missing_clone_gives_no_lessons(self):
        r = load_review("demogame")
        with mock.patch.object(r, "LESSONS_FILE", "docs/lessons.md"), \
                mock.patch.object(r, "sh", side_effect=FileNotFoundError("no repo")):
            self.assertEqual(r.lessons_text(), "")
            self.assertIn("adversarial code reviewer", r.github_prompt("DR-1", "d", 5))


class Trend(unittest.TestCase):
    def test_record_keeps_four_weeks(self):
        r = load_review("demogame")
        st = {"reviews": [[NOW - 40 * DAY, "DR-0", "fail"]]}
        r.record_review(st, "DR-1", "fail", NOW)
        r.record_review(st, "DR-1", "error", NOW)  # no verdict: not counted
        self.assertEqual(st["reviews"], [[NOW, "DR-1", "fail", "", []]])

    def test_weekly_fail_rate(self):
        rows = [[NOW - 1 * DAY, "A", "fail"], [NOW - 2 * DAY, "A", "pass"], [NOW - 3 * DAY, "B", "pass"],
                [NOW - 8 * DAY, "C", "fail"], [NOW - 9 * DAY, "C", "fail"], [NOW - 10 * DAY, "C", "pass"],
                [NOW - 20 * DAY, "D", "fail"]]
        t = ghstatus.review_trend(rows, NOW)
        self.assertEqual(t["this_week"], {"reviews": 3, "fails": 1, "rate": 33})
        self.assertEqual(t["last_week"], {"reviews": 3, "fails": 2, "rate": 67})
        self.assertEqual(ghstatus.trend_line(t), "Review fail rate: this week 33% (1 of 3), last week 67% (2 of 3).")
        self.assertEqual(ghstatus.trend_line(ghstatus.review_trend([], NOW)),
                         "Review fail rate: this week no reviews, last week no reviews.")

    def test_dashboard_shows_the_trend(self):
        import test_ghdash
        snap = {**test_ghdash.SNAP, "learning": {"trend": "Review fail rate: this week 33% (1 of 3), last week 67% (2 of 3).",
                                                 "lessons_file": "docs/lessons.md"}}
        page = ghdash.render(snap, ["demo"], "T", "")
        self.assertIn("Learning", page)
        self.assertIn("this week 33%", page)
        self.assertIn("docs/lessons.md", page)

    def test_retro_prompt_gets_the_trend(self):
        self.assertIn("{trend}", s.RETRO)
        text = s.RETRO.format(project="p", home="h", repo="r", lessons="docs/lessons.md", trend="TREND-LINE", scores="S")
        self.assertIn("TREND-LINE", text)


if __name__ == "__main__":
    unittest.main()


class LessonsVersions(unittest.TestCase):
    def test_each_verdict_carries_the_lessons_version(self):
        r = load_review("demogame")
        st = {}
        r.record_review(st, "DR-1", "fail", NOW, "abc1234")
        self.assertEqual(st["reviews"], [[NOW, "DR-1", "fail", "abc1234", []]])

    def test_lessons_version_is_the_blob_hash_or_empty(self):
        r = load_review("demogame")
        out = mock.Mock(returncode=0, stdout="abc1234def\n")
        with mock.patch.object(r, "LESSONS_FILE", "docs/lessons.md"), mock.patch.object(r, "sh", return_value=out):
            self.assertEqual(r.lessons_version(), "abc1234")
        with mock.patch.object(r, "LESSONS_FILE", ""):
            self.assertEqual(r.lessons_version(), "")
        with mock.patch.object(r, "LESSONS_FILE", "docs/lessons.md"), mock.patch.object(r, "sh", side_effect=OSError):
            self.assertEqual(r.lessons_version(), "")

    def rows(self, version, start, issues):
        """issues: list of verdict lists, one list per issue, in review order."""
        out, t = [], start
        for n, verdicts in enumerate(issues):
            for v in verdicts:
                t += 60
                out.append([t, f"{version}-{n}", v, version])
        return out

    def test_scores_include_all_review_rounds_and_unpassed_issues(self):
        rows = [[1, "A", "pass", "v"], [2, "A", "fail", "v"],
                [3, "B", "fail", "v"], [4, "C", "fail", "v"], [5, "C", "fail", "v"]]
        self.assertEqual(ghstatus.lessons_scores(rows), [
            {"version": "v", "issues": 3, "first_try": 33, "rounds": 1.7, "minutes": 0, "tokens": None}])

    def test_scores_per_version(self):
        rows = (self.rows("old", NOW - 20 * DAY, [["fail", "pass"], ["fail", "fail", "pass"], ["pass"], ["fail", "pass"], ["fail", "pass"]])
                + self.rows("new", NOW - 5 * DAY, [["pass"], ["pass"], ["fail", "pass"], ["pass"], ["pass"]]))
        s = ghstatus.lessons_scores(rows)
        self.assertEqual([x["version"] for x in s], ["old", "new"])
        self.assertEqual(s[0], {"version": "old", "issues": 5, "first_try": 20, "rounds": 2.0, "minutes": 0, "tokens": None})
        self.assertEqual(s[1], {"version": "new", "issues": 5, "first_try": 80, "rounds": 1.2, "minutes": 0, "tokens": None})
        self.assertEqual(ghstatus.lessons_verdict(s), "better")

    def test_worse_and_too_early(self):
        good = self.rows("a", NOW - 20 * DAY, [["pass"]] * 5)
        bad = self.rows("b", NOW - 5 * DAY, [["fail", "pass"]] * 5)
        self.assertEqual(ghstatus.lessons_verdict(ghstatus.lessons_scores(good + bad)), "worse")
        few = self.rows("c", NOW - 1 * DAY, [["pass"]] * 2)
        self.assertEqual(ghstatus.lessons_verdict(ghstatus.lessons_scores(good + few)), "too early")
        self.assertEqual(ghstatus.lessons_verdict(ghstatus.lessons_scores(good)), "too early")

    def test_an_issue_counts_under_its_first_lessons_version(self):
        rows = [[NOW, "X", "fail", "a"], [NOW + 60, "X", "pass", "b"], [NOW + 120, "Y", "fail", "b"]]
        s = ghstatus.lessons_scores(rows)
        self.assertEqual(s, [{"version": "a", "issues": 1, "first_try": 0, "rounds": 2.0, "minutes": 0, "tokens": None},
                             {"version": "b", "issues": 1, "first_try": 0, "rounds": 1.0, "minutes": 0, "tokens": None}])

    def test_old_rows_without_a_version_count_as_unknown(self):
        s = ghstatus.lessons_scores([[NOW, "X", "pass"]])
        self.assertEqual(s[0]["version"], "unknown")

    def test_revert_to_earlier_version_makes_it_newest(self):
        good = self.rows("a", NOW - 10 * DAY, [["pass"]] * 5)
        bad = self.rows("b", NOW - 5 * DAY, [["fail", "pass"]] * 5)
        reverted = [[NOW - DAY, "R1", "pass", "a"]]
        s = ghstatus.lessons_scores(good + bad + reverted)
        self.assertEqual([x["version"] for x in s], ["b", "a"])
        self.assertEqual(ghstatus.lessons_verdict(s), "better")

    def test_score_lines_and_retro_rule(self):
        s = [{"version": "old", "issues": 5, "first_try": 20, "rounds": 2.0},
             {"version": "new", "issues": 5, "first_try": 80, "rounds": 1.2}]
        text = ghstatus.score_lines(s)
        self.assertIn("Lessons new: 5 issues, 80% passed the first review, 1.2 review rounds", text)
        self.assertIn("better than the version before", text)
        self.assertIn("{scores}", s_retro())
        self.assertIn("revert", s_retro().lower())

    def test_dashboard_shows_the_scores(self):
        import test_ghdash
        snap = {**test_ghdash.SNAP, "learning": {"trend": "T", "lessons_file": "docs/lessons.md",
                                                 "scores": "Lessons new: 5 issues, 80% passed the first review"}}
        self.assertIn("80% passed the first review", ghdash.render(snap, ["demo"], "T", ""))


def s_retro():
    return s.RETRO


class ScoreMath(unittest.TestCase):
    """Check lessons_scores against a hand-worked case and a second, plain implementation on random data."""

    def test_hand_worked(self):
        import ghstatus as g
        rows = [  # v1: A pass first try, B fail+pass (2 rounds), C fail+fail+pass (3); v2: D pass, E open
            [1, "A", "pass", "v1"], [2, "B", "fail", "v1"], [3, "C", "fail", "v1"], [4, "B", "pass", "v2"],
            [5, "C", "fail", "v2"], [6, "D", "pass", "v2"], [7, "E", "fail", "v2"], [8, "C", "pass", "v2"]]
        self.assertEqual(g.lessons_scores(rows), [
            {"version": "v1", "issues": 3, "first_try": 33, "rounds": 2.0, "minutes": 0, "tokens": None},
            {"version": "v2", "issues": 2, "first_try": 50, "rounds": 1.0, "minutes": 0, "tokens": None}])

    def test_matches_plain_version(self):
        import random
        import ghstatus as g
        rnd = random.Random(7)
        for _ in range(300):
            rows, t = [], 0
            for k in range(rnd.randint(0, 25)):
                for _ in range(rnd.randint(1, 4)):
                    t += rnd.randint(1, 50)
                    rows.append([t, f"K{k}", rnd.choice(["pass", "fail"]), rnd.choice(["a", "b", "c", ""])])
            rnd.shuffle(rows)
            want = {}
            for key in {r[1] for r in rows}:
                mine = sorted((r for r in rows if r[1] == key), key=lambda r: r[0])
                want.setdefault(mine[0][3] or "unknown", []).append((len(mine), mine[0][2] == "pass"))
            got = {s["version"]: s for s in g.lessons_scores(rows)}
            self.assertEqual(set(got), set(want))
            for v, ns in want.items():
                self.assertEqual(got[v]["issues"], len(ns))
                self.assertEqual(got[v]["first_try"], round(100 * sum(first for _, first in ns) / len(ns)))
                self.assertAlmostEqual(got[v]["rounds"], round(sum(n for n, _ in ns) / len(ns), 1))

    def test_verdict_needs_both_ready(self):
        import ghstatus as g
        s = lambda v, n, f, r: {"version": v, "issues": n, "first_try": f, "rounds": r}
        self.assertEqual(g.lessons_verdict([s("a", 5, 40, 2.0), s("b", 5, 60, 1.5)]), "better")
        self.assertEqual(g.lessons_verdict([s("a", 5, 60, 1.5), s("b", 5, 40, 2.0)]), "worse")
        self.assertEqual(g.lessons_verdict([s("a", 5, 60, 1.5), s("b", 5, 60, 2.0)]), "worse")  # tie: rounds decide
        self.assertEqual(g.lessons_verdict([s("a", 5, 60, 1.5), s("b", 5, 60, 1.5)]), "same")
        self.assertEqual(g.lessons_verdict([s("a", 5, 40, 2.0), s("b", 4, 99, 1.0)]), "too early")
        self.assertEqual(g.lessons_verdict([s("a", 9, 40, 2.0)]), "too early")


class FailKinds(unittest.TestCase):
    """Fixed and broken kinds of failure per lessons version (the AutoSaddler reflection step, made cheap)."""

    def kinds(self, reviewer, *texts):
        r = load_review("demogame")
        return r.fail_kinds({"verdict": "fail", "findings": [{"severity": "blocker", "text": t} for t in texts]}, reviewer)

    def test_precheck_kinds_name_the_check(self):
        """Real pre-check lines: each kind names what to fix, so the counts show which check costs the most rounds."""
        for text, kind in (
                ("Targeted test `swift test --filter X` fails at abc1234 (exit 1), run by the factory", "test-fails"),
                ("A test fails at the head: 3 failures", "test-fails"),
                ("Acceptance check `pytest` fails here but passes on main", "test-fails"),
                ("No head SHA in PR body. Write the test result as `swift test`", "stale-result"),
                ("Stale PR body: no SHA matches head 59062dd3.", "stale-result"),
                ("PR body says 'pending'. Replace it with the real result.", "stale-result"),
                ("No test result in PR body. Run the targeted tests", "stale-result"),
                ("New test in class FooTests, but the PR body names no run of FooTests.", "stale-result"),
                ("No Acceptance checklist in PR body. Add it", "checklist"),
                ("Acceptance checklist item 3 has no evidence.", "checklist"),
                ("The issue asks for something on a screen, but the diff changes no screen file", "missing-part"),
                ("Scratch file in diff: .factory/ISSUE.md.", "scratch-file"),
                ("Unexpected problem", "other")):
            self.assertEqual(self.kinds("pre-check", text), [kind], text)

    def test_review_kinds_name_the_cause_before_the_area(self):
        """Real review findings (2026-12): the cause comes first, so a missing screen is not counted as "ui"."""
        for text, kind in (
                ("The PR says recordings were not captured. The issue requires recordings for owner listening", "owner-step"),
                ("Results announce the open B-side: No results-screen code changed in diff.", "missing-part"),
                ("The spec asks for a sound, but the diff changes no audio file", "missing-part"),
                ("The five new smoke checks have never been executed", "no-evidence"),
                ("PR reports fast gate on 8a31e2b, before the final merge commit", "no-evidence"),
                ("The regression test stops after levelStartSong, so it would still pass if the song restarted", "weak-test"),
                ("No test covers the new parser", "weak-test"),
                ("The east-facing sprite has a tube across its back", "art"),
                ("Setting volume to zero makes the cue silent", "sound"),
                ("The button overlaps the title", "ui"),
                ("The 1-star score of level 13 is negative", "balance"),
                ("Adding a non-optional key breaks every existing save", "other")):
            self.assertEqual(self.kinds("codex", text), [kind], text)

    def test_kinds_come_from_the_findings(self):
        r = load_review("demogame")
        v = {"verdict": "fail", "findings": [
            {"severity": "blocker", "text": "No test covers the new parser"},
            {"severity": "major", "file": "ui/Menu.swift", "text": "The button overlaps the title"},
            {"severity": "minor", "text": "Docs typo"}]}  # minor findings do not count
        self.assertEqual(r.fail_kinds(v, "codex"), ["ui", "weak-test"])
        self.assertEqual(r.fail_kinds({"verdict": "pass", "findings": []}, "codex"), [])

    def test_unmet_criteria_count_too(self):
        """Many reviews name the fault only in an unmet criterion; those rows were all "other"."""
        r = load_review("demogame")
        v = {"verdict": "fail", "findings": [], "criteria": [
            {"met": True, "text": "Saves stars", "evidence": "No test covers it"},
            {"met": False, "text": "Flip the record on the map", "evidence": "No map code changed in the diff"}]}
        self.assertEqual(r.fail_kinds(v, "codex"), ["missing-part"])

    def test_rows_with_the_old_kind_names_are_not_compared(self):
        """The kinds got new names on 2026-12-21: comparing old rows with new ones would blame a lessons change."""
        t = ghstatus.KINDS_SINCE
        old = self.rows("a", t - 9 * DAY, [["tests"]] * 5)
        new = self.rows("b", t + DAY, [["weak-test"]] * 5)
        self.assertEqual(ghstatus.kind_changes(old + new), {"broken": [], "fixed": []})

    def test_record_keeps_the_kinds(self):
        r = load_review("demogame")
        st = {}
        r.record_review(st, "DR-1", "fail", NOW, "abc1234", ["ui"])
        self.assertEqual(st["reviews"], [[NOW, "DR-1", "fail", "abc1234", ["ui"]]])

    def rows(self, version, start, kinds):
        """kinds: one entry per review: a list of fail kinds, or None for a pass."""
        return [[start + 60 * n, f"{version}{n}", "pass" if k is None else "fail", version, k or []]
                for n, k in enumerate(kinds)]

    def test_broken_and_fixed_kinds(self):
        old = self.rows("a", NOW - 9 * DAY, [["tests"], ["tests"], ["tests"], None, None, None, None, None, None, None])
        new = self.rows("b", NOW - 2 * DAY, [["ui"], ["ui"], ["ui"], ["tests"], None, None, None, None, None, None])
        c = ghstatus.kind_changes(old + new)
        self.assertEqual(c["broken"], [("ui", 0, 30)])
        self.assertEqual(c["fixed"], [("tests", 30, 10)])
        text = ghstatus.score_lines(ghstatus.lessons_scores(old + new), old + new)
        self.assertIn("Broken since the last lessons change: ui (0% to 30% of reviews)", text)
        self.assertIn("Fixed: tests (30% to 10% of reviews)", text)

    def test_small_or_noisy_changes_are_not_reported(self):
        old = self.rows("a", NOW - 9 * DAY, [["ui"], None, None, None, None, None, None, None, None, None])
        new = self.rows("b", NOW - 2 * DAY, [["ui"], ["ui"], None, None, None, None, None, None, None, None])
        self.assertEqual(ghstatus.kind_changes(old + new), {"broken": [], "fixed": []})  # +10 points but only 2 fails
        few = self.rows("b", NOW - 2 * DAY, [["ui"], ["ui"], ["ui"]])
        self.assertEqual(ghstatus.kind_changes(old + few), {"broken": [], "fixed": []})  # under 5 reviews
        self.assertEqual(ghstatus.kind_changes([[NOW, "X", "fail", "a"]]), {"broken": [], "fixed": []})  # old rows

    def test_retro_acts_on_broken_kinds(self):
        self.assertIn("broken", s_retro().lower())
        self.assertIn("{scores}", s_retro())

    def test_kind_changes_orders_reverted_version_newest(self):
        old = self.rows("a", NOW - 9 * DAY, [None] * 6)
        bad = self.rows("b", NOW - 5 * DAY, [["other"], ["other"], ["other"], None, None, None])
        reverted = [[NOW - DAY, "R1", "pass", "a", []]]
        c = ghstatus.kind_changes(old + bad + reverted)
        self.assertEqual(c["broken"], [])
        self.assertEqual(c["fixed"], [("other", 50, 0)])


class Cost(unittest.TestCase):
    """Score = success and cost (HarnessMM): a lessons change that passes more by running much longer is not simply better."""

    def test_tokens_from_the_run_log(self):
        r = load_review("demogame")
        self.assertEqual(r.run_tokens("done\ntokens used\n12,345\n"), 12345)
        self.assertEqual(r.run_tokens("tokens used: 900"), 900)
        self.assertEqual(r.run_tokens('{"input_tokens": 100, "output_tokens": 50}\n{"input_tokens": 10, "output_tokens": 5}'), 165)
        self.assertIsNone(r.run_tokens("no count here"))

    def test_record_run_keeps_four_weeks(self):
        r = load_review("demogame")
        st = {"runs": [[NOW - 40 * DAY, "OLD", 60, None]]}
        r.record_run(st, "DR-1", 125.6, 900, NOW)
        self.assertEqual(st["runs"], [[NOW, "DR-1", 126, 900]])

    def test_scores_carry_minutes_and_tokens(self):
        reviews = [[NOW, "A", "pass", "v1"], [NOW, "B", "fail", "v1"], [NOW + 60, "B", "pass", "v1"]]
        runs = [[NOW, "A", 600, 1000], [NOW, "B", 300, None], [NOW, "B", 900, 3000], [NOW, "Z", 60, 5]]
        s = ghstatus.lessons_scores(reviews, runs)[0]
        self.assertEqual(s["minutes"], 15.0)  # A 10 min, B 20 min
        self.assertEqual(s["tokens"], 1000)  # only A reported every run
        self.assertEqual(ghstatus.lessons_scores(reviews)[0].get("minutes"), 0)

    def test_verdict_weighs_cost(self):
        s = lambda v, f, m: {"version": v, "issues": 5, "first_try": f, "rounds": 1.5, "minutes": m, "tokens": None}
        self.assertEqual(ghstatus.lessons_verdict([s("a", 40, 10), s("b", 60, 11)]), "better")
        self.assertEqual(ghstatus.lessons_verdict([s("a", 40, 10), s("b", 60, 13)]), "costly")
        self.assertEqual(ghstatus.lessons_verdict([s("a", 60, 10), s("b", 60, 8)]), "better")  # same passes, 20% cheaper
        self.assertEqual(ghstatus.lessons_verdict([s("a", 60, 10), s("b", 60, 9)]), "same")
        self.assertEqual(ghstatus.lessons_verdict([s("a", 60, 10), s("b", 40, 5)]), "worse")
        self.assertIn("costly", ghstatus.VERDICT_TEXT)

    def test_score_lines_show_cost(self):
        sc = [{"version": "v1", "issues": 5, "first_try": 80, "rounds": 1.2, "minutes": 14.5, "tokens": 52000}]
        self.assertIn("14.5 agent minutes and 52000 tokens per issue", ghstatus.score_lines(sc))
        sc[0]["tokens"] = None
        self.assertIn("14.5 agent minutes per issue", ghstatus.score_lines(sc))


class LessonsCap(unittest.TestCase):
    """Over the cap: drop whole lines and say so in the log, never cut a lesson in the middle (2026-12-15)."""
    def setUp(self):
        self.r = load_review("demogame")
        long = "# L\n\n## For planners\n" + "".join(f"- lesson {i} " + "x" * 80 + "\n" for i in range(40))
        out = mock.Mock(returncode=0, stdout=long)
        for p in (mock.patch.object(self.r, "LESSONS_FILE", "docs/lessons.md"), mock.patch.object(self.r, "sh", return_value=out)):
            p.start()
            self.addCleanup(p.stop)

    def test_over_cap_keeps_whole_lines_and_logs(self):
        with mock.patch("builtins.print") as pr:
            text = self.r.project_lessons(self.r.LESSONS_FOR, "intro")
        body = text.split("intro", 1)[1].strip()
        self.assertLessEqual(len(body), self.r.LESSONS_MAX)
        self.assertTrue(body.splitlines()[-1].endswith("x" * 80))
        self.assertTrue(any("over the" in str(c) for c in pr.call_args_list))


class FolderRules(unittest.TestCase):
    """Layered context (owner 2026-12-15): reviewers read the AGENTS.md of each changed folder, not only the root."""
    def test_reviewer_prompts_name_folder_rules(self):
        r = load_review("demogame")
        with mock.patch.object(r, "LESSONS_FILE", ""):
            for text in (r.github_prompt("DR-1", "desc", 5, "body", "title"), r.prompt("DR-1", "desc", 5)):
                self.assertIn(r.FOLDER_RULES, text)



class LessonsHoldout(unittest.TestCase):
    """Owner 2026-12-16: lessons_holdout sends a share of issues to a no-lessons arm, so the lessons get a true A/B test."""

    def setUp(self):
        self.r = load_review("demogame")
        out = mock.Mock(returncode=0, stdout=LESSONS)
        for p in (mock.patch.object(self.r, "LESSONS_FILE", "docs/lessons.md"), mock.patch.object(self.r, "sh", return_value=out)):
            p.start()
            self.addCleanup(p.stop)

    def test_off_by_default(self):
        self.assertEqual(self.r.LESSONS_HOLDOUT, 0.0)
        self.assertEqual({self.r.lessons_arm(f"DR-{n}") for n in range(200)}, {"lessons"})

    def test_arm_is_stable_and_near_the_share(self):
        arms = [self.r.lessons_arm(f"DR-{n}", 0.2) for n in range(2000)]
        self.assertTrue(0.17 < arms.count("holdout") / 2000 < 0.23)
        self.assertEqual(arms, [self.r.lessons_arm(f"DR-{n}", 0.2) for n in range(2000)])
        self.assertEqual(self.r.lessons_arm("dr-7", 0.5), self.r.lessons_arm("DR-7", 0.5))  # branch keys are lower case
        self.assertEqual(self.r.lessons_arm("DR-7", 1.0), "holdout")
        self.assertEqual(self.r.lessons_arm("", 1.0), "lessons")  # no key: never held out

    def test_holdout_issue_gets_no_planner_or_builder_lessons_but_its_reviewer_keeps_them(self):
        with mock.patch.object(self.r, "LESSONS_HOLDOUT", 1.0):
            self.assertNotIn("- BUILD", self.r.builder_prompt("DR-1", "do it"))
            self.assertNotIn("- PLAN", self.r.lessons_text(key="DR-1"))
            self.assertIn("- REVIEW", self.r.github_prompt("DR-1", "desc", 5, "body", "title"))
        with mock.patch.object(self.r, "LESSONS_HOLDOUT", 0.0):
            self.assertIn("- BUILD", self.r.builder_prompt("DR-1", "do it"))
            self.assertIn("- PLAN", self.r.lessons_text(key="DR-1"))

    def test_plan_prompts_follow_the_arm(self):
        with mock.patch.object(self.r, "LESSONS_HOLDOUT", 1.0):
            self.assertNotIn("- PLAN", self.r.plan_review_prompt("t", "d", "1. x", "DR-1"))
        with mock.patch.object(self.r, "LESSONS_HOLDOUT", 0.0):
            self.assertIn("- PLAN", self.r.plan_review_prompt("t", "d", "1. x", "DR-1"))

    def test_review_row_names_the_arm_only_while_the_holdout_is_on(self):
        st = {}
        with mock.patch.object(self.r, "LESSONS_HOLDOUT", 0.0):
            self.r.record_review(st, "DR-1", "pass", NOW, "abc", (), "lessons")
        with mock.patch.object(self.r, "LESSONS_HOLDOUT", 0.2):
            self.r.record_review(st, "DR-2", "fail", NOW, "abc", ["ui"], "holdout")
        self.assertEqual(st["reviews"], [[NOW, "DR-1", "pass", "abc", []], [NOW, "DR-2", "fail", "abc", ["ui"], "holdout"]])


class HoldoutScores(unittest.TestCase):
    @staticmethod
    def arm_rows(arm, n, first_pass, start=0):
        """n issues in one arm; the first first_pass pass their first review, the rest fail it and pass the second."""
        rows = []
        for i in range(n):
            key = f"{arm}-{start + i}"
            if i < first_pass:
                rows.append([NOW + i, key, "pass", "v1", [], arm])
            else:
                rows += [[NOW + i, key, "fail", "v1", ["ui"], arm], [NOW + i + 1, key, "pass", "v1", [], arm]]
        return rows

    def test_open_issues_count_and_rounds_use_passed_only(self):
        rows = self.arm_rows("lessons", 4, 2) + [[NOW, "open-1", "fail", "v1", [], "lessons"]]
        s = ghstatus.holdout_scores(rows)["lessons"]
        self.assertEqual(s, {"issues": 5, "first_try": 40, "passed": 80, "rounds": 1.5})

    def test_holdout_reviews_never_score_a_lessons_version_or_kind(self):
        rows = self.arm_rows("lessons", 6, 6) + self.arm_rows("holdout", 6, 0)
        s = ghstatus.lessons_scores(rows)
        self.assertEqual([(x["issues"], x["first_try"]) for x in s], [(6, 100)])
        self.assertEqual(ghstatus.kind_changes(rows), {"broken": [], "fixed": []})

    def test_verdicts(self):
        def verdict(n, a, b):
            return ghstatus.holdout_verdict(ghstatus.holdout_scores(self.arm_rows("lessons", n, a) + self.arm_rows("holdout", n, b)))
        self.assertEqual(verdict(20, 18, 2)[0], "too early")  # under AB_MIN per arm
        self.assertEqual(verdict(60, 45, 24), ("helping", 35, 18, 52))
        self.assertEqual(verdict(60, 24, 45)[0], "hurting")
        self.assertEqual(verdict(60, 30, 28)[0], "no clear difference")

    def test_score_lines_show_the_arms(self):
        rows = self.arm_rows("lessons", 60, 45) + self.arm_rows("holdout", 60, 24)
        text = ghstatus.score_lines(ghstatus.lessons_scores(rows), rows)
        self.assertIn("A/B holdout, with lessons: 60 issues, 75% passed the first review", text)
        self.assertIn("holdout, no lessons: 60 issues, 40% passed the first review", text)
        self.assertIn("Difference +35 points (95% range +18 to +52). The lessons help", text)
        self.assertNotIn("A/B holdout", ghstatus.score_lines([], self.arm_rows("x", 3, 3)[:0] + [[NOW, "K", "pass", "v"]]))


class LinearBuilderLessons(unittest.TestCase):
    """PLA-1618: side-lane builders on the Linear backend must see the builder lessons and the sim note too."""

    def test_linear_builder_prompt_has_lessons_and_sim_note(self):
        import review
        out = mock.Mock(returncode=0, stdout=LESSONS)
        with mock.patch.object(review, "BACKEND", "linear"), mock.patch.object(review, "LESSONS_FILE", "docs/lessons.md"), \
                mock.patch.object(review, "sh", return_value=out), mock.patch.object(review, "get", return_value="1"):
            text = review.builder_prompt("PLA-1", "do it")
        self.assertIn("- BUILD", text)
        self.assertIn("simulator is off", text)
        for other in ("- PLAN", "- REVIEW", "- CARD"):
            self.assertNotIn(other, text)


class LessonsKeepNewest(unittest.TestCase):
    def test_over_cap_drops_the_oldest_lines_and_keeps_the_heading(self):
        r = load_review("demogame")
        long = "# L\n\n## For builders\n" + "".join(f"- lesson {i:02d} " + "x" * 80 + "\n" for i in range(40))
        out = mock.Mock(returncode=0, stdout=long)
        with mock.patch.object(r, "LESSONS_FILE", "docs/lessons.md"), mock.patch.object(r, "sh", return_value=out), \
                mock.patch("builtins.print"):
            text = r.project_lessons(("builder",), "intro")
        body = text.split("intro", 1)[1].strip()
        self.assertLessEqual(len(body), r.LESSONS_MAX)
        self.assertIn("lesson 39", body)
        self.assertNotIn("lesson 00", body)
        self.assertTrue(body.startswith("## For builders"))


class RetroCap(unittest.TestCase):
    def test_retro_states_the_real_cap(self):
        self.assertIn(f"{review_cap():,}", s.RETRO)
        self.assertNotIn("2,500", s.RETRO)


def review_cap():
    import review
    return review.LESSONS_MAX
