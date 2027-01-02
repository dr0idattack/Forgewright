import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "supervisor", "SKILL.md")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class SupervisorSkill(unittest.TestCase):
    """skills/supervisor works on any install: it finds the lanes, and it names only files and settings that exist."""

    def setUp(self):
        self.text = read(SKILL)

    def test_frontmatter_names_the_skill(self):
        head = self.text.split("---")[1]
        self.assertIn("\nname: supervisor\n", head)
        self.assertRegex(head, r"\ndescription: Use when ")

    def test_covers_both_backends_and_finds_the_lanes(self):
        for want in ('backend = "github"', "projects/*.toml", "FACTORY_SUPERVISE_REPOS", "systemctl --user", "launchctl",
                     "supervisor.local.md"):
            self.assertIn(want, self.text)

    def test_holds_no_install_names(self):
        self.assertNotRegex(self.text, r"/(?:Users|home)/\w")
        self.assertNotRegex(self.text, r"\bcom\.\w+\.factory\b")  # a launchd label holds the install's name
        self.assertNotRegex(self.text, r"@\w+factory\b")
        self.assertNotRegex(self.text, r"\b[A-Z]{2,4}-\d+\b")  # an issue key
        self.assertNotRegex(self.text, r"[0-9a-f]{8}-[0-9a-f]{4}-")  # a tracker id

    def test_every_script_it_names_exists(self):
        names = set(re.findall(r"\b(?:[a-z_]+/)*[a-z_]+\.(?:py|sh)\b", self.text))
        self.assertTrue(names)
        for name in names:
            self.assertTrue(os.path.exists(os.path.join(ROOT, name)), name)

    def test_every_setting_it_names_is_in_the_code(self):
        code = "".join(read(p) for p in glob.glob(os.path.join(ROOT, "*.py")) + glob.glob(os.path.join(ROOT, "*", "*.py"))
                       if os.sep + "tests" + os.sep not in p)
        for name in set(re.findall(r"\bFACTORY_[A-Z_]+\b", self.text)):
            key = name[len("FACTORY_"):].lower()
            self.assertTrue(name in code or f'"{key}"' in code, name)

    def test_own_pr_runs_its_tests_before_merge(self):
        # A version bump merged by hand without tests turned a main red: a test pinned the old version.
        self.assertIn("**Your own PR", self.text)
        self.assertIn("version bump", self.text)

    def test_the_local_rules_file_is_private(self):
        self.assertIn("supervisor.local.md", read(os.path.join(ROOT, ".gitignore")).splitlines())


if __name__ == "__main__":
    unittest.main()
