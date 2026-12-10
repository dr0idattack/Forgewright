import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = ("supervise.py", "status.py", "asc.py", "iphone_install.py", "cost.py", "xcodebuild")


class MacFolder(unittest.TestCase):
    def test_mac_only_files_live_in_mac(self):
        for f in MAC:
            self.assertTrue(os.path.exists(os.path.join(ROOT, "mac", f)), f)
            self.assertFalse(os.path.exists(os.path.join(ROOT, f)), f)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "bin")))

    def test_each_mac_script_starts_from_its_own_path(self):  # launchd runs them as python3 mac/<file>
        for f in ("supervise", "status", "asc", "iphone_install", "cost"):
            code = f"import runpy; runpy.run_path({os.path.join(ROOT, 'mac', f + '.py')!r}, run_name='x')"
            r = subprocess.run([sys.executable, "-c", code], cwd="/", capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": ""})
            self.assertEqual(r.returncode, 0, f + ": " + r.stderr[-300:])

    def test_report_still_finds_status_and_cost(self):
        r = subprocess.run([sys.executable, "-c", "import report, sys; report.mac_path(); import status, cost; print('ok')"],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "ok", r.stderr[-300:])
