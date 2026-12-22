"""The swift wrapper runs one long `swift test` at a time at low priority, and never makes a run fail by waiting."""
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

WRAPPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mac", "swift")


@unittest.skipUnless(shutil.which("lockf"), "the wrapper is for the Mac")
class SwiftLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = os.path.join(self.tmp, "log")
        fake = os.path.join(self.tmp, "fake-swift")
        with open(fake, "w") as f:  # logs its nice value and arguments, runs $FAKE_SECONDS, exits with $FAKE_EXIT
            f.write(f'#!/bin/sh\necho "start $(ps -o nice= -p $$ | tr -d " ") $*" >> {self.log}\n'
                    f'sleep "${{FAKE_SECONDS:-0.5}}"\necho end >> {self.log}\nexit "${{FAKE_EXIT:-0}}"\n')
        os.chmod(fake, 0o755)
        self.lock = os.path.join(self.tmp, "lock")
        self.env = {k: v for k, v in os.environ.items() if k not in ("SWIFT_LOCK_HELD", "SIM_LOCK_PRIORITY")}
        self.env.update(REAL_SWIFT=fake, SWIFT_LOCK_FILE=self.lock)

    def start(self, *args, **env):
        return subprocess.Popen([WRAPPER, *args], env=dict(self.env, **env), stderr=subprocess.PIPE, text=True)

    def finish(self, *procs):
        out = [p.communicate(timeout=20) for p in procs]
        return [p.returncode for p in procs], "".join(e for _, e in out)

    def words(self):
        with open(self.log) as f:
            return [line.split()[0] for line in f]

    def held(self, seconds="3"):
        """A long run that holds the lock."""
        p = self.start("test", FAKE_SECONDS=seconds)
        deadline = time.time() + 5
        while not os.path.exists(self.log) and time.time() < deadline:
            time.sleep(0.05)
        self.addCleanup(self.finish, p)
        return p

    def test_two_long_runs_do_not_overlap(self):
        self.finish(self.start("test"), self.start("test", "--filter", "SolverTests"))
        self.assertEqual(self.words(), ["start", "end", "start", "end"])

    def test_a_test_run_has_low_priority_and_keeps_its_arguments_and_exit_code(self):
        codes, _ = self.finish(self.start("test", "-c", "release", "--filter", "A|B", FAKE_EXIT="3"))
        self.assertEqual(codes, [3])
        with open(self.log) as f:
            self.assertRegex(f.readline(), r"^start (19|20) test -c release --filter A\|B$")

    def test_other_commands_run_at_once_at_normal_priority(self):
        self.held()
        t0 = time.time()
        self.finish(self.start("build"))
        self.assertLess(time.time() - t0, 2.5)
        with open(self.log) as f:
            self.assertIn(f"start {os.nice(0)} build", f.read())

    def test_a_quick_filtered_run_waits_a_short_time_then_runs(self):
        self.held("4")
        t0 = time.time()
        codes, err = self.finish(self.start("test", "--filter", "ProgressTests", SWIFT_QUICK_WAIT="1"))
        self.assertEqual(codes, [0])
        self.assertLess(time.time() - t0, 3.5)
        self.assertIn("waiting", err)

    def test_a_long_run_past_its_wait_still_runs(self):
        """A wait must never look like a failed test."""
        self.held("4")
        codes, _ = self.finish(self.start("test", SWIFT_LOCK_WAIT="1", FAKE_SECONDS="0.1"))
        self.assertEqual(codes, [0])

    def test_the_factory_gate_and_a_nested_run_do_not_wait(self):
        self.held()
        for mark in ("SIM_LOCK_PRIORITY", "SWIFT_LOCK_HELD"):
            t0 = time.time()
            self.finish(self.start("test", **{mark: "1", "FAKE_SECONDS": "0.1"}))
            self.assertLess(time.time() - t0, 1.5, mark)

    def test_a_killed_run_frees_the_lock_and_leaves_no_child(self):
        p = self.held("30")
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=10)
        t0 = time.time()
        self.assertEqual(self.finish(self.start("test", FAKE_SECONDS="0.1"))[0], [0])
        self.assertLess(time.time() - t0, 3)

    def test_a_hung_run_is_stopped(self):
        t0 = time.time()
        codes, _ = self.finish(self.start("test", FAKE_SECONDS="30", SWIFT_MAX_SECONDS="1"))
        self.assertNotEqual(codes, [0])
        self.assertLess(time.time() - t0, 10)

    def test_a_quick_run_that_is_not_quick_is_stopped_sooner(self):
        """Dec 21: `--filter LevelDecodeTests` played every level for 60 min; three main gates waited for the load."""
        t0 = time.time()
        codes, err = self.finish(self.start("test", "--filter", "LevelDecodeTests", FAKE_SECONDS="30", SWIFT_QUICK_SECONDS="1"))
        self.assertEqual(codes, [124])
        self.assertLess(time.time() - t0, 10)
        self.assertIn("Solver", err)  # the builder reads why, and what to do
        codes, _ = self.finish(self.start("test", "--filter", "SolverTests", FAKE_SECONDS="2", SWIFT_QUICK_SECONDS="1"))
        self.assertEqual(codes, [0])


if __name__ == "__main__":
    unittest.main()
