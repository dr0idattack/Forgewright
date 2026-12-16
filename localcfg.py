"""Personal settings. An env var wins, then `factory.local.env` (KEY=VALUE lines, gitignored, next to this file)."""
import os

# FORGEWRIGHT_LOCAL_ENV names another file; empty means none (tests set it empty, so an install's settings do not
# change test results).
_FILE = os.environ.get("FORGEWRIGHT_LOCAL_ENV", os.path.join(os.path.dirname(os.path.abspath(__file__)), "factory.local.env"))


def _read():
    out = {}
    if not _FILE:
        return out
    try:
        for line in open(_FILE):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"')
    except OSError:
        pass
    return out


_LOCAL = _read()


def get(key, default=""):
    return os.environ.get(key) or _LOCAL.get(key) or default


# Install names. The defaults are the public placeholders; an install sets its own in factory.local.env.
PRIMARY = get("FACTORY_PRIMARY", "Appone")  # the primary project: it alone runs the shared jobs
APP = get("FACTORY_APP", "Appone")  # the primary app's Xcode name: APP.xcodeproj, APP/ sources, ~/.cyrus/repos/<app>
BOT = get("FACTORY_BOT_LOGIN", "examplefactory")  # the factory's tracker handle (@BOT) and branch prefix (BOT/)
NAME = get("FACTORY_NAME", "Example Factory")  # display name; also the factory's Linear user name
TITLE = get("FACTORY_TITLE", "Forgewright")  # owner-facing title of the status page and daily mail; covers every project
BOX = get("FACTORY_LOCAL_BOX", "linuxbox")  # the local-model host: model id BOX/BOX-model, reviewer and label name
TMP_PREFIXES = tuple(p for p in get("FACTORY_TMP_PREFIXES", "appone,apptwo,appfive").split(",") if p)  # agent /tmp dirs
LINEAR_WORKSPACE = get("FACTORY_LINEAR_WORKSPACE", "example")  # the Linear workspace slug in issue links
LINEAR_OWNER_KEYCHAIN = get("FACTORY_LINEAR_OWNER_KEYCHAIN", "factory-linear-owner")  # keychain item: owner's Linear key
