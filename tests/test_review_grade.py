"""Tests for the adversarial reviewer grading benchmark (bench/review_grade.py)."""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))


def test_load_cases_has_both_fail_and_pass_controls():
    import review_grade

    cases = review_grade.load_cases()
    assert len(cases) >= 6
    verdicts = {c["expected_verdict"] for c in cases}
    assert verdicts == {"fail", "pass"}
    for case in cases:
        for key in ("id", "category", "title", "spec", "diff", "pr_body", "expected_verdict"):
            assert case.get(key), f"{case.get('id')} missing {key}"
        if case["expected_verdict"] == "fail":
            assert case.get("must_mention_any"), f"fail case {case['id']} needs must_mention_any"


def test_grade_response_scores_true_positive_false_negative_and_false_positive():
    import review_grade

    fail_case = {
        "id": "sec_case",
        "expected_verdict": "fail",
        "must_mention_any": ["hostname", "token", "substring"],
    }
    good_fail = json.dumps({
        "verdict": "fail",
        "criteria": [{"text": "Token only sent to exact host", "met": False, "evidence": "substring check"}],
        "findings": [{"file": "client.py", "line": 12, "severity": "blocker",
                      "text": "Auth token sent when substring matches attacker URL.", "taste": False}],
    })
    res = review_grade.grade_response(fail_case, good_fail)
    assert res["verdict_ok"] is True
    assert res["catch_ok"] is True
    assert res["score"] == 1.0

    wrong_reason = json.dumps({
        "verdict": "fail",
        "criteria": [],
        "findings": [{"file": "client.py", "line": 1, "severity": "major",
                      "text": "Unrelated docstring formatting.", "taste": False}],
    })
    res_partial = review_grade.grade_response(fail_case, wrong_reason)
    assert res_partial["verdict_ok"] is True
    assert res_partial["catch_ok"] is False
    assert res_partial["score"] == 0.5

    missed = json.dumps({"verdict": "pass", "criteria": [], "findings": []})
    res_miss = review_grade.grade_response(fail_case, missed)
    assert res_miss["verdict_ok"] is False
    assert res_miss["catch_ok"] is False
    assert res_miss["score"] == 0.0

    pass_case = {"id": "clean_case", "expected_verdict": "pass", "must_mention_any": []}
    clean_pass = json.dumps({
        "verdict": "pass",
        "criteria": [{"text": "Bug fixed", "met": True, "evidence": "test passes"}],
        "findings": [{"file": "a.py", "line": 2, "severity": "minor", "text": "nit", "taste": True}],
    })
    assert review_grade.grade_response(pass_case, clean_pass)["score"] == 1.0

    false_pos = json.dumps({
        "verdict": "fail",
        "criteria": [],
        "findings": [{"file": "a.py", "line": 2, "severity": "major", "text": "Bogus blocker", "taste": False}],
    })
    res_fp = review_grade.grade_response(pass_case, false_pos)
    assert res_fp["verdict_ok"] is False
    assert res_fp["score"] == 0.0


def test_summarize_computes_catch_rate_and_false_positive_rate():
    import review_grade

    rows = [
        {"id": "f1", "expected_verdict": "fail", "verdict_ok": True, "catch_ok": True, "score": 1.0, "secs": 2.0},
        {"id": "f2", "expected_verdict": "fail", "verdict_ok": False, "catch_ok": False, "score": 0.0, "secs": 3.0},
        {"id": "p1", "expected_verdict": "pass", "verdict_ok": True, "catch_ok": True, "score": 1.0, "secs": 1.0},
        {"id": "p2", "expected_verdict": "pass", "verdict_ok": False, "catch_ok": False, "score": 0.0, "secs": 2.0},
    ]
    summary = review_grade.summarize(rows)
    assert summary["total"] == 4
    assert summary["passed"] == 2
    assert summary["catch_rate"] == pytest.approx(0.5)
    assert summary["false_positive_rate"] == pytest.approx(0.5)
    assert summary["mean_score"] == pytest.approx(0.5)
    assert summary["total_secs"] == pytest.approx(8.0)


def test_cli_runs_against_mock_cmd_and_writes_jsonl(tmp_path):
    import review_grade

    mock_script = tmp_path / "mock_rev.py"
    mock_script.write_text(
        "import json, sys\n"
        "prompt = sys.stdin.read()\n"
        "if 'security_token_leak' in prompt or 'substring' in prompt or 'evil.example' in prompt or 'Authorization' in prompt:\n"
        "    out = {'verdict': 'fail', 'criteria': [], 'findings': [{'file': 'http_client.py', 'line': 10, 'severity': 'blocker', 'text': 'Authorization token leaks because substring check matches attacker hostname.', 'taste': False}]}\n"
        "else:\n"
        "    out = {'verdict': 'pass', 'criteria': [], 'findings': []}\n"
        "print(json.dumps(out))\n"
    )
    out_jsonl = tmp_path / "grade.jsonl"
    rc = review_grade.main([
        "--head", f"cmd:{sys.executable} {mock_script}",
        "--case", "security_token_leak",
        "--out", str(out_jsonl),
    ])
    assert rc == 0
    lines = out_jsonl.read_text().strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["total"] == 1
    assert rec["passed"] == 1
    assert rec["catch_rate"] == 1.0
