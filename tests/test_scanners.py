import json

import scanners

DIFF = """diff --git a/App/A.swift b/App/A.swift
--- a/App/A.swift
+++ b/App/A.swift
@@ -10,0 +11,2 @@ struct A {
+    let x = y!
+    let z = 1
@@ -40 +42 @@ func f() {
-    old()
+    new()
diff --git a/scripts/gate.sh b/scripts/gate.sh
--- a/scripts/gate.sh
+++ b/scripts/gate.sh
@@ -1,0 +2 @@
+echo $foo
diff --git a/Gone.swift b/Gone.swift
deleted file mode 100644
--- a/Gone.swift
+++ /dev/null
@@ -1 +0,0 @@
-x
"""


def test_changed_lines_reads_new_side_of_each_hunk():
    assert scanners.changed_lines(DIFF) == {"App/A.swift": {11, 12, 42}, "scripts/gate.sh": {2}}


def test_tools_pick_by_file_type_and_skip_missing_files():
    names = ["App/A.swift", "a/B.kt", "x.py", "scripts/gate.sh", "README.md"]
    tools = scanners.tools_for(names)
    assert tools == {"swiftlint": ["App/A.swift"], "detekt": ["a/B.kt"], "ruff": ["x.py"],
                     "shellcheck": ["scripts/gate.sh"],
                     "semgrep": ["App/A.swift", "a/B.kt", "x.py", "scripts/gate.sh"]}


def test_osv_runs_only_when_a_dependency_file_changes():
    assert "osv-scanner" not in scanners.tools_for(["App/A.swift"])
    assert scanners.tools_for(["android/gradle/libs.versions.toml"])["osv-scanner"] == ["android/gradle/libs.versions.toml"]
    assert "osv-scanner" in scanners.tools_for(["Package.resolved"])


def test_swiftlint_findings_keep_only_changed_lines():
    out = json.dumps([
        {"file": "/t/App/A.swift", "line": 11, "rule_id": "force_unwrapping", "reason": "Force unwrap", "severity": "Warning"},
        {"file": "/t/App/A.swift", "line": 99, "rule_id": "line_length", "reason": "Too long", "severity": "Warning"},
    ])
    got = scanners.parse("swiftlint", out, "/t", {"App/A.swift": {11, 12}})
    assert got == ["App/A.swift:11 swiftlint force_unwrapping: Force unwrap"]


def test_ruff_shellcheck_and_semgrep_parse():
    lines = {"x.py": {3}, "scripts/gate.sh": {2}, "App/A.swift": {11}}
    ruff = json.dumps([{"filename": "/t/x.py", "location": {"row": 3}, "code": "F401", "message": "unused import"}])
    assert scanners.parse("ruff", ruff, "/t", lines) == ["x.py:3 ruff F401: unused import"]
    sc = json.dumps({"comments": [{"file": "scripts/gate.sh", "line": 2, "code": 2086, "message": "Double quote"}]})
    assert scanners.parse("shellcheck", sc, "/t", lines) == ["scripts/gate.sh:2 shellcheck SC2086: Double quote"]
    sg = json.dumps({"results": [{"path": "App/A.swift", "start": {"line": 11}, "check_id": "swift.x.bad",
                                  "extra": {"message": "Bad call"}}]})
    assert scanners.parse("semgrep", sg, "/t", lines) == ["App/A.swift:11 semgrep swift.x.bad: Bad call"]


def test_detekt_sarif_parse():
    sarif = json.dumps({"runs": [{"results": [{"ruleId": "detekt.style.MagicNumber", "message": {"text": "Magic"},
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": "file:///t/a/B.kt"}, "region": {"startLine": 5}}}]}]}]})
    assert scanners.parse("detekt", sarif, "/t", {"a/B.kt": {5}}) == ["a/B.kt:5 detekt detekt.style.MagicNumber: Magic"]


def test_osv_findings_are_not_line_bound():
    out = json.dumps({"results": [{"source": {"path": "/t/Package.resolved"}, "packages": [
        {"package": {"name": "swift-nio", "version": "2.1.0"}, "vulnerabilities": [{"id": "GHSA-1", "summary": "DoS"}]}]}]})
    assert scanners.parse("osv-scanner", out, "/t", {}) == ["Package.resolved: swift-nio 2.1.0 GHSA-1: DoS"]


def test_gitleaks_findings_block_and_hide_the_secret():
    out = json.dumps([{"File": "App/Keys.swift", "StartLine": 4, "RuleID": "generic-api-key", "Secret": "sk_live_123",
                       "Match": "key = sk_live_123"}])
    got = scanners.parse("gitleaks", out, "/t", {})
    assert got == ["App/Keys.swift:4 gitleaks generic-api-key: a secret is in the diff. Remove it and rotate it."]
    assert "sk_live" not in got[0]


def test_bad_tool_output_gives_no_findings():
    assert scanners.parse("ruff", "not json", "/t", {"x.py": {1}}) == []


def test_scan_splits_block_and_warn(monkeypatch):
    def fake_run(tool, files, tree):
        return {"gitleaks": json.dumps([{"File": "a.py", "StartLine": 1, "RuleID": "aws", "Secret": "s"}]),
                "ruff": json.dumps([{"filename": "/t/x.py", "location": {"row": 3}, "code": "F401", "message": "unused"}]),
                }.get(tool, "")
    monkeypatch.setattr(scanners, "run_tool", fake_run)
    got = scanners.scan("/t", ["x.py"], "diff --git a/x.py b/x.py\n+++ b/x.py\n@@ -0,0 +3 @@\n+import os\n")
    assert got["block"] == ["a.py:1 gitleaks aws: a secret is in the diff. Remove it and rotate it."]
    assert got["warn"] == ["x.py:3 ruff F401: unused"]


def test_notes_for_the_reviewer():
    assert scanners.notes([]) == ""
    text = scanners.notes(["x.py:3 ruff F401: unused"])
    assert "x.py:3 ruff F401: unused" in text and "changed lines" in text


def test_paths_match_when_the_tool_reports_the_resolved_tree(tmp_path):
    # macOS: /var is a symlink to /private/var, and swiftlint and ruff print the resolved path (Nov 28).
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    out = json.dumps([{"filename": str(real / "x.py"), "location": {"row": 3}, "code": "F401", "message": "unused"}])
    assert scanners.parse("ruff", out, str(link), {"x.py": {3}}) == ["x.py:3 ruff F401: unused"]


def test_gdlint_findings_on_changed_lines_only():
    out = ("scripts/core/audio.gd:112: Error: Max allowed line length (100) exceeded (max-line-length)\n"
           "scripts/core/audio.gd:5: Error: Unused argument \"x\" (unused-argument)\nFailure: 2 problems found\n")
    got = scanners.parse("gdlint", out, "/t", {"scripts/core/audio.gd": {5}})
    assert got == ['scripts/core/audio.gd:5 gdlint unused-argument: Unused argument "x"']
    assert scanners.tools_for(["scripts/a.gd", "tools/b.py"]) == {"ruff": ["tools/b.py"], "gdlint": ["scripts/a.gd"], "semgrep": ["tools/b.py"]}


def test_tools_are_found_outside_homebrew_and_missing_ones_are_named(monkeypatch, tmp_path):
    exe = tmp_path / "ruff"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setattr(scanners, "TOOL_DIRS", (str(tmp_path),))
    assert scanners.find_tool("ruff") == str(exe)
    assert scanners.missing_tools(["a.py", "b.gd"]) == ["gdlint", "gitleaks", "semgrep"]
    assert "not run on this PR: gdlint" in scanners.notes([], ["gdlint"])
    assert scanners.notes([]) == ""


def test_diff_guard_notes_flags_loosened_test_threshold_and_removed_assertions():
    diff = (
        "diff --git a/scripts/core/solid_map_test.gd b/scripts/core/solid_map_test.gd\n"
        "--- a/scripts/core/solid_map_test.gd\n"
        "+++ b/scripts/core/solid_map_test.gd\n"
        "@@ -10,4 +10,3 @@\n"
        "-const MAX_DRIFT: float = 1.1\n"
        "+const MAX_DRIFT: float = 1.5\n"
        "-    printerr(\"FAIL: drift too high\")\n"
    )
    hints = scanners.diff_guard_notes(diff)
    assert any("solid_map_test.gd" in h and "threshold" in h.lower() for h in hints)
    assert any("solid_map_test.gd" in h and "assertion" in h.lower() for h in hints)


def test_diff_guard_notes_ignores_added_assertions_and_non_test_files():
    diff = (
        "diff --git a/scripts/core/solid_map.gd b/scripts/core/solid_map.gd\n"
        "--- a/scripts/core/solid_map.gd\n"
        "+++ b/scripts/core/solid_map.gd\n"
        "@@ -1,2 +1,2 @@\n"
        "-const SPEED: float = 1.0\n"
        "+const SPEED: float = 2.0\n"
        "diff --git a/tests/test_ok.py b/tests/test_ok.py\n"
        "--- a/tests/test_ok.py\n"
        "+++ b/tests/test_ok.py\n"
        "@@ -1,2 +1,3 @@\n"
        "-    assert x == 1\n"
        "+    assert x == 1\n"
        "+    assert y == 2\n"
    )
    assert scanners.diff_guard_notes(diff) == []


def test_diff_guard_notes_flags_deleted_test_file():
    diff = (
        "diff --git a/tests/test_deleted.py b/tests/test_deleted.py\n"
        "deleted file mode 100644\n"
        "--- a/tests/test_deleted.py\n"
        "+++ /dev/null\n"
        "@@ -1,3 +0,0 @@\n"
        "-def test_important():\n"
        "-    assert 1 == 1\n"
        "-    assert 2 == 2\n"
    )
    hints = scanners.diff_guard_notes(diff)
    assert any("test_deleted.py" in h and "assertion" in h.lower() for h in hints)


def test_gitleaks_fails_closed_on_timeout_or_error(monkeypatch):
    monkeypatch.setattr(scanners, "find_tool", lambda t: "/usr/bin/gitleaks" if t == "gitleaks" else None)

    def raise_timeout(*a, **kw):
        raise scanners.subprocess.TimeoutExpired(cmd="gitleaks", timeout=1)

    monkeypatch.setattr(scanners.subprocess, "run", raise_timeout)
    got = scanners.scan("/t", ["a.py"], "")
    assert got["block"] and any("gitleaks" in b.lower() for b in got["block"])

    class BadProc:
        returncode = 2
        stdout = ""
        stderr = "boom"

    monkeypatch.setattr(scanners.subprocess, "run", lambda *a, **kw: BadProc())
    got2 = scanners.scan("/t", ["a.py"], "")
    assert got2["block"] and any("gitleaks" in b.lower() for b in got2["block"])


def test_gitleaks_history_only_hit_warns_instead_of_blocking_head(monkeypatch, tmp_path):
    f = tmp_path / "tools" / "script.py"
    f.parent.mkdir(parents=True)
    f.write_text('EXTRAS_TAG = "dr1425_gauntlet_axe"\n')  # MARKER_KEY already renamed at HEAD
    # Still blocks when secret IS present at HEAD
    g_head = tmp_path / "keys.py"
    g_head.write_text('API_KEY = "real-secret-value"\n')

    payload = json.dumps([
        {"File": "tools/script.py", "StartLine": 1, "RuleID": "generic-api-key",
         "Secret": "MARKER_KEY_OLD", "Commit": "6e23cebf0000"},
    ])
    monkeypatch.setattr(scanners, "find_tool", lambda t: "/usr/bin/gitleaks" if t == "gitleaks" else None)

    class OkProc:
        returncode = 0
        stdout = payload
        stderr = ""

    monkeypatch.setattr(scanners.subprocess, "run", lambda *a, **kw: OkProc())
    got = scanners.scan(str(tmp_path), ["tools/script.py"], "")
    assert got["block"] == []
    assert any("history-only" in w.lower() and "tools/script.py" in w for w in got["warn"])

    # When secret IS still present in HEAD file, it MUST still block
    payload2 = json.dumps([
        {"File": "keys.py", "StartLine": 1, "RuleID": "generic-api-key",
         "Secret": "real-secret-value", "Commit": "abcdef000000"},
    ])
    OkProc.stdout = payload2
    got2 = scanners.scan(str(tmp_path), ["keys.py"], "")
    assert got2["block"] and "keys.py:1 gitleaks generic-api-key" in got2["block"][0]
