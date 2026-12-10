"""pytest setup for every test file: tests never put desktop popups on the owner's screen (review.desktop_notify)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the factory scripts

os.environ["FORGEWRIGHT_NO_POPUPS"] = "1"

# ... nor phone pushes (phone_push.push), even when a test clears FORGEWRIGHT_NO_POPUPS.
os.environ["FORGEWRIGHT_NO_PHONE"] = "1"
