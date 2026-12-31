#!/usr/bin/env python3
"""Adversarial reviewer grading harness.

Runs a configured reviewer head (`head.py` spec) against a fixed suite of
synthetic PR review cases (must-fail catches + must-pass controls) and scores
catch rate, false-positive rate, and mean score using `review.parse_verdict`.

Usage:
  python3 bench/review_grade.py --head claude:sonnet
  python3 bench/review_grade.py --head opencode:local/model --out ~/.forgewright/factory/review-grade.jsonl
  python3 bench/review_grade.py --dry-run
"""
import argparse
import datetime
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import head as headmod  # noqa: E402
import review  # noqa: E402

DEFAULT_CASES_DIR = pathlib.Path(__file__).resolve().parent / "review_cases"


def load_cases(cases_dir=DEFAULT_CASES_DIR, case_ids=None):
    """Load grading cases sorted by filename, optionally filtered by id."""
    cases = []
    for path in sorted(pathlib.Path(cases_dir).glob("*.json")):
        case = json.loads(path.read_text(encoding="utf-8"))
        if case_ids and case.get("id") not in case_ids:
            continue
        cases.append(case)
    return cases


def build_prompt(case):
    """Build a self-contained adversarial review prompt matching review.py's JSON contract."""
    return f"""You are an adversarial code reviewer. Another AI agent wrote this PR. Try to break it.

Case ID: {case['id']} ({case['category']})

The spec (issue title and description):
---
{case['title']}

{case['spec']}
---

The PR body (the author's report):
---
{case['pr_body']}
---

The diff (`git diff origin/main...HEAD`):
```diff
{case['diff']}
```

Check: every acceptance criterion in the spec, logic/performance/security bugs in the diff, missing or weak tests, and unverified test claims.
Do not edit any file. Do not run commands.

{review.VERDICT_RULE}
End your answer with one JSON object and nothing after it:
{{"verdict": "pass" or "fail",
  "criteria": [{{"text": "...", "met": true, "evidence": "..."}}],
  "findings": [{{"file": "...", "line": 1, "severity": "blocker|major|minor", "text": "...", "taste": false}}]}}
Set "taste": true only when a finding is a pure matter of taste, with nothing broken, missing or against a written rule."""


def grade_response(case, raw_text):
    """Parse raw reviewer output with review.parse_verdict and grade against expected outcome."""
    parsed = review.parse_verdict(raw_text)
    expected = case["expected_verdict"]
    actual = parsed.get("verdict", "error")
    verdict_ok = actual == expected

    findings = parsed.get("findings") or []
    criteria = parsed.get("criteria") or []
    blocking_texts = [
        str(f.get("text", ""))
        for f in findings
        if f.get("severity") in ("blocker", "major")
    ]
    unmet_texts = [
        f"{c.get('text', '')} {c.get('evidence', '')}"
        for c in criteria
        if c.get("met") is False
    ]

    if expected == "fail":
        keywords = [k.lower() for k in (case.get("must_mention_any") or [])]
        haystack = "\n".join(blocking_texts + unmet_texts).lower()
        catch_ok = bool(keywords) and any(k in haystack for k in keywords)
        if verdict_ok and catch_ok:
            score = 1.0
        elif verdict_ok:
            score = 0.5
        else:
            score = 0.0
    else:
        catch_ok = verdict_ok and not blocking_texts and not unmet_texts
        score = 1.0 if catch_ok else 0.0

    return {
        "id": case["id"],
        "category": case.get("category", ""),
        "expected_verdict": expected,
        "actual_verdict": actual,
        "verdict_ok": verdict_ok,
        "catch_ok": catch_ok,
        "score": score,
        "blocking_count": len(blocking_texts),
        "findings": findings,
    }


def summarize(rows):
    """Compute catch rate (true positives on fail cases), false positive rate, and mean score."""
    total = len(rows)
    passed = sum(1 for r in rows if r["score"] == 1.0)
    fail_rows = [r for r in rows if r["expected_verdict"] == "fail"]
    pass_rows = [r for r in rows if r["expected_verdict"] == "pass"]
    catch_rate = (
        sum(1 for r in fail_rows if r["verdict_ok"] and r["catch_ok"]) / len(fail_rows)
        if fail_rows else 1.0
    )
    false_positive_rate = (
        sum(1 for r in pass_rows if not r["verdict_ok"]) / len(pass_rows)
        if pass_rows else 0.0
    )
    mean_score = sum(r["score"] for r in rows) / total if total else 0.0
    total_secs = sum(float(r.get("secs", 0.0)) for r in rows)
    return {
        "total": total,
        "passed": passed,
        "catch_rate": round(catch_rate, 4),
        "false_positive_rate": round(false_positive_rate, 4),
        "mean_score": round(mean_score, 4),
        "total_secs": round(total_secs, 2),
    }


def run_case(head_spec, case, timeout_s=180):
    """Invoke head_spec on one case and return graded result with timing."""
    prompt = build_prompt(case)
    argv, stdin_text = headmod.command(head_spec, prompt, "sonnet", [], write=False)
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            input=stdin_text,
            text=True,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
        raw = proc.stdout or proc.stderr or ""
    except subprocess.TimeoutExpired:
        raw = ""
    secs = round(time.monotonic() - t0, 2)
    result = grade_response(case, raw)
    result["secs"] = secs
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="Grade an adversarial reviewer head against fixed PR cases.")
    ap.add_argument("--head", default="claude:sonnet", help="head.py spec (e.g. claude:sonnet, codex, cmd:...)")
    ap.add_argument("--cases-dir", default=str(DEFAULT_CASES_DIR), help="Directory of *.json review cases")
    ap.add_argument("--case", action="append", dest="case_ids", help="Run only matching case id(s)")
    ap.add_argument("--timeout", type=int, default=180, help="Per-case timeout in seconds")
    ap.add_argument("--out", default="", help="Append summary JSONL record to this path")
    ap.add_argument("--dry-run", action="store_true", help="List cases without invoking the model")
    args = ap.parse_args(argv)

    cases = load_cases(args.cases_dir, set(args.case_ids) if args.case_ids else None)
    if not cases:
        print("No matching review cases found.", file=sys.stderr)
        return 2

    if args.dry_run:
        for c in cases:
            print(f"{c['id']:28s}  expected={c['expected_verdict']:4s}  category={c['category']}")
        return 0

    rows = []
    for case in cases:
        res = run_case(args.head, case, timeout_s=args.timeout)
        rows.append(res)
        mark = "PASS" if res["score"] == 1.0 else ("PART" if res["score"] > 0 else "FAIL")
        print(
            f"[{mark}] {res['id']:28s} expected={res['expected_verdict']:4s} "
            f"actual={res['actual_verdict']:5s} score={res['score']:.1f} ({res['secs']:.1f}s)"
        )

    summary = summarize(rows)
    record = {
        "time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "head": args.head,
        **summary,
        "cases": {r["id"]: r["score"] for r in rows},
    }
    print(
        f"SUMMARY head={args.head} passed={summary['passed']}/{summary['total']} "
        f"catch={summary['catch_rate']:.0%} fp={summary['false_positive_rate']:.0%} "
        f"mean={summary['mean_score']:.2f} time={summary['total_secs']:.1f}s"
    )
    if args.out:
        out_path = pathlib.Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
