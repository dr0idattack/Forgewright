"""Agents never touch a physical iPhone. The xcrun and xcodebuild wrappers refuse device actions on real hardware.

2026-12-12: a builder ran `xcrun devicectl ... process launch` on the owner's unlocked phone to check audio.
Physical devices take store or beta builds only. FACTORY_PHONE_OK=1 lets the owner's own tools through."""
import os
import subprocess
import tempfile
import unittest

MAC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mac")
PHONE = "00001234-000A12345678901B"
SIM = "4DCD05E5-C36B-4254-8781-8924A2F95F28"


class PhysicalDeviceGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        fake = os.path.join(self.tmp, "fake")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(fake, 0o755)
        self.env = dict(os.environ, REAL_XCRUN=fake, REAL_XCODEBUILD=fake, XCODE_LOCK_HELD="1",
                        XCODE_LOCK_FILE=os.path.join(self.tmp, "lock"))
        self.env.pop("FACTORY_PHONE_OK", None)

    def run_tool(self, tool, *args, env=None):
        return subprocess.run([os.path.join(MAC, tool), *args], env=env or self.env, capture_output=True, text=True)

    def test_devicectl_device_actions_are_refused(self):
        for args in (("devicectl", "device", "process", "launch", "--device", PHONE, "com.x"),
                     ("devicectl", "device", "install", "app", "--device", PHONE, "a.app"),
                     ("devicectl", "device", "info", "files", "--device", PHONE)):
            r = self.run_tool("xcrun", *args)
            self.assertEqual(r.returncode, 3, args)
            self.assertIn("physical", r.stderr)

    def test_devicectl_list_and_other_tools_pass(self):
        self.assertEqual(self.run_tool("xcrun", "devicectl", "list", "devices").returncode, 0)
        self.assertEqual(self.run_tool("xcrun", "simctl", "launch", SIM, "com.x").returncode, 0)

    def test_xcodebuild_refuses_a_physical_destination(self):
        for dest in (f"id={PHONE}", "platform=iOS,name=Owner Phone", f"platform=iOS,id={PHONE}"):
            r = self.run_tool("xcodebuild", "test", "-destination", dest)
            self.assertEqual(r.returncode, 3, dest)

    def test_xcodebuild_allows_simulators_and_generic_archive(self):
        for dest in (f"id={SIM}", f"platform=iOS Simulator,id={SIM}", "generic/platform=iOS"):
            self.assertEqual(self.run_tool("xcodebuild", "build", "-destination", dest).returncode, 0, dest)

    def test_owner_override(self):
        env = dict(self.env, FACTORY_PHONE_OK="1")
        self.assertEqual(self.run_tool("xcrun", "devicectl", "device", "install", "app", "--device", PHONE, "a",
                                       env=env).returncode, 0)


class IssueFileSaysNoPhysicalDevice(unittest.TestCase):
    def test_issue_markdown_has_the_rule(self):
        import sys
        sys.path.insert(0, os.path.dirname(MAC))
        import review
        md = review.issue_markdown({"identifier": "X-1", "title": "t", "description": "d", "comments": {"nodes": []}})
        self.assertIn("Never install, launch, record or test anything on a physical device", md)
