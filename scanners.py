"""Free, deterministic scanners run on a PR's changed files before the LLM review.

gitleaks findings block the PR (a secret in the diff). Findings from the other tools on changed lines go to the
reviewer as notes, so it confirms them instead of searching for them. Owner OK 2026-11-28: warn-only except gitleaks.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import tempfile

BREW = "/opt/homebrew/bin"
# Where the tools live: Homebrew on the Mac, `uv tool install` and release binaries in ~/.local/bin on Linux.
TOOL_DIRS = (BREW, os.path.expanduser("~/.local/bin"), "/usr/local/bin", "/usr/bin")
TIMEOUT = 180
BY_EXT = {"swiftlint": (".swift",), "detekt": (".kt", ".kts"), "ruff": (".py",), "shellcheck": (".sh",),
          "gdlint": (".gd",)}  # gdlint: GDScript (gdtoolkit), for Godot projects
SEMGREP_EXT = (".swift", ".kt", ".kts", ".py", ".sh", ".js", ".ts")
DEP_FILES = ("Package.resolved", "libs.versions.toml", "build.gradle", "build.gradle.kts", "requirements.txt",
             "package-lock.json", "Podfile.lock")
SECRET_TEXT = "a secret is in the diff. Remove it and rotate it."


def changed_lines(diff):
    """{path: {new line numbers}} for added or changed lines in a unified diff."""
    out, path = {}, None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = None if line[4:] == "/dev/null" else line[4:].removeprefix("b/")
        elif line.startswith("@@") and path:
            m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
            if m:
                start, count = int(m.group(1)), int(m.group(2) or 1)
                if count:
                    out.setdefault(path, set()).update(range(start, start + count))
    return out


def tools_for(names):
    """{tool: [files]} for the changed files; gitleaks runs on the commits, so it is not listed here."""
    tools = {}
    for tool, exts in BY_EXT.items():
        files = [n for n in names if n.endswith(exts)]
        if files:
            tools[tool] = files
    files = [n for n in names if n.endswith(SEMGREP_EXT)]
    if files:
        tools["semgrep"] = files
    files = [n for n in names if os.path.basename(n) in DEP_FILES]
    if files:
        tools["osv-scanner"] = files
    return tools


def find_tool(tool):
    """Full path of a scanner, or None when it is not installed on this host."""
    return shutil.which(tool, path=os.pathsep.join(TOOL_DIRS))


def missing_tools(names):
    """Scanners this PR needs that are not installed. 2026-12-07: on linuxbox every scanner was missing and
    scan() skipped them all without a word, so Demo Game reviews ran with none for days."""
    return sorted(t for t in ["gitleaks", *tools_for(names)] if not find_tool(t))


GDLINT_LINE = re.compile(r"^(.+?):(\d+): Error: (.+?)(?: \(([\w-]+)\))?$")


def _rel(path, tree):
    path = path.removeprefix("file://")
    # Tools print the resolved path (macOS /var is /private/var), so resolve both sides.
    return os.path.relpath(os.path.realpath(path), os.path.realpath(tree)) if os.path.isabs(path) else path


def _keep(rows, lines):
    return [f"{p}:{n} {text}" for p, n, text in rows if n in lines.get(p, ())]


def parse(tool, out, tree, lines):
    """Findings as 'path:line tool rule: message' strings, only on changed lines (osv and gitleaks: all)."""
    if tool == "gdlint":  # plain text: "path:line: Error: message (rule)"
        rows = [(_rel(m.group(1), tree), int(m.group(2)), f"gdlint {m.group(4) or 'error'}: {m.group(3)}")
                for m in map(GDLINT_LINE.match, (out or "").splitlines()) if m]
        return _keep(rows, lines)
    try:
        data = json.loads(out)
    except (ValueError, TypeError):
        return []
    try:
        if tool == "gitleaks":
            return [f"{r['File']}:{r['StartLine']} gitleaks {r['RuleID']}: {SECRET_TEXT}" for r in data or []]
        if tool == "swiftlint":
            return _keep([(_rel(r["file"], tree), r["line"], f"swiftlint {r['rule_id']}: {r['reason']}") for r in data], lines)
        if tool == "ruff":
            return _keep([(_rel(r["filename"], tree), r["location"]["row"], f"ruff {r['code']}: {r['message']}")
                          for r in data], lines)
        if tool == "shellcheck":
            return _keep([(_rel(r["file"], tree), r["line"], f"shellcheck SC{r['code']}: {r['message']}")
                          for r in data["comments"]], lines)
        if tool == "semgrep":
            return _keep([(_rel(r["path"], tree), r["start"]["line"], f"semgrep {r['check_id']}: {r['extra']['message']}")
                          for r in data["results"]], lines)
        if tool == "detekt":
            rows = []
            for run in data["runs"]:
                for r in run.get("results", []):
                    loc = r["locations"][0]["physicalLocation"]
                    rows.append((_rel(loc["artifactLocation"]["uri"], tree), loc["region"]["startLine"],
                                 f"detekt {r['ruleId']}: {r['message']['text']}"))
            return _keep(rows, lines)
        if tool == "osv-scanner":
            return [f"{_rel(res['source']['path'], tree)}: {p['package']['name']} {p['package']['version']} "
                    f"{v['id']}: {v.get('summary', '')}".rstrip()
                    for res in data.get("results", []) for p in res.get("packages", []) for v in p.get("vulnerabilities", [])]
    except (KeyError, TypeError, IndexError):
        return []
    return []


def run_tool(tool, files, tree):
    """The tool's JSON output text ('' when it is missing, times out or fails to start)."""
    exe = find_tool(tool)
    if not exe:
        return ""
    report = None
    if tool == "gitleaks":
        cmd = [exe, "git", "--log-opts=origin/main..HEAD", "--no-banner", "--report-format", "json",
               "--report-path", "-", "--exit-code", "0", "."]
    elif tool == "swiftlint":
        cmd = [exe, "lint", "--reporter", "json", "--quiet", "--no-cache", *files]
    elif tool == "ruff":
        cmd = [exe, "check", "--output-format", "json", "--exit-zero", *files]
    elif tool == "shellcheck":
        cmd = [exe, "-f", "json1", *files]
    elif tool == "gdlint":
        cmd = [exe, *files]
    elif tool == "semgrep":
        cmd = [exe, "scan", "--config", "p/default", "--json", "--quiet", "--metrics", "off", *files]
    elif tool == "detekt":
        report = tempfile.NamedTemporaryFile(suffix=".sarif", delete=False).name
        cmd = [exe, "--input", ",".join(files), "--report", f"sarif:{report}"]
    elif tool == "osv-scanner":
        cmd = [exe, "scan", "source", "--format", "json", *[a for f in files for a in ("-L", f)]]
    else:
        return ""
    try:
        r = subprocess.run(cmd, cwd=tree, capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None if tool == "gitleaks" else ""
    if tool == "gitleaks" and r.returncode != 0:
        return None
    if report:
        try:
            with open(report) as fh:
                return fh.read()
        except OSError:
            return ""
        finally:
            if os.path.exists(report):
                os.unlink(report)
    return (r.stdout or "") + (r.stderr or "") if tool == "gdlint" else r.stdout


TEST_PATH = re.compile(r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.(?:py|gd)|[^/]+Tests?\.swift|[^/]+Tests?\.kt)$")
ASSERT_RE = re.compile(r"\bassert\b|printerr\s*\(\s*[\"']FAIL:|XCTAssert|self\.assert\w+\(")
CONST_NUM_RE = re.compile(r"^\s*(?:const\s+|var\s+|let\s+|val\s+)?([A-Z][A-Z0-9_]{2,})(?:\s*:\s*\w+)?\s*=\s*(-?\d+(?:\.\d+)?)")


def diff_guard_notes(diff):
    """Deterministic reviewer hints when a diff loosens numeric constants or removes assertions in test files."""
    path, old_path, removed_assert, added_assert = "", "", {}, {}
    removed_const, added_const = {}, {}
    for line in (diff or "").splitlines():
        if line.startswith("--- "):
            old_path = "" if line[4:] == "/dev/null" else line[4:].removeprefix("a/")
        elif line.startswith("+++ "):
            path = old_path if line[4:] == "/dev/null" else line[4:].removeprefix("b/")
        elif not TEST_PATH.search(path):
            continue
        elif line.startswith("-") and not line.startswith("---"):
            body = line[1:]
            if ASSERT_RE.search(body):
                removed_assert[path] = removed_assert.get(path, 0) + 1
            if m := CONST_NUM_RE.match(body):
                removed_const[(path, m.group(1))] = m.group(2)
        elif line.startswith("+") and not line.startswith("+++"):
            body = line[1:]
            if ASSERT_RE.search(body):
                added_assert[path] = added_assert.get(path, 0) + 1
            if m := CONST_NUM_RE.match(body):
                added_const[(path, m.group(1))] = m.group(2)
    hints = []
    for (p, name), old_val in sorted(removed_const.items()):
        new_val = added_const.get((p, name))
        if new_val is not None and new_val != old_val:
            hints.append(f"{p}: test threshold `{name}` changed ({old_val} -> {new_val}); confirm this is not loosening a check.")
    for p, n_rem in sorted(removed_assert.items()):
        n_add = added_assert.get(p, 0)
        if n_rem > n_add:
            hints.append(f"{p}: net removed {n_rem - n_add} test assertion(s); confirm coverage was not weakened.")
    return hints


def _split_gitleaks(out, tree):
    """Split gitleaks JSON findings into (head_blocks, history_warns).
    When tree exists on disk and a finding's secret is already absent from the file at HEAD,
    treat it as a history-only warning instead of blocking a squash-merged PR forever."""
    try:
        data = json.loads(out)
    except (ValueError, TypeError):
        return [], []
    blocks, warns = [], []
    tree_exists = bool(tree) and os.path.isdir(tree)
    for r in data or []:
        try:
            rel, line, rule = r["File"], r["StartLine"], r["RuleID"]
        except (KeyError, TypeError):
            continue
        secret = r.get("Secret") or ""
        if tree_exists and secret:
            full = os.path.join(tree, rel)
            try:
                in_head = os.path.isfile(full) and secret in open(full, errors="ignore").read()
            except OSError:
                in_head = True
            if not in_head:
                commit = (r.get("Commit") or "")[:8]
                warns.append(f"{rel}:{line} gitleaks {rule} (history-only in {commit or 'earlier commit'}, already removed at HEAD; squash-merge drops it)")
                continue
        blocks.append(f"{rel}:{line} gitleaks {rule}: {SECRET_TEXT}")
    return blocks, warns


def scan(tree, names, diff):
    """{'block': [...], 'warn': [...]} for a PR worktree. names: changed files that still exist (no deletions)."""
    lines = changed_lines(diff)
    tool_map = tools_for(names)
    tasks = [("gitleaks", [])] + list(tool_map.items())
    if len(tasks) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(tasks))) as pool:
            futs = [(t, pool.submit(run_tool, t, f, tree)) for t, f in tasks]
            outputs = {t: fut.result() for t, fut in futs}
    else:
        outputs = {t: run_tool(t, f, tree) for t, f in tasks}
    gl_out = outputs.get("gitleaks")
    if gl_out is None:
        block, gl_warns = ["gitleaks: scanner failed or timed out; secret check did not complete."], []
    else:
        block, gl_warns = _split_gitleaks(gl_out, tree)
    warn = gl_warns + diff_guard_notes(diff)
    for tool in tool_map:
        warn += parse(tool, outputs[tool], tree, lines)
    return {"block": block, "warn": warn, "missing": missing_tools(names)}


def notes(warn, missing=()):
    """Reviewer prompt text for the warnings ('' when there are none)."""
    gap = (f"\n\nScanners not installed on this host, so not run on this PR: {', '.join(missing)}. "
           "Look harder for what they would catch." if missing else "")
    if not warn:
        return gap
    shown = warn[:40]
    more = f"\n(and {len(warn) - len(shown)} more)" if len(warn) > len(shown) else ""
    return ("\n\nScanner findings on the changed lines (gitleaks, semgrep, swiftlint, detekt, ruff, shellcheck, "
            "gdlint, osv-scanner). They are deterministic hints: confirm each one that matters and report it as a finding; "
            "ignore style-only ones.\n" + "\n".join(f"- {w}" for w in shown) + more + gap)
