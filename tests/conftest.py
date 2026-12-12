"""pytest setup for every test file: tests never put desktop popups on the owner's screen (review.desktop_notify)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "mac"), os.path.join(ROOT, "github")]  # shared, Mac-only and GitHub-only scripts

os.environ["FORGEWRIGHT_LOCAL_ENV"] = ""  # an install's factory.local.env must not change test results
os.environ["FORGEWRIGHT_NO_POPUPS"] = "1"

# ... nor phone pushes (phone_push.push), even when a test clears FORGEWRIGHT_NO_POPUPS.
os.environ["FORGEWRIGHT_NO_PHONE"] = "1"
