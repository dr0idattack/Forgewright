"""pytest setup for every test file: tests never put desktop popups on the owner's screen (review.desktop_notify)."""
import os

os.environ["GRAYFACTORY_NO_POPUPS"] = "1"

# ... nor phone pushes (phone_push.push), even when a test clears GRAYFACTORY_NO_POPUPS.
os.environ["GRAYFACTORY_NO_PHONE"] = "1"
