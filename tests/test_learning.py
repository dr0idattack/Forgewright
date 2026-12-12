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
        self.assertEqual(st["reviews"], [[NOW, "DR-1", "fail"]])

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
        text = s.RETRO.format(project="p", home="h", repo="r", lessons="docs/lessons.md", trend="TREND-LINE")
        self.assertIn("TREND-LINE", text)


if __name__ == "__main__":
    unittest.main()
