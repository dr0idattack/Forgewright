"""Per-project settings from `projects/<project>.toml` (docs/archive/backends-plan.md, step 1).

`FACTORY_PROJECT` picks the project (default "Appone"). A setting is looked up in order:
  1. the env var (FACTORY_<KEY>, or the name given),
  2. `factory.local.env` (only for settings that read it today, `local=True`),
  3. the project file,
  4. the default (today's value).
A project with no file behaves exactly as before.
"""
import glob
import os
import shutil
try:
    import tomllib  # Python 3.11+; the Mac lanes run /usr/bin/python3 (3.9) with no project files
except ImportError:
    tomllib = None

import localcfg

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.environ.get("FACTORY_PROJECT", localcfg.PRIMARY)


def project_file(project, root=HERE):
    return os.path.join(root, "projects", project.lower() + ".toml")


def load(project, root=HERE):
    path = project_file(project, root)
    if not os.path.exists(path):
        return {}
    with open(path, "rb") as f:
        return tomllib.load(f)


def lookup(key, default, file_values, environ, local_values, env=None, local=True):
    """Pure lookup, see the module docstring."""
    name = env or "FACTORY_" + key.upper()
    if environ.get(name):
        return environ[name]
    if local and local_values.get(name):
        return local_values[name]
    if key in file_values:
        return file_values[key]
    return default


FILE = load(PROJECT)


def get(key, default="", env=None, local=True):
    return lookup(key, default, FILE, os.environ, localcfg._LOCAL, env, local)


def flag(key, env=None):
    """A boolean setting: a non-empty env var or `true` in the file."""
    v = get(key, False, env, local=False)
    return v if isinstance(v, bool) else bool(v)


def path(key, default, env=None):
    return os.path.expanduser(str(get(key, default, env, local=False)))


def find_claude(default="~/.local/bin/claude"):
    """The Claude Code CLI: `claude_bin` setting, `default` if it exists, `claude` on PATH, else the newest
    copy bundled with the Claude desktop app on Linux (~/.config/Claude/claude-code/<version>/<hash>/claude)."""
    set_ = get("claude_bin", "", local=False)
    if set_:
        return os.path.expanduser(set_)
    default = os.path.expanduser(default)
    if os.path.exists(default):
        return default
    if p := shutil.which("claude"):
        return p
    found = glob.glob(os.path.expanduser("~/.config/Claude/claude-code/*/*/claude"))

    def ver(p):
        try:
            return tuple(int(x) for x in p.split(os.sep)[-3].split("."))
        except ValueError:
            return (0,)
    return max(found, key=ver) if found else default
