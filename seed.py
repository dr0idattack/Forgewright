"""Seed a GitHub-backend project: create factory labels and one GitHub issue per task-board row.

Task board rows look like:  | M1-07 | [ ] | C | Task text | Acceptance |
Owner column: C = claude, L = local model, C+L = claude, O = human (gets gate:owner).
Idempotent: an issue whose title starts with "<ID>:" is skipped; labels are upserted.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import gh_issues as ghmod

LABELS = {
    # state
    "fx:backlog": ("cfd3d7", "Not started"),
    "fx:plan": ("c5def5", "Planner writes the task card"),
    "fx:plan-review": ("bfd4f2", "Claude reviews the plan"),
    "fx:ready": ("0e8a16", "Card approved, ready to build"),
    "fx:building": ("fbca04", "Builder working in a worktree"),
    "fx:review": ("d93f0b", "Adversarial review of the PR"),
    "fx:approved": ("1d76db", "Passed review and gates"),
    "fx:merging": ("5319e7", "Driver merging to main"),
    "fx:merged": ("0b6623", "Merged to main"),
    "fx:blocked": ("b60205", "Builder reported BLOCKED"),
    "fx:needs-owner": ("e11d21", "Needs the owner"),
    "fx:paused": ("000000", "Factory paused"),
    # owner / gate
    "owner:claude": ("7057ff", "Claude builds"),
    "owner:local": ("008672", "Local model builds"),
    "owner:human": ("f9d0c4", "Owner does it"),
    "gate:owner": ("e99695", "Owner must approve the PR"),
}
for m in range(7):
    LABELS[f"m{m}"] = ("ededed", f"Milestone M{m}")
LABELS["factory"] = ("ededed", "Factory driver work")
LABELS["needs-owner"] = ("e11d21", "PR waits for the owner (set by review.py)")
for _p, _name in ((1, "urgent"), (2, "high"), (3, "medium"), (4, "low")):
    LABELS[f"priority:{_p}"] = ("fef2c0", f"Priority {_p} ({_name})")

OWNER_MAP = {"C": "owner:claude", "L": "owner:local", "C+L": "owner:claude", "O": "owner:human"}
ROW = re.compile(r"^\|\s*(?P<id>(?:F|M\d)-\d+)\s*\|\s*\[(?P<st>.)\]\s*\|\s*(?P<own>[^|]+?)\s*\|"
                 r"\s*(?P<task>[^|]+?)\s*\|(?:\s*(?P<acc>[^|]*?)\s*\|)?\s*$")


def gh(*args: str, check: bool = True) -> str:
    try:
        return ghmod.run(*args)
    except ghmod.GhError:
        if check:
            raise
        return ""


def parse_tasks(path) -> list[dict]:
    rows, section = [], ""
    for line in path.read_text().splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        m = ROW.match(line)
        if m:
            d = m.groupdict()
            d["section"] = section
            rows.append(d)
    return rows


def issue_for(t: dict) -> tuple[str, str, list[str]]:
    tid, own = t["id"], t["own"].strip()
    title = f"{tid}: {re.sub(r'[*`]', '', t['task'])[:110]}"
    labels = [OWNER_MAP.get(own, "owner:claude"), "fx:merged" if t["st"] == "x" else "fx:backlog"]
    labels.append("factory" if tid.startswith("F-") else tid.split("-")[0].lower())
    if own == "O" or "gate" in t["task"].lower():
        labels.append("gate:owner")
    body = (f"**{tid}** · {t['section']} · Owner: `{own}`\n\n"
            f"## Task\n{t['task']}\n\n"
            f"## Acceptance (seed)\n{(t.get('acc') or '_to be written by planner_').strip()}\n\n"
            "_Seeded from TASKS.md. The planner replaces this body with a full card "
            "(docs/tasks/TEMPLATE.md)._")
    return title, body, labels


def seed(repo: str, tasks_path, dry_run: bool = False) -> None:
    tasks = parse_tasks(Path(tasks_path))
    if dry_run:
        for t in tasks:
            title, _, labels = issue_for(t)
            print(f"{title}  [{', '.join(labels)}]")
        print(f"{len(tasks)} issues, {len(LABELS)} labels")
        return
    for name, (color, desc) in LABELS.items():
        gh("label", "create", name, "--repo", repo, "--color", color,
           "--description", desc, "--force")
    existing = json.loads(gh("issue", "list", "--repo", repo, "--state", "all",
                             "--limit", "1000", "--json", "title"))
    have = {e["title"].split(":")[0] for e in existing}
    made = 0
    for t in tasks:
        if t["id"] in have:
            continue
        title, body, labels = issue_for(t)
        args = ["issue", "create", "--repo", repo, "--title", title, "--body", body]
        for lb in labels:
            args += ["--label", lb]
        url = gh(*args).strip()
        print(url)
        if "fx:merged" in labels:
            gh("issue", "close", url, "--reason", "completed", check=False)
        made += 1
    print(f"created {made}, skipped {len(tasks) - made}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Seed fx:* labels and issues from a task board")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--tasks", required=True, help="path to the project's TASKS.md")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    seed(a.repo, a.tasks, a.dry_run)
