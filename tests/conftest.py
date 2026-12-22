"""pytest setup for every test file: tests never put desktop popups on the owner's screen (review.desktop_notify)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "mac"), os.path.join(ROOT, "github")]  # shared, Mac-only and GitHub-only scripts

for _k in [k for k in os.environ if k.startswith("FACTORY_")]:  # the shell's factory settings (supervise.py)
    del os.environ[_k]  # must not change test results either (2026-12-19: 12 prompt tests failed in the retro)
os.environ["FORGEWRIGHT_LOCAL_ENV"] = ""  # an install's factory.local.env must not change test results
os.environ["FORGEWRIGHT_NO_POPUPS"] = "1"

# ... nor phone pushes (phone_push.push), even when a test clears FORGEWRIGHT_NO_POPUPS.
os.environ["FORGEWRIGHT_NO_PHONE"] = "1"

# ... nor start a real main gate: a test that reaches review.main_gate's Popen would run the factory's real gate.sh
# (2026-12-19: the Pegforge simulator tests ran at 100%+ CPU after each suite run). Point the gate tree at a temp dir.
import tempfile  # noqa: E402
import review  # noqa: E402

_GATE = os.path.join(tempfile.mkdtemp(prefix="test-main-gate-"), "main-gate")
review.MAIN_GATE_DIR, review.MAIN_GATE_LOG, review.MAIN_GATE_DONE = _GATE, _GATE + ".log", _GATE + ".done"

# ... nor write the live review job file (review.review_or_start) or session leases.
review.REVIEW_JOB_FILE = os.path.join(tempfile.mkdtemp(prefix="test-review-job-"), "review-job.json")
review.LEASE_DIR = tempfile.mkdtemp(prefix="test-leases-")
