"""The xcodebuild wrapper runs one Xcode job at a time on this Mac, and a nested call does not wait."""
import os
import shutil
import subprocess
import time
import unittest

WRAPPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mac", "xcodebuild")


@unittest.skipUnless(shutil.which("lockf"), "the wrapper uses lockf, a macOS tool")
class XcodebuildLockTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.log = os.path.join(self.tmp, "log")
        fake = os.path.join(self.tmp, "fake-xcodebuild")
        with open(fake, "w") as f:  # records start and end times, then exits with its first argument
            f.write(f'#!/bin/sh\necho "start $(date +%s.%N 2>/dev/null || python3 -c "import time;print(time.time())")" >> {self.log}\n'
                    f'sleep 1\necho end >> {self.log}\nexit "${{1:-0}}"\n')
        os.chmod(fake, 0o755)
        self.env = dict(os.environ, REAL_XCODEBUILD=fake, XCODE_LOCK_FILE=os.path.join(self.tmp, "lock"))
        self.env.pop("XCODE_LOCK_HELD", None)

    def run_wrapper(self, *args, env=None):
        return subprocess.Popen([WRAPPER, *args], env=env or self.env)

    def test_two_runs_do_not_overlap(self):
        a, b = self.run_wrapper("0"), self.run_wrapper("0")
        a.wait(), b.wait()
        lines = open(self.log).read().split()
        self.assertEqual([w for w in lines if w in ("start", "end")], ["start", "end", "start", "end"])

    def test_exit_code_passes_through(self):
        self.assertEqual(self.run_wrapper("3").wait(), 3)

    def test_a_run_past_the_time_limit_is_stopped_and_frees_the_lock(self):
        hang = os.path.join(self.tmp, "hang")
        with open(hang, "w") as f:
            f.write("#!/bin/sh\nsleep 30\n")
        os.chmod(hang, 0o755)
        env = dict(self.env, REAL_XCODEBUILD=hang, XCODE_MAX_SECONDS="1")
        t0 = time.time()
        code = self.run_wrapper("build", env=env).wait()
        self.assertLess(time.time() - t0, 10, "a hung build must be stopped")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.run_wrapper("0").wait(), 0, "the lock is free again")

    def test_a_nested_call_does_not_wait_for_the_lock(self):
        holder = subprocess.Popen(["lockf", self.env["XCODE_LOCK_FILE"], "sleep", "5"])
        time.sleep(0.3)
        t0 = time.time()
        nested = self.run_wrapper("0", env=dict(self.env, XCODE_LOCK_HELD="1"))
        self.assertEqual(nested.wait(), 0)
        self.assertLess(time.time() - t0, 3, "a call inside a locked job must not wait")
        holder.kill()

    def test_a_call_under_a_command_that_holds_the_lock_does_not_wait(self):
        """`lockf mac-xcode.lock script` sets no XCODE_LOCK_HELD: the wrapper inside waited for its own parent."""
        script = os.path.join(self.tmp, "script.sh")
        with open(script, "w") as f:
            f.write(f'#!/bin/sh\n"{WRAPPER}" 3\n')
        os.chmod(script, 0o755)
        t0 = time.time()
        code = subprocess.run(["lockf", "-t", "5", self.env["XCODE_LOCK_FILE"], "env", "A=1", script],
                              env=dict(self.env, XCODE_LOCK_WAIT="4")).returncode
        self.assertEqual(code, 3, "the run itself must start and give its own exit code")
        self.assertLess(time.time() - t0, 3.5)

    def test_a_parent_lock_command_with_no_options_counts_too(self):
        script = os.path.join(self.tmp, "script.sh")
        with open(script, "w") as f:
            f.write(f'#!/bin/sh\n"{WRAPPER}" 3\n')
        os.chmod(script, 0o755)
        code = subprocess.run(["lockf", self.env["XCODE_LOCK_FILE"], script],
                              env=dict(self.env, XCODE_LOCK_WAIT="3")).returncode
        self.assertEqual(code, 3)

    def test_a_parent_that_only_waits_for_another_lock_does_not_count(self):
        holder = subprocess.Popen(["lockf", self.env["XCODE_LOCK_FILE"], "sleep", "2"])
        time.sleep(0.3)
        t0 = time.time()
        subprocess.run(["lockf", os.path.join(self.tmp, "other-lock"), WRAPPER, "0"], env=self.env)
        self.assertGreater(time.time() - t0, 2, "it must still wait for the Xcode lock")
        holder.wait()

    def test_priority_gate_runs_before_waiting_normal_builders(self):
        # While a priority main gate holds <lock>.prio, a normal builder holds back even when <lock> is free.
        fast = os.path.join(self.tmp, "fast")
        with open(fast, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(fast, 0o755)
        env = dict(self.env, REAL_XCODEBUILD=fast)
        prio_lock = env["XCODE_LOCK_FILE"] + ".prio"
        gate = subprocess.Popen(["lockf", prio_lock, "sleep", "1.2"])
        time.sleep(0.2)
        t0 = time.time()
        self.assertEqual(self.run_wrapper("0", env=env).wait(), 0)
        self.assertGreater(time.time() - t0, 0.8, "normal builder must wait while a priority gate holds .prio")
        gate.wait()


if __name__ == "__main__":
    unittest.main()
