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
