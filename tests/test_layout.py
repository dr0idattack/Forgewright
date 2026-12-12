import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = ("supervise.py", "status.py", "asc.py", "iphone_install.py", "cost.py", "xcodebuild")


GITHUB = ("supervise_gh.py", "ghstatus.py", "ghdash.py")


class MacFolder(unittest.TestCase):
    def test_mac_only_files_live_in_mac(self):
        for f in MAC:
            self.assertTrue(os.path.exists(os.path.join(ROOT, "mac", f)), f)
            self.assertFalse(os.path.exists(os.path.join(ROOT, f)), f)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "bin")))

    def test_each_mac_script_starts_from_its_own_path(self):  # launchd runs them as python3 mac/<file>
        for f in ("supervise", "status", "asc", "iphone_install", "cost"):
            path = os.path.join(ROOT, "mac", f + ".py")  # like `python3 mac/<file>`: its own folder is on the path
            code = f"import runpy, sys; sys.path.insert(0, {os.path.dirname(path)!r}); runpy.run_path({path!r}, run_name='x')"
            r = subprocess.run([sys.executable, "-c", code], cwd="/", capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": ""})
            self.assertEqual(r.returncode, 0, f + ": " + r.stderr[-300:])

    def test_supervise_reads_factory_root_not_mac(self):  # review.log and state*.json stay in the factory root
        import runpy
        g = runpy.run_path(os.path.join(ROOT, "mac", "supervise.py"), run_name="x")
        self.assertEqual(g["HERE"], ROOT)

    def test_report_still_finds_status_and_cost(self):
        r = subprocess.run([sys.executable, "-c", "import report, sys; report.mac_path(); import status, cost; print('ok')"],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "ok", r.stderr[-300:])


class GithubFolder(unittest.TestCase):
    def test_github_only_files_live_in_github(self):
        for f in GITHUB:
            self.assertTrue(os.path.exists(os.path.join(ROOT, "github", f)), f)
            self.assertFalse(os.path.exists(os.path.join(ROOT, f)), f)
        self.assertTrue(os.path.exists(os.path.join(ROOT, "gh_issues.py")))  # shared: review.py imports it

    def test_each_github_script_starts_from_its_own_path(self):  # systemd runs them as python3 github/<file>
        for f in ("supervise_gh", "ghstatus", "ghdash"):
            path = os.path.join(ROOT, "github", f + ".py")  # like `python3 github/<file>`: its own folder is on the path
            code = f"import runpy, sys; sys.path.insert(0, {os.path.dirname(path)!r}); runpy.run_path({path!r}, run_name='x')"
            r = subprocess.run([sys.executable, "-c", code], cwd="/", capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": ""})
            self.assertEqual(r.returncode, 0, f + ": " + r.stderr[-300:])

    def test_ghstatus_reads_the_project_files_in_the_root(self):
        import ghstatus
        self.assertEqual(ghstatus.HERE, ROOT)
        self.assertTrue(os.path.exists(os.path.join(ghstatus.HERE, "projects")))

    def test_ghdash_finds_the_logo(self):
        import ghdash
        self.assertTrue(os.path.exists(ghdash.LOGO))

    def test_systemd_units_start_the_github_scripts(self):
        for unit, script in (("forgewright-supervise@.service", "github/supervise_gh.py"),
                             ("forgewright-dash.service", "github/ghdash.py")):
            self.assertIn(f"/factory/{script}", open(os.path.join(ROOT, "systemd", unit)).read(), unit)


class DocLinks(unittest.TestCase):
    def test_every_named_doc_exists(self):
        import re
        files = subprocess.run(["git", "ls-files", "*.py", "*.md", "*.sh"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        ours = {os.path.basename(d) for d in subprocess.run(["git", "ls-files", "docs"], cwd=ROOT, capture_output=True,
                                                             text=True).stdout.split() if d.endswith(".md")}
        missing = set()
        for f in files:
            for doc in re.findall(r"docs/[\w./-]+\.md", open(os.path.join(ROOT, f)).read()):
                # only this repo's own docs; other names are paths in a product repo (lessons, task templates)
                if os.path.basename(doc) in ours and not os.path.exists(os.path.join(ROOT, doc)):
                    missing.add(f"{f}: {doc}")
        self.assertEqual(sorted(missing), [])

    def test_plans_are_archived(self):
        for f in ("backends-plan.md", "introspection-plan.md"):
            self.assertTrue(os.path.exists(os.path.join(ROOT, "docs", "archive", f)), f)
