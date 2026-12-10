"""Personal settings. An env var wins, then `factory.local.env` (KEY=VALUE lines, gitignored, next to this file)."""
import os

_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "factory.local.env")


def _read():
    out = {}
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
