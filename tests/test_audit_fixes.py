"""Regression tests for security, gate-integrity, and audio-inbox fixes in review.py."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import review


def test_screenshot_previews_only_sends_token_to_github_hosts(monkeypatch, tmp_path):
    calls = []

    class Proc:
        def __init__(self, stdout="", returncode=0):
            self.stdout = stdout
            self.stderr = ""
            self.returncode = returncode

    def fake_sh(*cmd, **kw):
        if cmd[:3] == ("gh", "auth", "token"):
            return Proc(stdout="secret-token-123\n")
        if cmd and cmd[0] == "curl":
            calls.append(cmd)
            return Proc(returncode=0)
        return Proc(returncode=0)

    monkeypatch.setattr(review, "sh", fake_sh)
    body = (
        "![a](https://github.com/org/repo/assets/1.png)\n"
        "![b](https://raw.githubusercontent.com/org/repo/main/2.png)\n"
        "![c](https://evil.example/github.png)\n"
        "![d](http://github.com/org/repo/insecure.png)\n"
    )
    review.screenshot_previews(str(tmp_path), body)
    assert len(calls) == 3
    # github.com (https) and raw.githubusercontent.com (https) get token
    assert any("secret-token-123" in a for a in calls[0])
    assert any("secret-token-123" in a for a in calls[1])
    # evil.example/github.png MUST NOT get token
    assert not any("secret-token-123" in a for a in calls[2])
    assert not review._is_github_host("http://github.com/org/repo/insecure.png")


def test_audio_regex_includes_ogg():
    assert review.AUDIO.search("assets/audio/vo/heroes/ravager/heroic.ogg")
    assert review.audio_files(["assets/audio/vo/line.ogg", "docs/shot.png"]) == ["assets/audio/vo/line.ogg"]


def test_parse_verdict_forces_fail_when_criterion_unmet():
    raw = json.dumps({
        "verdict": "pass",
        "criteria": [{"text": "all tests pass", "met": False}],
        "findings": [],
    })
    v = review.parse_verdict(raw)
    assert v["verdict"] == "fail"


def test_main_fails_ignores_command_targeting_missing_new_test_file(monkeypatch, tmp_path):
    class Proc:
        def __init__(self, stdout="", returncode=0):
            self.stdout = stdout
            self.stderr = ""
            self.returncode = returncode

    def fake_sh(*cmd, **kw):
        if cmd[:3] == ("git", "rev-parse", "origin/main"):
            return Proc(stdout="deadbeef1234\n")
        return Proc()

    monkeypatch.setattr(review, "sh", fake_sh)
    monkeypatch.setattr(review, "SOURCE", str(tmp_path))
    monkeypatch.setattr(review, "ACCEPTANCE_SETUP", "")

    ran = []

    def fake_runner(cmd):
        ran.append(cmd)
        return Proc(returncode=4)

    st = {}
    cmd = "uv run pytest tools/tests/test_brand_new.py"
    failed = review.main_fails([cmd], st, runner=fake_runner)
    assert cmd not in failed
    assert ran == []


def test_pr_lint_spec_asks_skip_ignores_prose_skip():
    import pr_lint
    diff = (
        "diff --git a/tests/test_foo.py b/tests/test_foo.py\n"
        "--- a/tests/test_foo.py\n"
        "+++ b/tests/test_foo.py\n"
        "@@ -1,1 +1,2 @@\n"
        "+@pytest.mark.skip(reason='flaky')\n"
    )
    # "skip the intro" is NOT asking to skip tests!
    assert pr_lint.test_skip_findings(diff, spec="Allow player to skip the intro cutscene.") != []
    # Explicit request to skip test still allowed
    assert pr_lint.test_skip_findings(diff, spec="Temporarily skip this test while migrating.") == []


def test_ghdash_file_url_encodes_special_chars():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "github"))
    import ghdash
    url = ghdash.file_url("proj", "feat/a+b", "assets/sfx #1.ogg")
    assert "%2B" in url and "%23" in url and "%20" in url


def test_supervise_gh_lane_busy_checks_extra_slots():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "github"))
    import supervise_gh
    st = {"agy": None, "agy_extra": [{"issue": "DR-1469", "pid": os.getpid()}]}
    assert supervise_gh._lane_busy(st, "agy", set(), pass_running=False) is True


def test_ghstatus_branch_issue_number_prefers_project_prefix():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "github"))
    import ghstatus
    assert ghstatus.branch_issue_number("feat/phase-2-dr-1429", "DR") == 1429
    assert ghstatus.branch_issue_number("task/DR-1429-fix-foo", "DR") == 1429
    assert ghstatus.branch_issue_number("antigravity/dr-1425", "DR") == 1425


def test_github_prompt_includes_3d_visual_rubric():
    p = review.github_prompt("DR-1", "spec", 10, "body")
    low = p.lower()
    assert "silhouette" in low and "primitive" in low
    assert "limb" in low and "face" in low and "concept art" in low


def test_local_fix_text_passes_pr_branch_to_local_plan(monkeypatch):
    seen = {}

    def fake_local_plan(title, desc, key="", ref="origin/main"):
        seen["ref"] = ref
        return "1. Fix it"

    monkeypatch.setattr(review, "local_plan", fake_local_plan)
    review.local_fix_text("Title", "Fix", "model", key="DR-1", branch="opencode/dr-1")
    assert seen["ref"] == "origin/opencode/dr-1"


def test_release_upload_caches_release_list(monkeypatch, tmp_path):
    calls = []

    class Proc:
        def __init__(self, stdout="", returncode=0, stderr=""):
            self.stdout = stdout
            self.stderr = stderr
            self.returncode = returncode

    def fake_sh(*cmd, **kw):
        calls.append(cmd[:3])
        if cmd[:3] == ("gh", "release", "list"):
            return Proc(stdout="playtest-media-2\n")
        return Proc(returncode=0)

    monkeypatch.setattr(review, "sh", fake_sh)
    tag_cache = {}
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.png"
    p1.write_bytes(b"x")
    p2.write_bytes(b"y")
    assert review.release_upload(str(p1), tag_cache=tag_cache) == "playtest-media-2"
    assert review.release_upload(str(p2), tag_cache=tag_cache) == "playtest-media-2"
    list_calls = [c for c in calls if c == ("gh", "release", "list")]
    assert len(list_calls) == 1


def test_run_arbiter_avoids_same_vendor_as_builder(monkeypatch, tmp_path):
    seen = {}

    class Proc:
        stdout = "verdict"
        stderr = ""
        returncode = 0

    def fake_sh(*cmd, **kw):
        seen["cmd"] = cmd
        return Proc()

    monkeypatch.setattr(review, "sh", fake_sh)
    monkeypatch.setattr(review, "HEAD", "antigravity")
    review.run_arbiter(str(tmp_path), "arbitrate this", builder="antigravity")
    # Must NOT invoke antigravity when builder is antigravity
    assert "claude" in os.path.basename(seen["cmd"][0]).lower()
