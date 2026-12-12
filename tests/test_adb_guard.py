"""Agents never touch a physical Android device. The linux/adb wrapper lets device actions through only for emulators.

2026-12-12: after a Mac builder launched an app on the owner's phone, the same guard came to the Linux build host,
which Mac builders reach over SSH. FACTORY_PHONE_OK=1 lets the owner's own tools through."""
import os
import subprocess
import tempfile
import unittest

ADB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "linux", "adb")
PHONE = "0A1B2C3D4E5F"
EMU = "emulator-5554"


class AdbGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        fake = os.path.join(self.tmp, "adb")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = devices ]; then echo "List of devices attached"; '
                    'for d in $FAKE_DEVICES; do printf "%s\\tdevice\\n" "$d"; done; fi\nexit 0\n')
        os.chmod(fake, 0o755)
        self.env = dict(os.environ, REAL_ADB=fake, FAKE_DEVICES=EMU)
        for k in ("FACTORY_PHONE_OK", "ANDROID_SERIAL"):
            self.env.pop(k, None)

    def adb(self, *args, **extra):
        return subprocess.run([ADB, *args], env=dict(self.env, **extra), capture_output=True, text=True)

    def test_listing_and_server_commands_pass(self):
        for args in (("devices",), ("devices", "-l"), ("version",), ("start-server",), ("kill-server",)):
            self.assertEqual(self.adb(*args, FAKE_DEVICES=PHONE).returncode, 0, args)

    def test_physical_serial_is_refused(self):
        for args in (("-s", PHONE, "install", "a.apk"), ("-s", PHONE, "shell", "am", "start", "x"),
                     ("-s", PHONE, "push", "a", "/sdcard/"), ("-d", "install", "a.apk")):
            r = self.adb(*args, FAKE_DEVICES=f"{PHONE} {EMU}")
            self.assertEqual(r.returncode, 3, args)
            self.assertIn("physical", r.stderr)

    def test_android_serial_env_is_checked(self):
        self.assertEqual(self.adb("install", "a.apk", ANDROID_SERIAL=PHONE).returncode, 3)
        self.assertEqual(self.adb("install", "a.apk", ANDROID_SERIAL=EMU, FAKE_DEVICES=f"{PHONE} {EMU}").returncode, 0)

    def test_emulator_targets_pass(self):
        both = f"{PHONE} {EMU}"
        self.assertEqual(self.adb("-s", EMU, "install", "a.apk", FAKE_DEVICES=both).returncode, 0)
        self.assertEqual(self.adb("-e", "shell", "ls", FAKE_DEVICES=both).returncode, 0)

    def test_no_target_passes_only_with_emulators_attached(self):
        self.assertEqual(self.adb("install", "a.apk").returncode, 0)
        self.assertEqual(self.adb("install", "a.apk", FAKE_DEVICES=PHONE).returncode, 3)
        self.assertEqual(self.adb("logcat", FAKE_DEVICES=f"{EMU} {PHONE}").returncode, 3)

    def test_owner_override(self):
        self.assertEqual(self.adb("-s", PHONE, "install", "a.apk", FACTORY_PHONE_OK="1").returncode, 0)


if __name__ == "__main__":
    unittest.main()
