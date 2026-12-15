#!/usr/bin/env python3
"""Claude spend per Linear issue, read from Cyrus session logs (~/.cyrus/logs/<issue>/session-*.jsonl).
Prices are what the API would charge; on a subscription they show where the usage goes.
Codex, OpenCode and the factory's own review calls are not counted.
`python3 cost.py [days]` prints the issues by spend."""
import json
import os
import re
import sys
import time

LOGS = os.path.expanduser("~/.cyrus/logs")
TOTAL = re.compile(r'"total_cost_usd":\s*([0-9.]+)')


def session_usd(path):
    """Result lines are cumulative within a session, so the last (largest) total is the spend."""
    with open(path, errors="replace") as f:
        return max((float(m) for m in TOTAL.findall(f.read())), default=0.0)


def issue_costs(root=LOGS, since=0):
    out = {}
    for issue in os.listdir(root) if os.path.isdir(root) else []:
        d = os.path.join(root, issue)
        for name in os.listdir(d) if os.path.isdir(d) else []:
            p = os.path.join(d, name)
            if not name.endswith(".jsonl") or os.path.getmtime(p) < since:
                continue
            c = out.setdefault(issue, {"usd": 0.0, "sessions": 0})
            c["usd"] += session_usd(p)
            c["sessions"] += 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]["usd"]))


def report_lines(costs, top=5):
    usd = sum(c["usd"] for c in costs.values())
    n = sum(c["sessions"] for c in costs.values())
    lines = [f"Claude usage, last 24 hours: {n} sessions, worth ${usd:.2f} at API prices (subscription, no charge)"]
    for issue, c in list(costs.items())[:top]:
        lines.append(f"- {issue}: ${c['usd']:.2f} ({c['sessions']} session{'s' if c['sessions'] != 1 else ''})")
    return lines


if __name__ == "__main__":
    days = float(sys.argv[1]) if len(sys.argv) > 1 else 1
    costs = issue_costs(since=time.time() - days * 86400)
    print(f"{sum(c['usd'] for c in costs.values()):.2f} USD over {days:g} days")
    for issue, c in costs.items():
        print(f"{issue:10} {c['usd']:8.2f}  {c['sessions']} sessions")
