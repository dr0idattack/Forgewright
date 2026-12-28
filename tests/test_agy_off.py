"""Owner switch agy_off_until: the factory leaves Antigravity alone until then (builds, reviews, head, classifier)."""
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["FORGEWRIGHT_NO_POPUPS"] = "1"
os.environ["FORGEWRIGHT_NO_PHONE"] = "1"
import review  # noqa: E402


def stamp(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


class AgyOff(unittest.TestCase):
    def test_parse_future_past_and_bad(self):
        now = time.time()
        self.assertGreater(review.agy_off_until(now, stamp(now + 3600)), now)
        self.assertEqual(review.agy_off_until(now, stamp(now - 3600)), 0)
        self.assertEqual(review.agy_off_until(now, ""), 0)
        self.assertEqual(review.agy_off_until(now, "soon"), 0)

    def test_agy_ok_false_without_probe_and_marks_down(self):
        now = time.time()
        st = {}
        with mock.patch.object(review, "AGY_OFF_UNTIL", stamp(now + 20 * 3600)), \
             mock.patch.object(review, "probe_cached", side_effect=AssertionError("no probe while off")):
            self.assertFalse(review.agy_ok(st, now))
        self.assertGreater(st["agy_down_until"], now + 19 * 3600)

    def test_head_falls_back_to_claude(self):
        now = time.time()
        with mock.patch.object(review, "HEAD", "antigravity"), \
             mock.patch.object(review, "AGY_OFF_UNTIL", stamp(now + 3600)):
            cmd = review.head_command("p", "sonnet", [])
        self.assertNotIn("gemini", str(cmd))

    def test_classifier_skips_agy(self):
        now = time.time()
        with mock.patch.object(review, "AGY_OFF_UNTIL", stamp(now + 3600)), \
             mock.patch.object(review, "ask_agy", side_effect=AssertionError("no agy while off")), \
             mock.patch.object(review, "keyword_label", return_value={"kind": "code"}):
            self.assertEqual(review.classify_issue("t", "d", classifier="agy,keywords"), {"kind": "code"})


if __name__ == "__main__":
    unittest.main()
