#!/usr/bin/env python3
"""Install origin/main on the owner's iPhone when enough has changed. launchd runs it every hour.
Installs when main moved and either MERGES_NOW PRs merged since the last install or a day has passed.
The phone must be reachable (same Wi-Fi or USB); if not, the next hour tries again.
`--force` installs now. State: ~/.cyrus/factory/phone.json. Log: phone.log."""
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the shared scripts in the repo root
import localcfg  # noqa: E402
from localcfg import get  # noqa: E402

SOURCE = os.path.expanduser(f"~/.cyrus/repos/{localcfg.APP.lower()}")
STATE = os.path.expanduser("~/.cyrus/factory/phone.json")
BUILD = os.path.expanduser("~/.cyrus/factory/phone-build")
DEVICE = get("FACTORY_PHONE_DEVICE")
BUNDLE = get("FACTORY_BUNDLE_ID")
MERGES_NOW = 1
DAY = 24 * 3600


def should_install(last_sha, head_sha, merges, age):
    if last_sha is None:
        return True
    if last_sha == head_sha:
        return False
    return merges >= MERGES_NOW or age >= DAY


def sh(*args, cwd=None, timeout=1800):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def load():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def phone_reachable():
    r = sh("xcrun", "devicectl", "list", "devices", timeout=60)
    return reachable_line(next((l for l in r.stdout.splitlines() if DEVICE in l), ""))


def reachable_line(line):
    words = line.split()
    return "available" in words or "connected" in words


def install(sha):
    tree = tempfile.mkdtemp(prefix="phone-", dir=os.path.dirname(STATE))
    sh("git", "worktree", "add", "--detach", tree, sha, cwd=SOURCE)
    try:
        sh("xcodegen", "generate", "-q", cwd=tree)
        r = sh("xcodebuild", "-quiet", "-project", f"{localcfg.APP}.xcodeproj", "-scheme", localcfg.APP,
               "-configuration", "Debug", "-destination", f"id={DEVICE}", "-derivedDataPath", BUILD,
               "-allowProvisioningUpdates", "build", cwd=tree, timeout=1800)
        if r.returncode:
            return f"build failed: {(r.stdout + r.stderr)[-400:]}"
    finally:
        sh("git", "worktree", "remove", "--force", tree, cwd=SOURCE)
    app = os.path.join(BUILD, f"Build/Products/Debug-iphoneos/{localcfg.APP}.app")
    for _ in range(3):  # the phone sometimes answers "Busy" once
        r = sh("xcrun", "devicectl", "device", "install", "app", "--device", DEVICE, app, timeout=600)
        if r.returncode == 0:
            return None
        time.sleep(10)
    return f"install failed: {r.stderr[-400:]}"


def main(force=False):
    sh("git", "fetch", "-q", "origin", cwd=SOURCE)
    head = sh("git", "rev-parse", "origin/main", cwd=SOURCE).stdout.strip()
    st = load()
    last = st.get("sha")
    merges = int(sh("git", "rev-list", "--count", "--first-parent", f"{last}..{head}", cwd=SOURCE).stdout.strip() or 0) \
        if last else 0
    if not force and not should_install(last, head, merges, time.time() - st.get("at", 0)):
        return
    if not phone_reachable():
        print(f"{time.ctime()}: phone not reachable; {merges} new commits wait")
        return
    err = install(head)
    if err:
        print(f"{time.ctime()}: {err}")
        return
    json.dump({"sha": head, "at": time.time(), "commits": merges}, open(STATE, "w"))
    print(f"{time.ctime()}: installed {head[:7]} ({merges} new commits on main)")


if __name__ == "__main__":
    main(force="--force" in sys.argv)
