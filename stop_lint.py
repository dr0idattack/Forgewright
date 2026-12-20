#!/usr/bin/env python3
"""Claude Code Stop hook: a factory builder with a ready PR cannot finish while pr_lint.py has findings.

Installed once in ~/.claude/settings.json; it does nothing outside the factory worktrees. Exit 2 sends the builder
back with the findings. Exit 1 shows a message and lets it stop: the check could not run, or it was sent back
MAX_BACK times already. The review runs the same check again, so nothing is lost then."""
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import localcfg  # noqa: E402

REPOS = localcfg.get("FACTORY_REPORT_REPOS")  # the lanes; another repo has no PR rules
TREE = re.compile(r"/\.cyrus/worktrees/[^/]+")
LINT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pr_lint.py")
STATE = tempfile.gettempdir()
MAX_BACK = 3


def say(text, code):
    print(text, file=sys.stderr)
    return code


def main(stdin=sys.stdin):
    hook = json.load(stdin)
    m = TREE.search(hook.get("cwd") or "")
    if not m:
        return 0
    tree = hook["cwd"][:m.end()]

    def run(*cmd):
        return subprocess.run(cmd, cwd=tree, capture_output=True, text=True,
                              env={**os.environ, "FACTORY_TARGETED_TESTS": "`<targeted tests of this repo>`"})
    r = run("gh", "pr", "view", "--json", "number,url,isDraft,state,headRefOid")
    if r.returncode:
        if "no pull requests found" in r.stderr:
            return 0
        return say(f"stop_lint could not run: {r.stderr.strip()[:300]}", 1)
    pr = json.loads(r.stdout)
    if pr["state"] != "OPEN" or pr["isDraft"]:
        return 0
    repo = "/".join(pr["url"].split("/")[3:5])
    if repo not in REPOS.split(","):
        return 0
    r = run(sys.executable, LINT, "--pr", str(pr["number"]), "--repo", repo)
    if r.returncode and not r.stdout.startswith("- "):
        return say(f"stop_lint could not run: {r.stderr.strip()[-300:]}", 1)
    found = r.stdout.strip() if r.returncode else ""
    if run("git", "rev-parse", "HEAD").stdout.strip() != pr["headRefOid"]:
        found = f"- Your local HEAD is not the PR head {pr['headRefOid'][:8]}. Push your commits, or pull.\n{found}".strip()
    if not found:
        return 0
    path = os.path.join(STATE, f"stop-lint-{os.path.basename(hook.get('session_id') or 'none')}")
    back = os.path.getsize(path) if os.path.exists(path) else 0
    if back >= MAX_BACK:
        return say(f"stop_lint: sent back {back} times; the review judges the rest:\n{found}", 1)
    with open(path, "a") as fh:
        fh.write(".")
    return say(f"The PR check fails, so the review would fail too. Fix these on PR #{pr['number']}, then finish:\n{found}", 2)


if __name__ == "__main__":
    sys.exit(main())
