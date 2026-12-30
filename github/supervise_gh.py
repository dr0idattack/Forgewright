#!/usr/bin/env python3
"""Supervisor for GitHub projects on linuxbox (owner 2026-12-06: "nothing should be stuck ever ... or somehow I
need to know when I'm the holdup"). A systemd timer runs it every 15 minutes:

  github/supervise_gh.py <project>

It checks the board with scripts and costs no tokens while work flows. When a card is stuck it wakes a fresh,
headless Claude to fix it. When the owner is the holdup (a gate card that is ready, or a needs-owner card that
Claude has already looked at) it sends a phone push (phone_push.py), at most every 6 hours for the same list.
"""
import calendar
import fcntl
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the shared scripts in the repo root
import gh_issues  # noqa: E402
import ghstatus
import head
import localcfg
import phone_push
import projectcfg

READY_STUCK = 20 * 60        # fx:ready with an idle lane: the factory should have started it within a few passes
LANE_MOVED = {"fx:plan", "fx:building", "fx:review", "fx:needs-owner", "fx:backlog"}  # stages a lane puts a card in
STAGE_STUCK = 3 * 3600       # fx:plan / fx:building / fx:review untouched this long with no live builder
DEAD_GRACE = 15 * 60         # a builder that ended this recently: the next review.py pass collects it
LOOP_DEAD = 30 * 60          # review.log and state untouched: the factory loop is dead
PASS_STUCK = 60 * 60         # a running review.py pass untouched this long (long acceptance checks can take 30 min)
CLAUDE_FIRST = 60 * 60       # Claude gets an hour on a needs-owner card before the owner is pushed
REWAKE = 3 * 3600            # the same problem wakes Claude at most this often
OWNER_REPUSH = 6 * 3600
PAUSED = 3600               # no tick for this long: the factory was paused (night stop, host switch)
LANE_JOB = {"owner:local": "oc", "owner:claude": "cl", "owner:agy": "agy"}
CLAUDE = os.path.expanduser("~/.local/bin/claude")

PROMPT = """You are the {project} factory supervisor, started fresh by supervise_gh.py on linuxbox because a cheap check
found these problems:

{problems}

Nothing may stay stuck (owner 2026-12-06). Find the root cause in {home}/review.log, {home}/state-{project}.json
and the issue/PR comments on {repo}, then fix it yourself:
- A card stuck in a stage: restart it the way the factory would (labels fx:ready / fx:plan, state lists), or do the
  fix round. If the factory has a gap, patch forgewright (~/dev/forgewright, branch + failing test first in the
  tests/ folder, PR, merge it yourself once the tests pass, then `git -C ~/.forgewright/factory pull`).
  Edit the state file only while holding the lock: fcntl.lockf on {home}/review-{project}.lock.
- A needs-owner card: you are the interface owner and reviewer. Answer plan questions by editing the card and
  setting fx:backlog; decide failed reviews the arbiter calls wrong (comment `merge` on the issue, or set the
  card back to fx:ready with a sharper card); close duplicates. Leave it for the owner only when it is truly
  theirs: a gate card, art or sound taste, money, credentials, deleting data, AGENTS.md or PRD.md. Then post a
  comment that starts with `<!-- factory -->\nOWNER:` and asks one plain question in at most 40 words, for a reader who does not read code, with direct links (`/raw/` for pictures and sound) to what they
  must look at, and the answers they can write (`merge`, or what to change). No technical history,
  and add the label owner:human (it stops this check from waking you for the card again).
Forgewright is a public repo: commit there only as the noreply identity in its git config (git -c user.name=dr0idattack -c user.email=14115150+dr0idattack@users.noreply.github.com if none is set; never borrow another repo's identity), and never put a private name (project, repo, host, person) or an email in its code, tests or commit text. Read ~/dev/forgewright/AGENTS.md before you change forgewright. Never push to main of {repo} except through the factory's own merge. Start every GitHub comment with <!-- factory -->.
Report in 2-4 lines: what was stuck and what you did."""


RETRO_EVERY = 24 * 3600
RETRO = """You are the {project} factory's daily retro, started by supervise_gh.py on linuxbox (owner 2026-12-07: "are we
learning from failures?"). Make the factory better at its next cards:

1. Read {lessons} in {repo} (main) and, for the PRs updated in the last 24 hours, the comments that start with
   `**Adversarial review` and contain `: FAIL`, the plan-review notes, and the cards that changed lane
   (local -> antigravity -> claude) in {home}/review.log. {trend} If the rate did not go down, find which
   lessons did not work and make them sharper, or enforce them in code (step 4).
   Score of each lessons version (the A/B test on real reviews):
{scores}
   If it says costly, weigh the gain against the extra agent time; shorter lessons cost fewer tokens.
   If it says WORSE, revert the last change to {lessons} first (git revert of that commit, in the PR of step 5),
   then make a smaller change. For each kind under "Broken since the last lessons change", find the lesson in
   that change that caused it (git log -p {lessons}) and remove or narrow it. Keep the lessons behind "Fixed".
2. Group the findings by cause. A cause seen on two or more cards, or one that cost three or more review rounds,
   is a lesson. Skip one-off bugs.
3. Update {lessons}: one line per lesson with the guard to apply and the PR numbers as evidence. Merge duplicates,
   drop lessons that have not come back in 30 days or are now enforced by a test or a factory check, and keep the
   file under 2,000 characters (token budget: it goes into every plan prompt). One short line per lesson. Sections: for card writers, for planners, for builders, for reviewers.
4. When a lesson is better enforced by code than by words (a reviewer false positive, a missing factory check, a
   builder rule; Forgewright is a public repo: commit there only as the noreply identity in its git config (git -c user.name=dr0idattack -c user.email=14115150+dr0idattack@users.noreply.github.com if none is set; never borrow another repo's identity), and never put a private name (project, repo, host, person) or an email in its code, tests or commit text.), patch forgewright with a failing test first (PR, merge it yourself once the tests pass, then
   `git -C ~/.forgewright/factory pull`), or add a test to {repo} through a normal card.
5. Open a PR in {repo} that changes only {lessons}, and merge it yourself (docs only). No change, no PR.
Report in 2-4 lines: the fail rate, the new or changed lessons and what you enforced in code."""



def pid_alive(pid):
    """True while the process runs. os.kill(pid, 0) works on Linux and macOS (macOS has no /proc)."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True

def retro_due(seen, now):
    if now - seen.get("retro", 0) < RETRO_EVERY:
        return False
    seen["retro"] = now
    return True


def resumed_at(seen, now):
    """When the factory last resumed: the first tick after a gap of PAUSED or more. Paused hours are not stuck hours."""
    if now - seen.get("tick", 0) >= PAUSED:
        seen["resumed"] = now
    seen["tick"] = now
    return seen["resumed"]


def epoch(stamp):
    return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))


def labels(i):
    return [lb["name"] if isinstance(lb, dict) else lb for lb in i.get("labels", [])]


def deps_open(i, open_numbers):
    return gh_issues.depends_in_body(i.get("body") or "")


def _review_busy(st, now, pass_running=False):
    """True while the single-slot reviewer is working through a queue (active job, just-finished job, or recent review)."""
    job = st.get("review_job")
    if job:
        if pass_running or not job.get("pid") or pid_alive(job["pid"]):
            return True
        done = (job.get("file") or "") + ".done"
        try:
            if os.path.exists(done) and now - os.path.getmtime(done) < DEAD_GRACE:
                return True
        except OSError:
            pass
    last_rev = max((r[0] for r in (st.get("reviews") or []) if isinstance(r, (list, tuple)) and r), default=0)
    return now - last_rev < READY_STUCK


def _lane_busy(st, job, working, pass_running=False):
    """True while a builder lane is actively working (live job or recent card move), so queued fix rounds wait."""
    if not job:
        return False
    if job in working:
        return True
    slots = [s for s in ([st.get(job)] + list(st.get(f"{job}_extra") or ())) if isinstance(s, dict)]
    if not slots:
        return False
    return any(pass_running or not s.get("pid") or pid_alive(s["pid"]) for s in slots)


def _job_ended(job, home=None):
    """Newest mtime of the job log and any Claude session transcript for its worktree, or None if none exist.
    `claude -p` buffers its log until clean exit, so a killed or timed-out session leaves the log at startup."""
    times = []
    log = job.get("log") or ""
    if log:
        try:
            times.append(os.path.getmtime(log))
        except OSError:
            pass
    tree = job.get("tree") or ""
    if tree:
        import re
        sessions = os.path.join(home or os.path.expanduser("~"), ".claude", "projects",
                                re.sub(r"[^A-Za-z0-9]", "-", tree))
        try:
            if os.path.isdir(sessions):
                times += [e.stat().st_mtime for e in os.scandir(sessions) if e.name.endswith(".jsonl")]
        except OSError:
            pass
    return max(times) if times else None


def find_problems(issues, st, live, log_age, now, prefix="DR", pass_running=False, closed=None, resumed=0):
    """(problems for Claude, holdups for the owner). issues: gh issue list JSON (number,title,labels,updatedAt,body).
    closed: {number: closedAt epoch} of recently closed issues; a ready card waits from when its last dependency closed.
    pass_running: a review.py pass holds the lock right now; it collects a builder that just ended (Dec 7).
    resumed: when the factory last resumed; stuck ages count from it (a night stop woke Claude for 4 cards, Dec 12)."""
    log_age = min(log_age, now - resumed)
    problems, owner = [], []
    open_numbers = {i["number"] for i in issues}
    # A lane that moved a card of its own in the last READY_STUCK is working: its ready cards are queued, not stuck.
    # Its job slot is empty between jobs (plan stage, fix plan), which woke Claude for demogame #346/#347.
    # So is a lane that just handed a card on (to review, the owner or back to the backlog): it starts the next card
    # on the next pass (demogame Dec 8: ten ready cards woke Claude minutes after #398 went to review).
    working = {LANE_JOB[x] for i in issues for x in labels(i) if x in LANE_JOB
               and LANE_MOVED & set(labels(i)) and now - epoch(i["updatedAt"]) < READY_STUCK}
    review_busy = _review_busy(st, now, pass_running=pass_running)
    pass_started = st.get("pass_started") or 0
    pass_ended = (st.get("now") or {}).get("at") or 0
    for i in issues:
        lb, n, age = labels(i), i["number"], now - epoch(i["updatedAt"])
        name = f"#{n} {i['title'][:60]}"
        blocked = any(d in open_numbers for d in deps_open(i, open_numbers)) or "(paused)" in i["title"]
        if "gate:owner" in lb:
            carried = gh_issues.carried_over(i.get("body"), [x["title"] for x in issues if "gate:owner" not in labels(x)])
            if not blocked and not carried and "fx:merged" not in lb:
                owner.append(f"{name}: your gate is ready")
            continue
        if "fx:needs-owner" in lb:
            if age >= CLAUDE_FIRST or "owner:human" in lb:  # owner:human: Claude already ruled it the owner's
                owner.append(f"{name}: needs your decision")
            else:
                problems.append(f"{name} is fx:needs-owner: decide it if it is not truly the owner's")
            continue
        if "(paused)" in i["title"].lower() and ("fx:plan" in lb or "fx:plan-review" in lb):
            continue
        job = next((LANE_JOB[x] for x in lb if x in LANE_JOB), None)
        ready_age = min([age, now - resumed] + [now - (closed or {})[d] for d in deps_open(i, open_numbers) if d in (closed or {})])
        if "fx:ready" in lb and not blocked and job and not st.get(job) and job not in working:
            ready_at = now - ready_age
            if pass_running:
                ready_wait = max(0, pass_started - ready_at) if pass_started else 0
            elif pass_started and ready_at >= pass_started and pass_ended > ready_at:
                ready_wait = now - pass_ended
            else:
                ready_wait = ready_age
            if ready_wait >= READY_STUCK:
                problems.append(f"{name} is fx:ready, its lane ({job}) is idle, untouched {int(ready_wait // 60)} min")
        elif any(s in lb for s in ("fx:plan", "fx:plan-review", "fx:building", "fx:review")) and f"{prefix}-{n}" not in live:
            stage = next(s for s in ("fx:plan", "fx:plan-review", "fx:building", "fx:review") if s in lb)
            if stage == "fx:plan" and blocked:
                continue
            if stage == "fx:review" and (review_busy or _lane_busy(st, job, working, pass_running=pass_running)):
                continue
            stage_age = ready_age if stage == "fx:plan" else min(age, now - resumed)
            if stage_age >= STAGE_STUCK:
                problems.append(f"{name} sits in {stage} untouched {int(stage_age // 3600)} h with no live builder")
    for key, job in (("oc", st.get("oc")), ("cl", st.get("cl")), ("agy", st.get("agy"))):
        if job and job.get("pid") and not pass_running and not pid_alive(job['pid']):
            ended = _job_ended(job)
            if ended is not None:
                # A builder that finished after the last pass started could not have been collected by that pass yet;
                # give the next pass DEAD_GRACE from when that pass ended.
                if pass_started and ended >= pass_started:
                    ended = max(ended, pass_ended)
                if now - ended < DEAD_GRACE:
                    continue
            problems.append(f"the {key} lane lists {job.get('key')} as running, but its process {job['pid']} is gone")
    if log_age >= (PASS_STUCK if pass_running else LOOP_DEAD):
        problems.append(f"review.log and the state file are untouched for {int(log_age // 60)} min: the factory loop may be dead")
    return problems, owner


SEEN_META = {"retro", "tick", "resumed", "owner-list"}


def new_problems(problems, seen, now, wait=REWAKE):
    """Problems not woken for in the last `wait` seconds (minute and hour counts do not change the key).
    Once a problem clears on a tick, its throttle clears too, so a new stall on the same card wakes at once."""
    import re
    keys = {re.sub(r"\d+ (min|h)\b", r"N \1", p): p for p in problems}
    for k in list(seen):
        if k not in SEEN_META and k not in keys:
            del seen[k]
    fresh = []
    for key, p in keys.items():
        if now - seen.get(key, 0) >= wait:
            seen[key] = now
            fresh.append(p)
    return fresh


def owner_push(owner, seen, now, brand, repo):
    """One push listing every holdup; again when the list changes, or every OWNER_REPUSH while it stands."""
    if not owner:
        seen.pop("owner-list", None)
        return False
    key = "|".join(sorted(owner))
    last = seen.get("owner-list") or {}
    if last.get("key") == key and now - last.get("at", 0) < OWNER_REPUSH:
        return False
    seen["owner-list"] = {"key": key, "at": now}
    title = f"{brand}: you're the holdup ({len(owner)})"
    return phone_push.push(title, "\n".join(owner), f"https://github.com/{repo}/issues?q=is%3Aopen+label%3Afx%3Aneeds-owner%2Cgate%3Aowner")


def pass_running(home, project):
    """True while a review.py pass holds its lock (fcntl.lockf on review-<project>.lock)."""
    try:
        with open(os.path.join(home, f"review-{project}.lock"), "r+") as f:
            fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.lockf(f, fcntl.LOCK_UN)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def live_keys():
    """Issue keys with a live builder: its worktree path is in the command line (opencode --dir, agy, claude)."""
    import re
    out = subprocess.run(["pgrep", "-af", "worktrees/"], capture_output=True, text=True).stdout
    return {k.upper() for k in re.findall(r"worktrees/([A-Za-z]+-\d+)", out)}


def wake(cfg, prompt, project):
    """Run the head model (head.py; `head` in the project file, default Claude Opus) with full access."""
    args, stdin = head.command(cfg.get("head", "claude"), prompt, "opus", ["--permission-mode", "bypassPermissions"],
                               write=True, claude=CLAUDE, opencode=os.path.expanduser(cfg.get("opencode_bin", "opencode")))
    return subprocess.run(args, input=stdin, capture_output=True, text=True,
                          cwd=os.path.expanduser(f"~/dev/{project}"), timeout=3600)


def main(project):
    cfg = projectcfg.load(project) if hasattr(projectcfg, "load") else {}
    repo = cfg.get("repo") or f"{localcfg.get('FACTORY_OWNER_LOGIN', 'example-owner')}/{project}"
    home = os.path.expanduser(cfg.get("home") or f"~/.forgewright/{project}")
    brand = cfg.get("display_name") or project
    lock = open(os.path.join(home, "supervise.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # a woken supervisor is still at work
    now = time.time()
    state_path = os.path.join(home, f"state-{project}.json")
    try:
        st = json.load(open(state_path))
    except (OSError, ValueError):
        st = {}
    r = subprocess.run(["gh", "issue", "list", "--repo", repo, "--state", "open", "--limit", "1000",
                        "--json", "number,title,labels,updatedAt,body"], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return 0  # GitHub down: the next tick tries again
    issues = json.loads(r.stdout or "[]")
    r = subprocess.run(["gh", "issue", "list", "--repo", repo, "--state", "closed", "--limit", "50",
                        "--json", "number,closedAt"], capture_output=True, text=True, timeout=120)
    closed = {c["number"]: epoch(c["closedAt"]) for c in json.loads(r.stdout or "[]") if c.get("closedAt")} \
        if r.returncode == 0 else {}
    times = [os.path.getmtime(f) for f in (os.path.join(home, "review.log"), state_path) if os.path.exists(f)]
    log_age = now - max(times) if times else float("inf")
    seen_path = os.path.join(home, "supervise-seen.json")
    try:
        seen = json.load(open(seen_path))
    except (OSError, ValueError):
        seen = {}
    problems, owner = find_problems(issues, st, live_keys(), log_age, now, cfg.get("key_prefix") or "DR",
                                    pass_running=pass_running(home, project), closed=closed,
                                    resumed=resumed_at(seen, now))
    pushed = owner_push(owner, seen, now, brand, repo)
    fresh = new_problems(problems, seen, now)
    lessons = cfg.get("lessons_file")
    retro = bool(lessons) and not fresh and retro_due(seen, now)
    tmp_seen = seen_path + ".tmp"
    with open(tmp_seen, "w") as fh:
        json.dump(seen, fh)
    os.replace(tmp_seen, seen_path)
    log = open(os.path.join(home, "supervise.log"), "a")
    stamp = time.strftime("%m-%d %H:%M")
    if pushed:
        log.write(f"{stamp} pushed owner: {'; '.join(owner)}\n")
    if retro:
        log.write(f"{stamp} daily retro\n")
        log.flush()
        trend = ghstatus.trend_line(ghstatus.review_trend(st.get("reviews") or [], now))
        rows = st.get("reviews") or []
        scores = ghstatus.score_lines(ghstatus.lessons_scores(rows, st.get("runs") or []), rows)
        r = wake(cfg, RETRO.format(project=project, home=home, repo=repo, lessons=lessons, trend=trend,
                                   scores=scores), project)
        log.write(f"{time.strftime('%m-%d %H:%M')} retro: {(r.stdout or r.stderr).strip()[-1500:]}\n")
        return 0
    if not fresh:
        return 0
    log.write(f"{stamp} woke for: {'; '.join(fresh)}\n")
    log.flush()
    r = wake(cfg, PROMPT.format(problems="\n".join(f"- {p}" for p in fresh), project=project, home=home, repo=repo), project)
    log.write(f"{time.strftime('%m-%d %H:%M')} report: {(r.stdout or r.stderr).strip()[-1500:]}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "demogame"))
