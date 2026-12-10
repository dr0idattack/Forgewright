import unittest
from iphone_install import should_install, reachable_line

H = 3600

class PhoneTests(unittest.TestCase):
    def test_no_change_no_install(self):
        self.assertFalse(should_install("abc", "abc", merges=0, age=48 * H))

    def test_one_merge_installs_now(self):
        self.assertTrue(should_install("abc", "def", merges=1, age=1 * H))

    def test_any_change_installs_once_a_day(self):
        self.assertTrue(should_install("abc", "def", merges=1, age=24 * H))

    def test_first_install(self):
        self.assertTrue(should_install(None, "def", merges=0, age=0))

class ReachTests(unittest.TestCase):
    def test_unavailable_is_not_reachable(self):
        self.assertFalse(reachable_line("TestPhone  00008160  unavailable  iPhone 18 Pro Max  physical"))

    def test_available_is_reachable(self):
        self.assertTrue(reachable_line("TestPhone  00008160  available (paired)  iPhone"))
        self.assertTrue(reachable_line("TestPhone  00008160  connected  iPhone"))

if __name__ == "__main__":
    unittest.main()
