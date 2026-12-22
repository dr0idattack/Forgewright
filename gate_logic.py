"""Pure decision logic for main-gate coalescing, post-gate TestFlight triggers, and pre-build planning."""
import re

GATE_COALESCE_WINDOW = 300  # seconds: if a newer merge lands within 5 min of gate start, restart on the newer main
TESTFLIGHT_COOLDOWN = 4 * 3600
HAS_FILE_HINT = re.compile(r"\b[\w-]+/[\w./-]+\.[A-Za-z0-9]{1,6}\b")
HAS_ACCEPTANCE = re.compile(r"^##\s+Acceptance\b", re.I | re.M)


def gate_superseded(gate, head_sha, now, main_red=False, window=GATE_COALESCE_WINDOW):
    """True when a running main gate should stop so a newer origin/main can gate instead."""
    if not gate or not head_sha or head_sha == gate.get("sha"):
        return False
    if main_red:
        return True
    started = gate.get("started") or 0
    return started > 0 and (now - started) < window


def testflight_due(st, sha, changed_paths, now, cmd="", cooldown=TESTFLIGHT_COOLDOWN):
    """True when a lane is configured for post-gate TestFlight uploads, sha is new, cooldown elapsed, and app files changed."""
    if not cmd or not sha or sha == st.get("testflight_sha"):
        return False
    if now - float(st.get("testflight_at", 0)) < cooldown:
        return False
    return any(not (p.startswith(("docs/", ".factory/")) or p.endswith(".md")) for p in (changed_paths or ()))


def needs_prebuild_plan(desc, difficulty, model, enabled=False, is_local=False, plan_mark=""):
    """True when dispatch should attach a step plan before starting a builder: always for local models, and
    optionally (prebuild_plan=1) for under-specified medium/hard Linear tickets lacking file hints or Acceptance."""
    desc = desc or ""
    if plan_mark and plan_mark in desc:
        return False
    if is_local:
        return True
    if not enabled or difficulty not in ("medium", "hard"):
        return False
    return not (HAS_FILE_HINT.search(desc) and HAS_ACCEPTANCE.search(desc))
