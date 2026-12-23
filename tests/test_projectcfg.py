import glob
import os
import re
import subprocess
import sys
import tempfile
import unittest

import projectcfg

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the repo root


class LookupTests(unittest.TestCase):
    def test_order_env_then_local_then_file_then_default(self):
        f = {"repo": "file/repo"}
        self.assertEqual(projectcfg.lookup("repo", "d", f, {"FACTORY_REPO": "env/repo"}, {"FACTORY_REPO": "loc"}), "env/repo")
        self.assertEqual(projectcfg.lookup("repo", "d", f, {}, {"FACTORY_REPO": "loc/repo"}), "loc/repo")
        self.assertEqual(projectcfg.lookup("repo", "d", f, {}, {}), "file/repo")
        self.assertEqual(projectcfg.lookup("repo", "d", {}, {}, {}), "d")

    def test_local_file_skipped_for_env_only_settings(self):
        self.assertEqual(projectcfg.lookup("source", "d", {}, {}, {"FACTORY_SOURCE": "x"}, local=False), "d")

    def test_custom_env_name(self):
        self.assertEqual(projectcfg.lookup("owner_name", "o", {}, {"FACTORY_OWNER_NAME": "Jo"}, {}, env="FACTORY_OWNER_NAME"), "Jo")

    def test_missing_project_file_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(projectcfg.load("Nope", root=d), {})

    def test_demogame_file_parses(self):
        f = projectcfg.load("demogame")
        self.assertEqual((f["backend"], f["host"], f["repo"]), ("github", "linux", "example-owner/demogame"))


def constants(project, extra_env=None):
    """review.py's project constants in a fresh interpreter with a clean FACTORY_* env."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    env["FACTORY_PROJECT"] = project
    env.update(extra_env or {})
    code = ("import review as r, json; print(json.dumps([r.PROJECT, r.BACKEND, r.HOST, r.SOURCE, r.PRIMARY, "
            "r.MAX_ACTIVE, r.LOCK, r.WORK, r.STATE, r.MAIN_GATE_DIR, r.TARGETED_TESTS[:40]]))")
    out = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env, capture_output=True, text=True, check=True)
    import json
    return json.loads(out.stdout.strip().splitlines()[-1])


class ReviewConstantsTests(unittest.TestCase):
    def test_appone_unchanged(self):
        h = os.path.expanduser("~/.cyrus")
        self.assertEqual(constants("Appone"), [
            "Appone", "linear", "mac", f"{h}/repos/appone", True, None,
            f"{h}/factory/review.lock", f"{h}/factory/review-worktrees", f"{h}/factory/state.json",
            f"{h}/factory/main-gate", "Run the targeted tests for this issue (t"])

    def test_secondary_project_env_unchanged(self):
        c = constants("Appfive", {"FACTORY_SECONDARY": "1", "FACTORY_MAX_ACTIVE": "3", "FACTORY_SOURCE": "/src/appfive"})
        h = os.path.expanduser("~/.cyrus/factory")
        self.assertEqual(c[3:10], ["/src/appfive", False, 3, f"{h}/review-appfive.lock", f"{h}/review-worktrees",
                                   f"{h}/state-appfive.json", f"{h}/main-gate-appfive"])

    def test_demogame_from_project_file(self):
        c = constants("DemoGame".lower())
        h = os.path.expanduser("~/.forgewright/demogame")
        self.assertEqual(c[:4], ["demogame", "github", "linux", os.path.expanduser("~/.forgewright/demogame/repo")])
        self.assertEqual(c[6:9], [f"{h}/review-demogame.lock", f"{h}/review-worktrees", f"{h}/state-demogame.json"])
        self.assertTrue(c[10].startswith("Run the checks in the issue's Accepta"))


class KnownKeysTests(unittest.TestCase):
    READS = re.compile(r"""projectcfg\.(?:get|flag|path)\(\s*["']([a-z_0-9]+)["']|\bget\(\s*["']([a-z_0-9]+)["']""")
    CFG = re.compile(r"""\bcfg\.get\(\s*["']([a-z_0-9]+)["']|\bcfg\[["']([a-z_0-9]+)["']\]""")

    def read_keys(self):
        """Keys the code reads: projectcfg.get/flag/path anywhere, get() inside projectcfg, and the project-file
        dicts (cfg) in github/."""
        keys = set()
        for f in glob.glob(os.path.join(HERE, "**", "*.py"), recursive=True):
            rel = os.path.relpath(f, HERE)
            if rel.startswith(("tests" + os.sep, ".")):
                continue
            s = open(f, encoding="utf-8").read()
            for m in self.READS.finditer(s):
                if m.group(1) or rel == "projectcfg.py":
                    keys.add(m.group(1) or m.group(2))
            if rel.startswith("github" + os.sep):
                keys |= {m.group(1) or m.group(2) for m in self.CFG.finditer(s)}
        return keys

    def test_known_matches_the_keys_the_code_reads(self):
        keys = self.read_keys()
        self.assertEqual(sorted(keys - projectcfg.KNOWN), [], "add new settings to projectcfg.KNOWN")
        self.assertEqual(sorted(projectcfg.KNOWN - keys), [], "remove settings no code reads from projectcfg.KNOWN")

    def test_shipped_project_files_and_setup_docs_use_known_keys(self):
        for f in glob.glob(os.path.join(HERE, "projects", "*.toml")):
            self.assertEqual(projectcfg.unknown_keys(projectcfg.load(os.path.basename(f)[:-5])), [], f)
        for f in glob.glob(os.path.join(HERE, "projects", "*.toml.example")):
            data = projectcfg._load_toml(f) if hasattr(projectcfg, "_load_toml") else __import__("tomllib").load(open(f, "rb"))
            self.assertEqual(projectcfg.unknown_keys(data), [], f)
        doc = open(os.path.join(HERE, "docs", "setup.md"), encoding="utf-8").read()
        keys = set(re.findall(r"^#? ?([a-z_0-9]+) *= ", doc, re.M))
        self.assertTrue(keys)
        self.assertEqual(sorted(keys - projectcfg.KNOWN), [])

    def test_unknown_keys_suggests_the_closest_name(self):
        self.assertEqual(projectcfg.unknown_keys({"repo": "a/b", "lessons_holdut": 0.5, "zzz": 1}),
                         [("lessons_holdut", "lessons_holdout"), ("zzz", "")])


if __name__ == "__main__":
    unittest.main()


class NoTomllibTests(unittest.TestCase):
    """The Mac lanes run /usr/bin/python3 (3.9), which has no tomllib. A project with no file must still load."""

    def test_imports_and_loads_without_tomllib(self):
        import importlib, sys
        from unittest import mock
        with mock.patch.dict(sys.modules, {"tomllib": None}):
            sys.modules.pop("projectcfg", None)
            pc = importlib.import_module("projectcfg")
            self.assertEqual(pc.load("NoSuchProject"), {})
        sys.modules.pop("projectcfg", None)
        importlib.import_module("projectcfg")
