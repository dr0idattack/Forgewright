"""GitHub Issues backend: `gh` wrapper for issues and the `fx:*` label state machine.

Pure state functions are at the bottom and unit-tested in test_gh_issues.py.
See docs/archive/backends-plan.md (step 2)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field

GH = shutil.which("gh") or "gh"


class GhError(RuntimeError):
    pass


def run(*args: str, input: str | None = None, timeout: int = 120) -> str:
    try:
        r = subprocess.run([GH, *args], capture_output=True, text=True, input=input, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GhError(f"gh {' '.join(args[:4])}: timed out after {timeout}s") from exc
    if r.returncode != 0:
        raise GhError(f"gh {' '.join(args[:4])}: {r.stderr.strip()}")
    return r.stdout


@dataclass
class Issue:
    number: int
    title: str
    body: str
    state: str                       # OPEN / CLOSED
    labels: list[str] = field(default_factory=list)

    @property
    def task_id(self) -> str:
        return self.title.split(":", 1)[0].strip()

    def has(self, label: str) -> bool:
        return label in self.labels

    def with_prefix(self, prefix: str) -> list[str]:
        return [lb for lb in self.labels if lb.startswith(prefix)]


def list_issues(repo: str, state: str = "open") -> list[Issue]:
    out = run("issue", "list", "--repo", repo, "--state", state, "--limit", "1000",
              "--json", "number,title,body,state,labels")
    return [Issue(i["number"], i["title"], i["body"] or "", i["state"],
                  [lb["name"] for lb in i["labels"]]) for i in json.loads(out)]


def edit_labels(repo: str, number: int, add: list[str] = (), remove: list[str] = ()) -> None:
    args = ["issue", "edit", str(number), "--repo", repo]
    for lb in add:
        args += ["--add-label", lb]
    for lb in remove:
        args += ["--remove-label", lb]
    if len(args) > 5:
        run(*args)


def comment(repo: str, number: int, body: str) -> None:
    run("issue", "comment", str(number), "--repo", repo, "--body-file", "-", input=body)


def set_body(repo: str, number: int, body: str) -> None:
    run("issue", "edit", str(number), "--repo", repo, "--body-file", "-", input=body)


# ---- label state machine ----


# state label -> stage that acts on it
STAGE_FOR = {
    "fx:merging": "merge",
    "fx:approved": "merge",
    "fx:review": "review",
    "fx:building": "build",      # resume an interrupted build
    "fx:ready": "build",
    "fx:plan-review": "plan_review",
    "fx:plan": "plan",
}
# pick order: finish work in flight before starting new work
PRIORITY = list(STAGE_FOR)
# states the driver never picks up on its own
IDLE = {"fx:backlog", "fx:merged", "fx:blocked", "fx:needs-owner", "fx:paused"}
ALL_STATES = set(STAGE_FOR) | IDLE

DEPENDS = re.compile(r"[Dd]epends on:?\s*((?:#\d+[\s,]*(?:and\s*)?)+)")
MILESTONE = re.compile(r"^m(\d+)$")


@dataclass
class Action:
    issue: Issue
    stage: str | None            # None = nothing to do
    reason: str


def state_of(issue: Issue) -> str | None:
    states = [lb for lb in issue.labels if lb in ALL_STATES]
    if len(states) != 1:
        return None
    return states[0]


def depends_in_body(body: str) -> list[int]:
    return list(dict.fromkeys(int(n) for m in DEPENDS.finditer(body or "") for n in re.findall(r"#(\d+)", m.group(1))))


def depends_on(issue: Issue) -> list[int]:
    return depends_in_body(issue.body)


def decide(issue: Issue, open_numbers: set[int]) -> Action:
    """What the driver would do with this issue right now."""
    if issue.state != "OPEN":
        return Action(issue, None, "closed")
    st = state_of(issue)
    if st is None:
        fx = [lb for lb in issue.labels if lb.startswith("fx:")]
        return Action(issue, None, f"bad state labels {fx} (need exactly one)")
    if st in IDLE:
        return Action(issue, None, f"idle ({st})")
    if issue.has("owner:human") and st != "fx:approved":
        return Action(issue, None, "owner:human task; waiting for owner")
    blockers = [n for n in depends_on(issue) if n in open_numbers]
    if blockers:
        return Action(issue, None, "waiting on " + ", ".join(f"#{n}" for n in blockers))
    return Action(issue, STAGE_FOR[st], st)


def sort_key(a: Action) -> tuple[int, int, int]:
    st = state_of(a.issue)
    prio = PRIORITY.index(st) if st in PRIORITY else len(PRIORITY)
    ms = [int(m.group(1)) for lb in a.issue.labels if (m := MILESTONE.match(lb))]
    factory_first = -1 if a.issue.has("factory") else (ms[0] if ms else 99)
    return (prio, factory_first, a.issue.number)


def plan(issues: list[Issue]) -> list[Action]:
    """All actions, actionable ones first in pick order."""
    open_numbers = {i.number for i in issues if i.state == "OPEN"}
    acts = [decide(i, open_numbers) for i in issues]
    ready = sorted((a for a in acts if a.stage), key=sort_key)
    idle = sorted((a for a in acts if not a.stage), key=lambda a: a.issue.number)
    return ready + idle


def transition(issue: Issue, new_state: str) -> tuple[list[str], list[str]]:
    """Labels to add/remove to move `issue` to `new_state`."""
    assert new_state in ALL_STATES, new_state
    remove = [lb for lb in issue.labels if lb in ALL_STATES and lb != new_state]
    add = [] if issue.has(new_state) else [new_state]
    return add, remove



# ---- tracker: GitHub Issues in the Linear issue shape review.py reads ----
# docs/archive/backends-plan.md step 2. Keys are "<PREFIX>-<number>" (e.g. DR-59); a key is also the issue id.

FACTORY_MARK = "<!-- factory -->"
BACKLOG = {"fx:backlog", "fx:paused"}
UNSTARTED = {"fx:plan", "fx:plan-review", "fx:ready"}
STARTED = {"fx:building", "fx:review", "fx:approved", "fx:merging", "fx:blocked", "fx:needs-owner"}
NOT_DELEGATED = BACKLOG | {"fx:needs-owner", "fx:blocked"}
ISSUE_FIELDS = "number,title,body,labels,state,stateReason,createdAt,updatedAt,comments"


def state_type(labels, state="OPEN", reason=None):
    """Linear state type (backlog/unstarted/started/completed/canceled) for a GitHub issue."""
    if state != "OPEN":
        return "canceled" if (reason or "").upper() == "NOT_PLANNED" else "completed"
    fx = set(labels) & ALL_STATES
    if fx & STARTED:
        return "started"
    if fx & UNSTARTED:
        return "unstarted"
    return "backlog"


def priority_of(labels):
    for lb in labels:
        m = re.fullmatch(r"priority:([1-4])", lb)
        if m:
            return int(m.group(1))
    return 0


def remove_dependency(body, number):
    """Drop #number from the body's `Depends on:` line (the line goes when it is empty)."""
    out = []
    for line in body.splitlines():
        m = DEPENDS.search(line)
        if m and f"#{number}" in m.group(1):
            rest = [n for n in re.findall(r"#(\d+)", m.group(1)) if n != str(number)]
            if not rest:
                continue
            line = line[:m.start(1)] + ", ".join(f"#{n}" for n in rest) + line[m.end(1):]
        out.append(line)
    return "\n".join(out) + ("\n" if body.endswith("\n") else "")


class GitHubTracker:
    """The tracker operations review.py needs, on GitHub Issues with `fx:*` state labels."""

    def __init__(self, repo, prefix, bot_id="factory", owner_id="", gh_run=run):
        self.repo, self.prefix, self.bot_id, self.owner_id, self.gh = repo, prefix, bot_id, owner_id, gh_run

    # keys
    def key(self, number):
        return f"{self.prefix}-{number}"

    def number(self, key):
        m = re.fullmatch(rf"(?:{re.escape(self.prefix)}-|#)?(\d+)", str(key).strip())
        if not m:
            raise ValueError(f"not a {self.prefix} issue key: {key}")
        return m.group(1)

    # reads
    def _view(self, key):
        return json.loads(self.gh("issue", "view", self.number(key), "--repo", self.repo, "--json", ISSUE_FIELDS))

    def _labels(self, raw):
        return [lb["name"] for lb in raw.get("labels", [])]

    def _comment(self, c):
        body = c.get("body") or ""
        login = (c.get("author") or {}).get("login") or ""
        uid = self.bot_id if FACTORY_MARK in body else login
        rest = body.replace(FACTORY_MARK, "", 1).strip()
        if body.lstrip().startswith(FACTORY_MARK) and rest.split("\n", 1)[0].strip().lower() == "merge":
            uid, body = login, rest  # the supervisor's merge decision: marked like every comment, acts as the owner's
        return {"id": c.get("id") or c.get("url"), "body": body, "createdAt": c.get("createdAt"),
                "parent": None, "user": {"id": uid, "name": login}}

    def normalize(self, raw, dep_states=None):
        """A GitHub issue as the Linear node review.py reads. dep_states: issue number -> state type."""
        labels = self._labels(raw)
        st = state_type(labels, raw.get("state", "OPEN"), raw.get("stateReason"))
        key = self.key(raw["number"])
        body = raw.get("body") or ""
        deps = depends_on(Issue(raw["number"], raw["title"], body, raw.get("state", "OPEN"), labels))
        rel = [{"id": f"{key}<-#{n}", "type": "blocks",
                "issue": {"identifier": self.key(n), "state": {"type": (dep_states or {}).get(n, "completed")}}}
               for n in deps]
        delegated = (st in ("unstarted", "started") and "owner:human" not in labels
                     and not set(labels) & NOT_DELEGATED)
        return {"id": key, "identifier": key, "number": raw["number"], "title": raw["title"], "description": body,
                "priority": priority_of(labels), "state": {"type": st},
                "delegate": {"id": self.bot_id} if delegated else None,
                "labels": labels, "createdAt": raw.get("createdAt"), "updatedAt": raw.get("updatedAt"),
                "children": {"nodes": []}, "inverseRelations": {"nodes": rel},
                "comments": {"nodes": [self._comment(c) for c in raw.get("comments") or []]}}

    def factory_issues(self):
        raws = json.loads(self.gh("issue", "list", "--repo", self.repo, "--state", "open", "--limit", "300",
                                  "--json", ISSUE_FIELDS))
        open_states = {r["number"]: state_type(self._labels(r)) for r in raws}
        return [self.normalize(r, open_states) for r in raws]

    def issue(self, key):
        raw = self._view(key)
        deps = depends_on(Issue(raw["number"], raw["title"], raw.get("body") or "", "OPEN", []))
        dep_states = {n: self.issue_state(self.key(n)) or "completed" for n in deps}
        return self.normalize(raw, dep_states)

    def issue_state(self, key):
        try:
            raw = self._view(key)
        except (GhError, ValueError):
            return None
        return state_type(self._labels(raw), raw.get("state", "OPEN"), raw.get("stateReason"))

    def issue_comments(self, issue_id, last=50):
        return self.issue(issue_id)["comments"]["nodes"][-last:]

    # writes
    def comment(self, issue_id, body):
        if FACTORY_MARK not in body:
            body = f"{FACTORY_MARK}\n{body}"
        self.gh("issue", "comment", self.number(issue_id), "--repo", self.repo, "--body-file", "-", input=body)

    def set_state(self, issue_id, new_state):
        raw = self._view(issue_id)
        labels = self._labels(raw)
        add, remove = transition(Issue(raw["number"], raw["title"], "", "OPEN", labels), new_state)
        self._edit_labels(raw, add, remove)

    def _edit_labels(self, raw, add, remove):
        args = ["issue", "edit", str(raw["number"]), "--repo", self.repo]
        for lb in add:
            args += ["--add-label", lb]
        for lb in remove:
            args += ["--remove-label", lb]
        if len(args) > 5:
            self.gh(*args)

    def swap_label(self, issue_id, old, new):
        raw = self._view(issue_id)
        labels = self._labels(raw)
        self._edit_labels(raw, [new] if new not in labels else [], [old] if old in labels else [])

    def set_description(self, issue_id, desc, unassign=False, to_todo=False):
        """unassign has no meaning without Cyrus delegation; to_todo moves the issue back to fx:ready."""
        self.gh("issue", "edit", self.number(issue_id), "--repo", self.repo, "--body-file", "-", input=desc)
        if to_todo:
            self.set_state(issue_id, "fx:ready")

    def delegate_to_factory(self, issue_id, desc):
        """Linear: description + delegate to the bot (Cyrus starts). Here: description + fx:building
        (the launcher, plan step 3, starts the builder)."""
        self.set_description(issue_id, desc)
        self.set_state(issue_id, "fx:building")

    def remove_relation(self, relation_id):
        key, _, dep = relation_id.partition("<-#")
        raw = self._view(key)
        new = remove_dependency(raw.get("body") or "", int(dep))
        if new != (raw.get("body") or ""):
            self.set_description(key, new)

    def create_issue(self, title, description, priority=None):
        state = "fx:ready" if priority == 1 else "fx:plan"
        args = ["issue", "create", "--repo", self.repo, "--title", title, "--body-file", "-",
                "--label", state, "--label", "owner:local"]
        if priority:
            args += ["--label", f"priority:{priority}"]
        url = self.gh(*args, input=description).strip()
        return self.key(url.rstrip("/").rsplit("/", 1)[-1])

    def close_issue(self, key, body):
        self.comment(key, body)
        self.set_state(key, "fx:merged")
        self.gh("issue", "close", self.number(key), "--repo", self.repo, "--reason", "completed")

    def upload(self, path):
        raise NotImplementedError("GitHub backend has no file upload; link the file on the PR branch instead")


def carried_over(body: str, titles: list[str]) -> list[str]:
    """Titles of open issues that name one of this gate's dependencies ("carried over from DR-335", "#335 follow-up").
    A dependency can close with its work moved to a new card; the gate is not ready until that card closes too."""
    deps = [str(n) for n in depends_in_body(body or "")]
    if not deps:
        return []
    names = re.compile(r"(?:#|\bDR-)(?:%s)\b" % "|".join(deps))
    return [t for t in titles if names.search(t or "")]
