import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = ("import localcfg, review, pr_lint; "
        "print(localcfg.PRIMARY, localcfg.APP, review.AT, review.FACTORY_USER, review.SOURCE, review.LOCAL_PREFIXES[0], "
        "pr_lint.TRACKED_XCODEPROJ, review.TIERS['opencode']['easy'] if 'opencode' in review.TIERS else '', "
        "review.is_agent_tmp('shop-x'), review.UI_FILE.pattern[:5])")


class InstallNames(unittest.TestCase):
    """An install names its own projects, bot and local box in factory.local.env or env; the code holds no names."""

    def run_with(self, env):
        r = subprocess.run([sys.executable, "-c", CODE], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "HOME": os.environ.get("HOME", ""), **env})
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        return r.stdout.split()

    def test_defaults_are_the_placeholders(self):
        out = self.run_with({})
        self.assertEqual(out[:3], ["Appone", "Appone", "@examplefactory"])

    def test_env_sets_every_name(self):
        out = self.run_with({"FACTORY_PRIMARY": "Shop", "FACTORY_APP": "ShopApp", "FACTORY_BOT_LOGIN": "shopbot",
                             "FACTORY_NAME": "ShopFactory", "FACTORY_LOCAL_BOX": "gpubox", "FACTORY_TMP_PREFIXES": "shop",
                             "FACTORY_PROJECT": "Shop"})
        self.assertEqual(out[0:4], ["Shop", "ShopApp", "@shopbot", "ShopFactory"])
        self.assertTrue(out[4].endswith("/.cyrus/repos/shopapp"), out[4])
        self.assertEqual(out[5], "gpubox/")
        self.assertEqual(out[6], "ShopApp.xcodeproj/")
        self.assertIn("True", out)  # shop-x is an agent tmp dir
        self.assertEqual(out[-1], "^Shop")


class LocalEnvFile(unittest.TestCase):
    """FORGEWRIGHT_LOCAL_ENV names the settings file; empty means none. Tests set it empty (conftest), so an
    install's real factory.local.env does not change test results (2026-12-12: 41 tests failed on a real install)."""

    def test_file_is_read_from_the_named_path(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write("FACTORY_PRIMARY=Shop\n")
        out = InstallNames.run_with(self, {"FORGEWRIGHT_LOCAL_ENV": f.name})
        os.unlink(f.name)
        self.assertEqual(out[0], "Shop")

    def test_tests_ignore_the_install_file(self):
        self.assertEqual(os.environ.get("FORGEWRIGHT_LOCAL_ENV"), "")
