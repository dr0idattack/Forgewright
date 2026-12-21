"""The xcrun wrapper does not touch an app on a simulator while an Xcode test runs on this Mac."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest

WRAPPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mac", "xcrun")


@unittest.skipUnless(shutil.which("lockf"), "the wrapper uses lockf, a macOS tool")
class XcrunLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ran = os.path.join(self.tmp, "ran")
        fake = os.path.join(self.tmp, "fake-xcrun")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {self.ran}\nexit 7\n')
        os.chmod(fake, 0o755)
        self.lock = os.path.join(self.tmp, "lock")
        self.env = dict(os.environ, REAL_XCRUN=fake, XCODE_LOCK_FILE=self.lock)
        for name in ("XCODE_LOCK_HELD", "XCODE_LOCK_WAIT"):
            self.env.pop(name, None)

    def hold(self, seconds):
        holder = subprocess.Popen(["lockf", self.lock, "sleep", str(seconds)])
        self.addCleanup(holder.wait)
        time.sleep(0.3)

    def call(self, *args, **env):
        t0 = time.time()
        code = subprocess.run([WRAPPER, *args], env=dict(self.env, **env), stderr=subprocess.DEVNULL).returncode
        return code, time.time() - t0

    def test_app_commands_wait_for_a_running_test(self):
        for verb in ("install", "uninstall", "launch", "terminate"):
            with self.subTest(verb):
                self.hold(1.5)
                code, took = self.call("simctl", verb, "SIM", "app")
                self.assertEqual(code, 7, "the command itself runs after the wait")
                self.assertGreater(took, 0.9)

    def test_a_wait_that_ends_refuses_the_command(self):
        """To run it anyway would stop the app under the test, which is the fault this guard prevents."""
        self.hold(3)
        code, _ = self.call("simctl", "terminate", "SIM", "app", XCODE_LOCK_WAIT="1")
        self.assertNotIn(code, (0, 7))
        self.assertFalse(os.path.exists(self.ran))

    def test_other_commands_do_not_wait(self):
        self.hold(2)
        for args in (("simctl", "list"), ("simctl", "io", "SIM", "screenshot", "a.png"), ("--find", "swift")):
            code, took = self.call(*args)
            self.assertEqual(code, 7)
            self.assertLess(took, 0.9)

    def test_a_call_inside_the_locked_job_does_not_wait(self):
        self.hold(2)
        code, took = self.call("simctl", "launch", "SIM", "app", XCODE_LOCK_HELD="1")
        self.assertEqual(code, 7)
        self.assertLess(took, 0.9)

    def test_a_call_under_a_lockf_parent_does_not_wait(self):
        script = os.path.join(self.tmp, "script.sh")
        with open(script, "w") as f:
            f.write(f'#!/bin/sh\n"{WRAPPER}" simctl launch SIM app\n')
        os.chmod(script, 0o755)
        t0 = time.time()
        code = subprocess.run(["lockf", self.lock, script], env=dict(self.env, XCODE_LOCK_WAIT="4")).returncode
        self.assertEqual(code, 7)
        self.assertLess(time.time() - t0, 3)


if __name__ == "__main__":
    unittest.main()
