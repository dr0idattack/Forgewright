"""The Mac (Linear) lanes learn too: the reviewer reads the lessons, and supervise.py runs a daily retro per lane."""
import unittest
from unittest import mock

import review
import supervise


class LinearReviewerReadsLessons(unittest.TestCase):
    def test_linear_prompt_has_reviewer_lessons(self):
        with mock.patch.object(review, "BACKEND", "linear"), \
                mock.patch.object(review, "lessons_text", lambda roles=(), intro="": f"\n{intro}\nLESSON {roles}\n"):
            p = review.prompt("PLA-1", "spec", 5, "body", "title")
        self.assertIn("LESSON ('reviewer',)", p)


class MacRetro(unittest.TestCase):
    def test_one_lane_retro_a_day(self):
        seen = {}
        repos = {"app": "state.json", "two": "state-two.json"}
        self.assertEqual(supervise.retro_lane(repos, "docs/lessons.md", seen, 1000.0), "app")
        self.assertEqual(supervise.retro_lane(repos, "docs/lessons.md", seen, 1001.0), "two")
        self.assertIsNone(supervise.retro_lane(repos, "docs/lessons.md", seen, 1002.0))
        self.assertEqual(supervise.retro_lane(repos, "docs/lessons.md", seen, 1000.0 + 86400), "app")

    def test_no_lessons_file_no_retro(self):
        self.assertIsNone(supervise.retro_lane({"app": "state.json"}, "", {}, 1000.0))

    def test_retro_prompt_names_lane_files(self):
        p = supervise.retro_prompt("app", "state-two.json", "docs/lessons.md", "trend", "scores")
        for part in ("app", "review-two.log", "docs/lessons.md", "trend", "scores"):
            self.assertIn(part, p)

    def test_supervisor_prompt_uses_the_install_bot_handle(self):
        import os, subprocess, sys
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = subprocess.run([sys.executable, "-c", "import sys; sys.path[:0]=['mac']; import supervise; print(supervise.PROMPT)"],
                           cwd=root, capture_output=True, text=True, env={**os.environ, "FACTORY_BOT_LOGIN": "shopbot"})
        self.assertIn("@shopbot [agent=claude]", r.stdout, r.stderr[-300:])
