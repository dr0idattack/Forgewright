"""Tests for bounded fresh-session local self-review before PR creation."""
import lanes


def test_should_self_review_only_once_for_enabled_opencode_create():
    assert lanes.should_self_review("opencode", "create", {}, enabled=True) is True
    # Bounded to max_doses = 1: never loops once self_reviewed is set.
    assert lanes.should_self_review("opencode", "create", {"self_reviewed": True}, enabled=True) is False
    # Disabled on Mac/Linear defaults unless opted in.
    assert lanes.should_self_review("opencode", "create", {}, enabled=False) is False
    # Only for local opencode lane and initial PR creation (fix rounds already have reviewer feedback).
    assert lanes.should_self_review("claude", "create", {}, enabled=True) is False
    assert lanes.should_self_review("antigravity", "create", {}, enabled=True) is False
    assert lanes.should_self_review("opencode", "update", {}, enabled=True) is False
    assert lanes.should_self_review("opencode", "drop", {}, enabled=True) is False
    assert lanes.should_self_review("opencode", None, {}, enabled=True) is False


def test_local_self_review_prompt_injects_lint_nudges_only_when_present():
    clean = lanes.local_self_review_prompt("EX-42", "Fix retry cap", "Cap retry at 60s.", base="origin/main")
    assert "git diff origin/main...HEAD" in clean
    assert "EX-42" in clean
    assert "Fix retry cap" in clean
    assert "Pre-PR lint findings" not in clean

    with_lint = lanes.local_self_review_prompt(
        "EX-42",
        "Fix retry cap",
        "Cap retry at 60s.",
        base="origin/main",
        lint_findings=["scratch file tmp.log added", "missing acceptance test"],
    )
    assert "Pre-PR lint findings" in with_lint
    assert "scratch file tmp.log added" in with_lint
    assert "missing acceptance test" in with_lint


def test_reap_side_job_triggers_bounded_self_review_before_push(monkeypatch, tmp_path):
    import review

    tree = tmp_path / "EX-99"
    tree.mkdir()
    logp = tmp_path / "EX-99-oc.log"
    logp.write_text("build complete\n")

    job = {
        "pid": 999999,
        "pid_start": "dead",
        "tree": str(tree),
        "key": "EX-99",
        "issue": "99",
        "log": str(logp),
        "base": "origin/main",
        "branch": "opencode/ex-99",
        "model": "local/model",
        "effort": "",
        "started": 100.0,
    }
    st = {"oc": job}

    class FakeProc:
        pid = 424242

    spawned = []
    pushed = []

    monkeypatch.setattr(review, "BACKEND", "github")
    monkeypatch.setattr(review, "LOCAL_SELF_REVIEW", True)
    monkeypatch.setitem(review.SIDE_LANES, "opencode", {
        "job": "oc", "dir": str(tmp_path), "name": "OpenCode (local)", "model": "local/model",
    })
    monkeypatch.setattr(review, "pid_start", lambda pid: "alive" if pid == 424242 else "other")
    monkeypatch.setattr(review, "commit_leftovers", lambda *a, **kw: True)
    monkeypatch.setattr(review, "issue", lambda key: {"title": "Fix bug", "description": "Acceptance: test passes"})
    monkeypatch.setattr(review, "open_pr_for", lambda key: None)
    monkeypatch.setattr(review, "save_state", lambda s: None)
    monkeypatch.setattr(review, "comment", lambda *a, **kw: None)
    monkeypatch.setattr(review, "record_run", lambda *a, **kw: None)
    monkeypatch.setattr(review, "side_pre_lint", lambda *a, **kw: [])
    monkeypatch.setattr(review, "push_branch", lambda *a, **kw: pushed.append(a) or True)

    class R:
        returncode = 0
        stdout = "1\n"
        stderr = ""

    monkeypatch.setattr(review, "sh", lambda *a, **kw: R())

    def fake_popen(cmd, **kw):
        spawned.append((cmd, kw.get("cwd")))
        return FakeProc()

    monkeypatch.setattr(review.subprocess, "Popen", fake_popen)

    # First reap: opencode finished building -> starts bounded fresh-session self-review instead of pushing.
    keep, _ = review._reap_side_job("opencode", job, st, [])
    assert keep is True
    assert job["self_reviewed"] is True
    assert job["pid"] == 424242
    assert len(spawned) == 1
    assert pushed == []

    # Second reap (after self-review exits): proceeds to push_branch without looping.
    job["pid_start"] = "dead"
    monkeypatch.setattr(review, "pid_start", lambda pid: "other")
    monkeypatch.setattr(review, "pr_checks", lambda *a, **kw: "")
    keep2, _ = review._reap_side_job("opencode", job, st, [])
    assert keep2 is False
    assert len(spawned) == 1
    assert len(pushed) == 1
