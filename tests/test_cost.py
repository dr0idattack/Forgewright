import json
import os

import cost


def _session(d, issue, name, costs, mtime):
    os.makedirs(d / issue, exist_ok=True)
    p = d / issue / name
    p.write_text("\n".join(json.dumps({"type": "result", "message": {"total_cost_usd": c}}) for c in costs)
                 + "\nnot json\n")
    os.utime(p, (mtime, mtime))


def test_cost_per_issue_takes_each_sessions_last_total(tmp_path):
    """A session's result lines are cumulative: 0.2 then 0.5 is 0.5 spent, not 0.7."""
    _session(tmp_path, "PLA-1", "session-a.jsonl", [0.2, 0.5], 2000)
    _session(tmp_path, "PLA-1", "session-b.jsonl", [1.0], 2000)
    _session(tmp_path, "PLA-2", "session-c.jsonl", [3.0], 2000)
    _session(tmp_path, "PLA-3", "session-d.jsonl", [9.0], 500)  # older than since: left out
    got = cost.issue_costs(str(tmp_path), since=1000)
    assert got == {"PLA-2": {"usd": 3.0, "sessions": 1}, "PLA-1": {"usd": 1.5, "sessions": 2}}
    assert list(got) == ["PLA-2", "PLA-1"]  # most expensive first


def test_report_lines_show_total_and_top_issues():
    lines = cost.report_lines({"PLA-2": {"usd": 3.0, "sessions": 1}, "PLA-1": {"usd": 1.5, "sessions": 2}}, top=1)
    assert lines[0] == "Claude usage, last 24 hours: 3 sessions, worth $4.50 at API prices (subscription, no charge)"
    assert lines[1:] == ["- PLA-2: $3.00 (1 session)"]
