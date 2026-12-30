from gh_issues import Issue
import gh_issues as states


def mk(n, labels, body="", state="OPEN", title=None):
    return Issue(n, title or f"T-{n}: task", body, state, labels)


def test_one_state_label_required():
    a = states.decide(mk(1, ["fx:ready", "fx:review"]), set())
    assert a.stage is None and "bad state" in a.reason
    assert states.decide(mk(2, ["m1"]), set()).stage is None


def test_stage_mapping_and_idle():
    assert states.decide(mk(1, ["fx:ready"]), set()).stage == "build"
    assert states.decide(mk(1, ["fx:approved"]), set()).stage == "merge"
    assert states.decide(mk(1, ["fx:backlog"]), set()).stage is None
    assert states.decide(mk(1, ["fx:ready"], state="CLOSED"), set()).stage is None


def test_human_tasks_wait_for_owner():
    assert states.decide(mk(1, ["fx:ready", "owner:human"]), set()).stage is None
    assert states.decide(mk(1, ["fx:approved", "owner:human"]), set()).stage == "merge"


def test_dependencies_block_until_closed():
    i = mk(5, ["fx:ready"], body="Depends on: #3, #4")
    assert states.depends_on(i) == [3, 4]
    assert states.decide(i, {3, 5}).stage is None
    assert states.decide(i, {5}).stage == "build"


def test_multiple_depends_on_lines_all_block():
    body = "Depends on #3\nDepends on #4\nDepends on: #5, #4\n"
    i = mk(9, ["fx:ready"], body=body)
    assert states.depends_on(i) == [3, 4, 5]
    assert states.decide(i, {5, 9}).stage is None
    assert states.decide(i, {9}).stage == "build"
    assert states.carried_over(body, ["Follow-up for #5"]) == ["Follow-up for #5"]


def test_pick_order_in_flight_first_then_factory_then_milestone():
    issues = [
        mk(1, ["fx:plan", "m0"]),
        mk(2, ["fx:ready", "m2"]),
        mk(3, ["fx:ready", "m1"]),
        mk(4, ["fx:review", "m3"]),
        mk(5, ["fx:ready", "factory"]),
        mk(6, ["fx:backlog", "m0"]),
    ]
    order = [a.issue.number for a in states.plan(issues) if a.stage]
    assert order == [4, 5, 3, 2, 1]


def test_transition_replaces_state():
    add, rm = states.transition(mk(1, ["fx:ready", "m1"]), "fx:building")
    assert add == ["fx:building"] and rm == ["fx:ready"]


def test_run_passes_timeout_and_wraps_timeout_expired(monkeypatch):
    import subprocess
    import pytest
    import gh_issues

    seen = {}

    class Ok:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(*a, **kw):
        seen["timeout"] = kw.get("timeout")
        return Ok()

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert gh_issues.run("issue", "list") == "ok"
    assert seen["timeout"] and seen["timeout"] > 0

    def fake_timeout(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="gh", timeout=120)

    monkeypatch.setattr(subprocess, "run", fake_timeout)
    with pytest.raises(gh_issues.GhError, match="timed out"):
        gh_issues.run("issue", "list")
