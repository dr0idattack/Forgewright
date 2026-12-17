#!/usr/bin/env python3
"""Replay benchmark: rebuild past issues and grade the result with the tests their merged PR added.

The A/B holdout in review.py needs weeks of live issues to answer "did this help?". A replay answers it in a night:
each task is a merged PR that changed code and added or changed tests (the hidden tests). A builder starts from the
commit before that PR with only the issue text, then the hidden tests from the PR are put back and run. Compare a
model, a harness or the lessons file on the same tasks before the change goes live (idea: Open Factory Spec
benchmarks, which replay tasks at pinned commits).

  replay.py suite [--count 20] [--scan 150]       pick and check the tasks (no LLM): HOME/replay-suite.json
  replay.py run --lane opencode [--model M] [--lessons on|off] [--limit N] [--until HH:MM] [--tasks K1,K2]
  replay.py report                                 pass rate per configuration from HOME/replay.jsonl

Settings (projects/<project>.toml):
  replay_tests = "tools/tests/test_*.py"           which changed files are hidden tests (fnmatch globs, a list is fine)
  replay_check = "uv run pytest -q {tests}"        the grading command; {tests} is the hidden test files

A task counts only when the check passes at the merged PR and fails at the commit before it with the hidden tests
added, so a builder that does nothing scores zero. Builders run in a private clone that cannot push, with GitHub
logged out, and with their own prompt mark, so the factory never mistakes a replay for one of its lane jobs.
"""
import argparse
import datetime
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import projectcfg
import review

HOME = review.HOME
SOURCE = review.SOURCE
SUITE = os.path.join(HOME, "replay-suite.json")
RESULTS = os.path.join(HOME, "replay.jsonl")
RUNS = os.path.join(HOME, "replay-runs")
REPLAY_MARK = f"forgewright-replay:{review.PROJECT.lower()}"
CHECK_TIMEOUT = 1800
_tests = projectcfg.get("replay_tests", "", local=False)
TEST_GLOBS = [_tests] if isinstance(_tests, str) and _tests else list(_tests or [])
CHECK = projectcfg.get("replay_check", "", local=False)
SPEC_END = re.compile(r"^## (?:Local model plan|Acceptance \(run by the factory)", re.M)
CODE = (".py", ".gd", ".gdshader", ".tscn", ".tres", ".json", ".swift", ".ts", ".js", ".kt", ".rs", ".go", ".sh")


def git(*args, cwd=None, check=False, timeout=600):
    r = subprocess.run(["git", *args], cwd=cwd or SOURCE, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args[:3])}: {r.stderr.strip()[-300:]}")
    return r


def is_test(path, globs=None):
    return any(fnmatch.fnmatch(path, g) for g in (TEST_GLOBS if globs is None else globs))


def split_files(files, globs=None):
    """(hidden tests, code files) of a PR's changed files."""
    tests = [f for f in files if is_test(f, globs)]
    code = [f for f in files if f not in tests and f.endswith(CODE)]
    return tests, code


def spec_text(body):
    """The issue as the owner or planner wrote it: without the factory's added plan and acceptance results."""
    return SPEC_END.split(body or "", 1)[0].strip()


def check_command(tests, template=None):
    return (template or CHECK).replace("{tests}", " ".join(tests))


def candidates(scan):
    """Newest merged PRs that close one issue and change both code and hidden tests."""
    out = subprocess.run(["gh", "pr", "list", "--repo", review.REPO, "--state", "merged", "--limit", str(scan), "--json",
                          "number,mergeCommit,closingIssuesReferences,title"], capture_output=True, text=True, timeout=120)
    found = []
    for pr in json.loads(out.stdout or "[]"):
        issues = [i["number"] for i in pr.get("closingIssuesReferences") or []]
        ref = (pr.get("mergeCommit") or {}).get("oid")
        if len(issues) != 1 or not ref:
            continue
        base = git("rev-parse", f"{ref}^1").stdout.strip()
        if not base:
            continue
        tests, code = split_files(git("diff", "--name-only", base, ref).stdout.split())
        if tests and code:
            found.append({"key": f"{review.KEY_PREFIX}-{issues[0]}", "issue": issues[0], "pr": pr["number"],
                          "title": pr["title"], "base": base, "ref": ref, "tests": tests})
    return found


def clone_at(sha, name):
    """A private clone at sha that shares SOURCE's objects and cannot push anywhere."""
    os.makedirs(RUNS, exist_ok=True)
    tree = os.path.join(RUNS, name)
    shutil.rmtree(tree, ignore_errors=True)
    git("clone", "-q", "--shared", "--no-checkout", SOURCE, tree, check=True, timeout=1800)
    git("remote", "set-url", "--push", "origin", "replay-cannot-push", cwd=tree, check=True)
    git("checkout", "-q", "--detach", sha, cwd=tree, check=True, timeout=1800)
    return tree


def sandbox_env(tree, gh_dir):
    """The builder's environment: GitHub logged out (an empty gh config, no tokens), $PWD in the clone."""
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN")}
    env.update(PWD=tree, GH_CONFIG_DIR=gh_dir, GIT_TERMINAL_PROMPT="0")
    return env


def run_check(tree, task, template=None):
    """(passed, last lines of output) for the hidden tests in tree."""
    r = subprocess.run(["bash", "-lc", check_command(task["tests"], template)], cwd=tree, capture_output=True,
                       text=True, timeout=CHECK_TIMEOUT, env=dict(os.environ, PWD=tree))
    return r.returncode == 0, (r.stdout + r.stderr)[-1500:]


def put_back_tests(tree, task):
    """The hidden tests exactly as the merged PR left them (a test the builder changed is overwritten)."""
    for f in task["tests"]:
        if git("cat-file", "-e", f"{task['ref']}:{f}", cwd=tree).returncode == 0:
            git("checkout", task["ref"], "--", f, cwd=tree, check=True)
        elif os.path.exists(os.path.join(tree, f)):
            os.remove(os.path.join(tree, f))


def validate(task):
    """True when the check passes at the merged PR and fails before it with the hidden tests added."""
    tree = clone_at(task["ref"], f"check-{task['key']}")
    try:
        ok, _ = run_check(tree, task)
        if not ok:
            return False
        git("checkout", "-q", "--detach", task["base"], cwd=tree, check=True, timeout=1800)
        put_back_tests(tree, task)
        failed_before = not run_check(tree, task)[0]
        return failed_before
    finally:
        shutil.rmtree(tree, ignore_errors=True)


def build_suite(count, scan):
    if not (TEST_GLOBS and CHECK):
        sys.exit("set replay_tests and replay_check in the project file first")
    git("fetch", "-q", "origin", check=True)
    tasks = []
    for task in candidates(scan):
        if len(tasks) >= count:
            break
        body = subprocess.run(["gh", "issue", "view", str(task["issue"]), "--repo", review.REPO, "--json", "title,body"],
                              capture_output=True, text=True, timeout=60)
        if body.returncode:
            continue
        issue = json.loads(body.stdout)
        task["spec"] = f"Title: {issue['title']}\n\n{spec_text(issue['body'])}"
        started = time.time()
        ok = validate(task)
        print(f"{task['key']} (PR #{task['pr']}): {'kept' if ok else 'skipped'} in {time.time() - started:.0f} s", flush=True)
        if ok:
            tasks.append(task)
    suite = {"made": datetime.datetime.now().isoformat(timespec="seconds"), "check": CHECK, "tests": TEST_GLOBS,
             "tasks": tasks}
    with open(SUITE, "w") as f:
        json.dump(suite, f, indent=1)
    print(f"{len(tasks)} tasks in {SUITE}")
    return suite


def prompt(task, lessons):
    """The factory's own builder prompt (review.builder_prompt) with the replay mark, and the lessons on or off
    whatever holdout arm the key hashes to."""
    def lessons_text(roles, intro, key=""):
        return review.sim_off_note() + (review.project_lessons(roles, intro) if lessons else "")
    real, review.lessons_text = review.lessons_text, lessons_text
    try:
        text = review.builder_prompt(task["key"], task["spec"])
    finally:
        review.lessons_text = real
    return text.replace(review.LANE_MARK, REPLAY_MARK)


def config_label(lane, model, lessons):
    return f"{lane}:{model}:lessons-{'on' if lessons else 'off'}"


def done_before(label, suite_made):
    seen = set()
    if os.path.exists(RESULTS):
        for line in open(RESULTS):
            r = json.loads(line)
            if r.get("config") == label and r.get("suite") == suite_made:
                seen.add(r["task"])
    return seen


def past(until, now=None):
    """True once the clock passes HH:MM. A morning time (before noon) is the end of a night run: it counts only
    from then until noon, so a run that starts at 22:00 with --until 05:30 does not stop at once."""
    if not until:
        return False
    t = (now or datetime.datetime.now()).time()
    stop = datetime.time(*map(int, until.split(":")))
    return stop <= t < datetime.time(12) if stop < datetime.time(12) else t >= stop


def run_task(task, lane, model, lessons, label, suite_made):
    tree = clone_at(task["base"], f"run-{task['key']}")
    gh_dir = tempfile.mkdtemp(prefix="replay-gh-")
    started = time.time()
    log = os.path.join(RUNS, f"{task['key']}-{lane}.log")
    try:
        cmd = review.lane_command(lane, model, prompt(task, lessons), tree=tree)
        with open(log, "w") as out:
            built = subprocess.run(cmd, cwd=tree, stdout=out, stderr=subprocess.STDOUT, env=sandbox_env(tree, gh_dir))
        changed = bool(git("status", "--porcelain", cwd=tree).stdout.strip()) or \
            git("rev-parse", "HEAD", cwd=tree).stdout.strip() != task["base"]
        put_back_tests(tree, task)
        passed, tail = run_check(tree, task)
        row = {"ts": time.time(), "suite": suite_made, "config": label, "task": task["key"], "pr": task["pr"],
               "passed": passed, "changed": changed, "exit": built.returncode, "secs": round(time.time() - started),
               "tail": tail[-400:]}
    finally:
        shutil.rmtree(tree, ignore_errors=True)
        shutil.rmtree(gh_dir, ignore_errors=True)
    with open(RESULTS, "a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def run(lane, model, lessons, limit, until, only, again=False):
    suite = json.load(open(SUITE))
    model = model or review.GITHUB_LANES[lane]["model"]
    label = config_label(lane, model, lessons)
    skip = set() if again else done_before(label, suite["made"])
    todo = [t for t in suite["tasks"] if t["key"] not in skip and (not only or t["key"] in only)][:limit or None]
    git("fetch", "-q", "origin")
    for task in todo:
        if past(until):
            print(f"stopped at {until}: {len(todo) - todo.index(task)} tasks left", flush=True)
            break
        row = run_task(task, lane, model, lessons, label, suite["made"])
        print(f"{task['key']}: {'PASS' if row['passed'] else 'fail'} ({row['secs']} s, changed={row['changed']})", flush=True)


def summary(rows):
    """{config: (passed, run)} for the newest suite in rows, the latest run of each task only."""
    if not rows:
        return {}
    suite = max(r["suite"] for r in rows)
    latest = {}
    for r in rows:
        if r["suite"] == suite:
            latest[(r["config"], r["task"])] = r["passed"]
    out = {}
    for (config, _), passed in latest.items():
        p, n = out.get(config, (0, 0))
        out[config] = (p + bool(passed), n + 1)
    return out


def report():
    rows = [json.loads(line) for line in open(RESULTS)] if os.path.exists(RESULTS) else []
    for config, (p, n) in sorted(summary(rows).items()):
        print(f"{config}: {p}/{n} passed ({100 * p // max(n, 1)}%)")
    if not rows:
        print("no replay runs yet")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("suite")
    s.add_argument("--count", type=int, default=20)
    s.add_argument("--scan", type=int, default=150)
    r = sub.add_parser("run")
    r.add_argument("--lane", default="opencode", choices=sorted(review.GITHUB_LANES))
    r.add_argument("--model", default="")
    r.add_argument("--lessons", default="on", choices=("on", "off"))
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--until", default="", help="HH:MM: start no task after this time")
    r.add_argument("--tasks", default="", help="comma-separated keys")
    r.add_argument("--again", action="store_true", help="run tasks this configuration already ran")
    sub.add_parser("report")
    a = ap.parse_args(argv)
    if review.BACKEND != "github":
        sys.exit("replay runs GitHub projects only (the builder prompt and lanes are the GitHub ones)")
    if a.cmd == "suite":
        build_suite(a.count, a.scan)
    elif a.cmd == "run":
        run(a.lane, a.model, a.lessons == "on", a.limit, a.until, set(filter(None, a.tasks.split(","))), a.again)
    else:
        report()


if __name__ == "__main__":
    main()
