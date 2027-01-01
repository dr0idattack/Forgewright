"""Cheap supervisor tick: check the factory with scripts, and wake a fresh Claude only for a new problem.

2026-12-01: most 15-minute supervise ticks found nothing, yet each re-read a 237k-token chat session.
launchd runs this every 15 minutes. It costs no tokens when all is flowing.
"""
import calendar
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the shared scripts in the repo root
import head  # noqa: E402
import localcfg  # noqa: E402
from localcfg import get  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # factory root: logs and state files live there
# repo:state-file pairs, one per lane; the lane's log is the state file's name with review for state (state-x.json: review-x.log)
def parse_repos(text):
    """({repo: state file}, [entries with no state file]): a bad entry once left a lane with no supervision in silence."""
    entries = [p.strip() for p in text.split(",") if p.strip()]
    return dict(p.split(":", 1) for p in entries if ":" in p), [p for p in entries if ":" not in p]


def setting_problems(bad):
    return [f"FACTORY_SUPERVISE_REPOS entry '{p}' has no state file (want repo:state-x.json): that lane is not supervised"
            for p in bad]


REPOS, BAD_REPOS = parse_repos(get("FACTORY_SUPERVISE_REPOS",
                                   "appone:state.json,apptwo:state-apptwo.json,appthree:state-appfour.json"))
OWNER = get("FACTORY_OWNER_LOGIN", "example-owner")
STALE = 30 * 60
LONG_RUN = 60 * 60  # owner 2026-12-03: a builder past an hour may be hung
QUIET = 20 * 60  # PLA-1231: a long builder is hung only with no Cyrus event and no worktree change for this long
QUEUE_MAX = 3 * 3600  # as review.py: a start this old with no session is a killed session, not a queued one
NO_PR_LIMIT = 2  # PLA-1057: sessions that end with no PR, again and again
NO_PR_WINDOW = 6 * 3600
REWAKE = 6 * 3600
OWNER_REWAKE = 24 * 3600
SEEN = os.path.join(HERE, "supervise-seen.json")
LOG = os.path.join(HERE, "supervise.log")
CLAUDE = os.path.expanduser("~/.local/bin/claude")
def workdir(get=localcfg.get):
    """Where a woken supervisor runs: FACTORY_SUPERVISOR_DIR (the factory folder), else the app repo."""
    return os.path.expanduser(get("FACTORY_SUPERVISOR_DIR") or f"~/dev/{localcfg.APP.lower()}")


WORKDIR = workdir()
CYRUS_LOG = os.path.expanduser("~/.cyrus/cyrus.log")
WORKTREES = os.path.expanduser("~/.cyrus/worktrees")

_PROMPT = """You are the factory supervisor, started fresh by supervise.py because a cheap check found these problems:

{problems}

Supervise the factory and keep work flowing. Find the root cause in ~/.cyrus/factory/review.log, state.json and ~/.cyrus/cyrus.log, then fix it yourself: repair red main, do or restart dead fix rounds, merge review-passed PRs once main is green, and patch review.py (source in ~/dev/forgewright, deploy with git pull into ~/.cyrus/factory) with a failing test first in test_review.py when the factory has a gap. For a needs-owner art PR, build a small pose sheet (300 px per pose), check facing (enemies face left) and limbs, and send a targeted Linear round (@{bot} [agent=claude] [model=opus] Round N for PR #X ...) for real faults; leave merging art to the owner. Ask the owner only for money/StoreKit paths, AGENTS.md/CLAUDE.md, or data loss. Forgewright is a public repo: commit there only as the noreply identity in its git config, and never put a private name (project, repo, host, person) or an email in its code, tests or commit text. Read your memory index first, and ~/dev/forgewright/AGENTS.md (the factory's rules and lessons) before you change the factory. Start every PR comment with <!-- factory -->. Report in 2-4 lines: what was stuck and what you did."""
PROMPT = _PROMPT.replace("{bot}", localcfg.BOT)  # the install's tracker handle; {problems} stays to format

RETRO_EVERY = 24 * 3600
LESSONS = get("FACTORY_LESSONS_FILE", "")  # e.g. docs/lessons.md in each lane's repo; empty turns the retro off
RETRO = """You are the {repo} factory's daily retro, started by supervise.py (owner 2026-12-12: the Mac factory learns
from its failures too). Make the factory better at its next issues:

1. Read {lessons} in {owner}/{repo} (main). Read the review comments of the last 24 hours that start with
   `**Adversarial review` and contain `: FAIL` (`gh pr list --repo {owner}/{repo} --state all`), and the fix rounds
   and lane moves in ~/.cyrus/factory/{log}. {trend}
   Failed reviews are not the only failures. Also read, for the last 24 hours:
   - every "main is red" line in {log}, its fix PR and the merged PR that broke main (what did that PR miss?);
   - every "heal:" line and builder session that ended with no PR or with a permission denial (~/.cyrus/logs/<issue>/);
   - supervisor fixes: PR comments and Linear comments that start with "Supervisor" or "<!-- factory -->" and
     were not posted by the review loop, and merges or fix rounds done by hand;
   - owner comments on PRs and issues (comments without `<!-- factory -->`): each owner correction is a lesson.
   Read the lessons files of the other lanes too (the same path in the other repos the factory runs).
   Score of each lessons version (the A/B test on real reviews):
{scores}
   If it says WORSE, revert the last change to {lessons} first, then make a smaller change.
2. Group the findings by cause. A cause seen on two or more issues, or one that cost three or more review rounds,
   is a lesson. A red main, a stuck builder and an owner correction are lessons the first time.
   Skip one-off bugs. A lesson that also fits other lanes goes into their lessons files too (one commit per repo,
   docs only); a lesson about the factory itself (stuck sessions, routing, permissions) goes into code (step 4).
3. Update {lessons}: one short line per lesson with the guard and the PR numbers as evidence. Merge duplicates,
   drop lessons not seen in 30 days or now enforced by a test or a factory check. A lesson about one folder goes to that
   folder's AGENTS.md (with a CLAUDE.md that holds `@AGENTS.md`), not to {lessons}; keep each folder file under 1,500 characters.
   In an Xcode app source folder, add a new folder file only when project.yml already excludes **/AGENTS.md and **/CLAUDE.md
   (else they ship as app resources). Never edit the root AGENTS.md or CLAUDE.md. A lesson that a test or lint check can enforce becomes that check instead. Keep the planner and builder sections together under 2,000 characters (agents see no more).
   Sections: ## For planners, ## For builders, ## For reviewers.
4. When code enforces a lesson better than words, patch forgewright (~/dev/forgewright) with a failing test first,
   push, and `git -C ~/.cyrus/factory pull --ff-only`. Forgewright is a public repo: commit there only as the noreply identity in its git config (git -c user.name=dr0idattack -c user.email=14115150+dr0idattack@users.noreply.github.com if none is set; never borrow another repo's identity), and never put a private name (project, repo, host, person) or an email in its code, tests or commit text.
5. Commit only lessons files and folder AGENTS.md/CLAUDE.md files (docs only) to main of {owner}/{repo} and of any other lane you shared a lesson with, and push. No change, no commit.
Report in 2-4 lines: the fail rate, the red mains and stuck builders, the new or changed lessons and what you enforced in code."""


def retro_lane(repos, lessons, seen, now):
    """The next lane whose daily retro is due (one a pass, so one claude run at a time), or None."""
    if not lessons:
        return None
    for repo in repos:
        last = seen.get("retro:" + repo)
        if last is None or now - last >= RETRO_EVERY:
            seen["retro:" + repo] = now
            return repo
    return None


IDLE_WINDOW = 2 * RETRO_EVERY  # wider than the retro gap, so a late retro misses no work
HOUSEKEEPING = re.compile(r"refreshed Linear token|linear step: |ALARM |heal: killed older duplicate session |"
                          r"heal: \S+ is parked or closed, killed |$")  # says nothing about this lane's own work


def lane_idle(lines, prs, now):
    """True when the lane did nothing a retro can learn from: no PR touched (prs: count, None = check failed) and only
    housekeeping lines in its review log. A line this does not know counts as work. Log stamps have no year."""
    if prs != 0:
        return False
    year = time.localtime(now).tm_year
    for line in lines:
        m = re.match(r"(\d\d-\d\d \d\d:\d\d:\d\d) (.*)", line)
        if not m or HOUSEKEEPING.match(m.group(2)):
            continue
        age = min((now - time.mktime(time.strptime(f"{y}-{m.group(1)}", "%Y-%m-%d %H:%M:%S"))
                   for y in (year, year - 1) if m.group(1)[:5] != "02-29" or calendar.isleap(y)), key=abs, default=0)
        if age < IDLE_WINDOW:
            return False
    return True


def touched_prs(repo, now):
    """How many PRs (any state) changed or got a comment in IDLE_WINDOW; None when gh fails."""
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - IDLE_WINDOW))
    try:
        r = subprocess.run(["gh", "pr", "list", "--repo", f"{OWNER}/{repo}", "--state", "all", "--search",
                            f"updated:>={since}", "--json", "number"], capture_output=True, text=True, timeout=60)
        return len(json.loads(r.stdout)) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def reviewer_lines(rows, now, days=7):
    """Per-reviewer 7-day fail rates for the daily retro prompt, or empty string when none exist."""
    cutoff = now - days * 86400
    by_rev = {}
    for r in rows or ():
        if len(r) < 4 or r[0] < cutoff:
            continue
        n, f = by_rev.get(r[1], (0, 0))
        by_rev[r[1]] = (n + 1, f + (1 if r[3] == "fail" else 0))
    if not by_rev:
        return ""
    return "Reviewer fail rates (7d): " + ", ".join(
        f"{rev} {round(100 * f / n)}% fail ({f}/{n})" for rev, (n, f) in sorted(by_rev.items())
    ) + "."


def retro_prompt(repo, state_file, lessons, trend, scores):
    log = state_file.replace("state", "review", 1).replace(".json", ".log")
    return RETRO.format(repo=repo, owner=OWNER, lessons=lessons, log=log, trend=trend, scores=scores)



REVIEW_QUEUE = 120  # minutes a ready PR may wait behind the running review of its lane
REVIEW_GAP = 15 * 60  # seconds since a lane's last review line in which its queue still counts as moving


def pr_key(p):
    """The issue key in a PR's branch name, or None."""
    m = re.search(r"pla-(\d+)", p["branch"], re.I)
    return f"PLA-{m.group(1)}" if m else None


def find_problems(red, prs, live, log_age, now, no_pr=None, quiet=None, queued=(), reviewing=(), moving=()):
    """Problems a supervisor should look at. red: {repo: main_red}; live: {issue key: builder seconds};
    no_pr: {issue key: sessions today that ended with no PR}; quiet: {issue key: seconds since its last
    Cyrus event or worktree change} (a key not in it counts as quiet); queued: issue keys that wait in the Cyrus
    queue (no builder yet, so not hung); reviewing: issue keys whose PR review runs now;
    moving: repos whose lane started or ended a review lately (reviewed_lately)."""
    # a fix builder at work is not a problem; a hung one shows by its LONG_RUN line
    out = [f"{repo} main is red ({r.get('issue')})" for repo, r in red.items() if r and r.get("issue") not in live]
    busy = set(moving) | {p["repo"] for p in prs if pr_key(p) in reviewing}  # a lane reviews one PR at a time; the others queue
    for p in prs:
        age = int((now - p["updated"]) // 60)
        name = f"{p['repo']}#{p['number']}"
        if age < 30:
            continue
        key = pr_key(p)
        if "needs-owner" in p["labels"]:
            if key in live:
                continue  # a fix round runs on it
            out.append(f"{name} needs the owner (untouched {age} min)")
        elif not key:
            continue  # appthree#71: an owner chat-session branch has no PLA key; review.py never reviews it
        elif not p["isDraft"]:
            # a ready PR waits for green main (reported above) and for its live builder (review.py waits too)
            if not red.get(p["repo"]) and key not in live and key not in reviewing \
                    and not (p["repo"] in busy and age < REVIEW_QUEUE):
                out.append(f"{name} is ready but untouched for {age} min")
        elif key not in live:
            out.append(f"{name} draft untouched {age} min and no live builder for {key}")
    for key, secs in sorted(dict(live).items()):
        if secs >= LONG_RUN and key not in queued and (quiet or {}).get(key, QUIET) >= QUIET:
            out.append(f"{key} builder running {int(secs // 60)} min: may be hung")
    for key, n in sorted((no_pr or {}).items()):
        if n >= NO_PR_LIMIT:
            out.append(f"{key} ended {n} times in 6 h with no PR: builder is stuck")
    if log_age >= STALE:
        out.append(f"review.log and state.json untouched for {int(log_age // 60)} min: factory loop may be dead")
    return out


def loop_age(paths, now):
    """Seconds since review.py last touched any of its files. A quiet run logs nothing but still writes state.json."""
    times = [os.path.getmtime(f) for f in paths if os.path.exists(f)]
    return now - max(times) if times else float("inf")


def new_problems(problems, seen, now):
    """Problems not woken for in the last REWAKE seconds; updates seen. Minute counts do not change the key."""
    fresh = []
    for p in problems:
        key = re.sub(r"\d+ (min|times)", r"N \1", p)
        wait = OWNER_REWAKE if "needs the owner" in p else REWAKE  # the owner answers in hours, not minutes
        if now - seen.get(key, 0) >= wait:
            seen[key] = now
            fresh.append(p)
    return fresh


def no_pr_counts(lines, now):
    """{issue: count} of 'ended with no PR' heal lines in the last NO_PR_WINDOW seconds, for issues with no PR
    reviewed in that window (a fix round ends with no new PR by design). Log stamps have no year."""
    year = time.localtime(now).tm_year
    out, has_pr = {}, set()
    for line in lines:
        m = re.match(r"(\d\d-\d\d \d\d:\d\d:\d\d) (.*)", line)
        if not m or not 0 <= now - time.mktime(time.strptime(f"{year}-{m.group(1)}", "%Y-%m-%d %H:%M:%S")) < NO_PR_WINDOW:
            continue
        has_pr.update(re.findall(r"review PR #\d+ \((PLA-\d+)\)", m.group(2)))
        k = re.match(r"heal: (PLA-\d+) ended with no PR", m.group(2))
        if k:
            out[k.group(1)] = out.get(k.group(1), 0) + 1
    return {k: n for k, n in out.items() if k not in has_pr}


def reviewed_lately(lines, now):
    """True when a lane's log shows a review that started or ended in the last REVIEW_GAP seconds. Between two
    reviews no process sits in a review worktree, yet the queue moves. Log stamps have no year."""
    year = time.localtime(now).tm_year
    for line in lines:
        m = re.match(r"(\d\d-\d\d \d\d:\d\d:\d\d) review (?:job started for )?PR #\d+", line)
        if m and 0 <= now - time.mktime(time.strptime(f"{year}-{m.group(1)}", "%Y-%m-%d %H:%M:%S")) < REVIEW_GAP:
            return True
    return False


def gh_prs(repo):
    r = subprocess.run(["gh", "pr", "list", "--repo", f"{OWNER}/{repo}", "--json",
                        "number,labels,isDraft,updatedAt,headRefName"], capture_output=True, text=True, timeout=60)
    out = []
    for p in json.loads(r.stdout or "[]"):
        t = calendar.timegm(time.strptime(p["updatedAt"], "%Y-%m-%dT%H:%M:%SZ"))
        out.append({"repo": repo, "number": p["number"], "isDraft": p["isDraft"], "updated": t,
                    "labels": [lab["name"] for lab in p["labels"]], "branch": p["headRefName"]})
    return out


def session_starts(lines):
    """{issue: UTC epoch of its last Cyrus 'Starting agent session' line}, for sessions that have not ended since."""
    out = {}
    for line in lines:
        m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\S* .*Starting agent session for issue (PLA-\d+)", line)
        if m:
            out[m.group(2)] = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
            continue
        end = (re.search(r"issue=(PLA-\d+)\}.*Session (?:completed|was stopped)", line)
               or re.search(r"Stopped \d+ sessions? for .*issue (PLA-\d+)", line))
        if end:
            out.pop(end.group(1), None)
    return out


def queued_sessions(lines, now):
    """{issue: seconds waiting} for sessions Cyrus holds in its queue (at maxConcurrentSessions): a
    'Starting agent session' line with no session_started event and no end since. They have no process yet."""
    sid, started = {}, set()
    for line in lines:
        m = re.search(r"\{session=(\w+), issue=(PLA-\d+)\} Starting agent session", line)
        if m:
            sid[m.group(2)] = m.group(1)
            continue
        m = re.search(r"\{session=(\w+),.*\[event:session_started\]", line)
        if m:
            started.add(m.group(1))
    starts = session_starts(lines)
    return {k: now - t for k, t in starts.items() if sid.get(k) not in started and 0 <= now - t < QUEUE_MAX}


def last_events(lines):
    """{issue: UTC epoch of its last Cyrus log line}. A live Claude session logs tool_progress every 30 s."""
    out = {}
    for line in lines:
        m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\S* .*issue=(PLA-\d+)\}", line)
        if m:
            out[m.group(2)] = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
    return out


def worktree_newest(path):
    """Newest file mtime under a worktree (not .git); 0 when there is none. OpenCode logs nothing to Cyrus."""
    newest = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, f)))
            except OSError:
                pass
    return newest


def newest_process_starts(lsof_out, ps_out, now):
    """{issue key: epoch of the newest process start in its worktree}, from `lsof -Fpn` cwd and `ps -o pid=,etime=`
    output. A Codex builder that works in /tmp logs no Cyrus event, but its new tool processes start in the worktree."""
    ages = {}
    for line in ps_out.splitlines():
        m = re.match(r"\s*(\d+)\s+(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)\s*$", line)
        if m:
            d, h, mi, sec = (int(x or 0) for x in m.groups()[1:])
            ages[m.group(1)] = ((d * 24 + h) * 60 + mi) * 60 + sec
    out, pid = {}, None
    for line in lsof_out.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        m = re.search(r"^n.*/\.cyrus/(?:agy-)?worktrees/(PLA-\d+)$", line)
        if m and pid in ages:
            out[m.group(1)] = max(out.get(m.group(1), 0), now - ages[pid])
    return out


def quiet_issues(keys, lines, now, procs=None, activity=None):
    """{issue key: seconds since its last Cyrus event, Linear session activity, worktree change or new worktree process}."""
    events = last_events(lines)
    return {k: max(0, now - max(events.get(k, 0), (procs or {}).get(k, 0), (activity or {}).get(k, 0),
                                worktree_newest(os.path.join(WORKTREES, k)))) for k in keys}


def session_activity(nodes):
    """{issue key: UTC epoch of its newest Linear agent session update}. OpenCode builders post thoughts there only."""
    out = {}
    for n in nodes:
        key = (n.get("issue") or {}).get("identifier")
        if key:
            t = calendar.timegm(time.strptime(n["updatedAt"][:19], "%Y-%m-%dT%H:%M:%S"))
            out[key] = max(out.get(key, 0), t)
    return out


def linear_activity():
    """Newest agent session updates from Linear; {} when Linear cannot answer (the check then works as before)."""
    try:
        cfg = json.load(open(os.path.expanduser("~/.cyrus/config.json")))
        token = next(iter(cfg["linearWorkspaces"].values()))["linearToken"]
        req = urllib.request.Request(
            "https://api.linear.app/graphql",
            data=json.dumps({"query": "{agentSessions(first:50,orderBy:updatedAt){nodes{issue{identifier} updatedAt}}}"}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        return session_activity(json.load(urllib.request.urlopen(req, timeout=30))["data"]["agentSessions"]["nodes"])
    except Exception:
        return {}


def worktree_process_starts(now):
    lsof = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn"], capture_output=True, text=True).stdout
    ps = subprocess.run(["ps", "-axo", "pid=,etime="], capture_output=True, text=True).stdout
    return newest_process_starts(lsof, ps, now)


def cyrus_lines():
    try:
        return subprocess.run(["tail", "-n", "20000", CYRUS_LOG], capture_output=True, text=True).stdout.splitlines()
    except OSError:
        return []


def process_issues():
    """Issue keys whose worktree has a live process."""
    out = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fn"], capture_output=True, text=True).stdout
    return set(re.findall(r"/\.cyrus/(?:agy-)?worktrees/(PLA-\d+)", out))


def lock_waiters(lsof_out, ps_out):
    """Issue keys with a worktree lockf that has no child (lsof -Fpn cwd, ps pid= ppid= comm=): it waits for a lock, not hung."""
    rows = [l.split(None, 2) for l in ps_out.splitlines() if len(l.split()) >= 3]
    parents = {r[1] for r in rows}
    waiting = {r[0] for r in rows if os.path.basename(r[2].strip()) == "lockf" and r[0] not in parents}
    out, pid = set(), None
    for line in lsof_out.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        m = re.search(r"^n.*/\.cyrus/(?:agy-)?worktrees/(PLA-\d+)$", line)
        if m and pid in waiting:
            out.add(m.group(1))
    return out


def review_issues(out):
    """Issue keys with a live process in a review worktree (lsof -Fn cwd output): their review runs now."""
    return set(re.findall(r"/review-worktrees/(PLA-\d+)-", out))


def queued_only(lines, now, with_process):
    """Issue keys that wait in the Cyrus queue with no process in their worktree: no builder runs yet."""
    return set(queued_sessions(lines, now)) - set(with_process)


def held_builders(states):
    """{issue key: 0} for builders review.py still holds in state["agy"]: done but not yet pushed counts as live."""
    return {a["key"]: 0 for a in (st.get("agy") for st in states) if isinstance(a, dict) and a.get("key")}


def live_issues(now, lines):
    """{issue key: seconds since its Cyrus session started} for worktrees with any live process in them.
    Builders such as the Codex app-server run outside the worktree, but their tools and tests run inside it."""
    keys = process_issues()
    starts = session_starts(lines)
    live = {k: max(0, now - starts[k]) if k in starts else 0 for k in keys}
    return {**queued_sessions(lines, now), **live}


def main():
    lock = open(os.path.join(HERE, "supervise.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # a woken supervisor is still at work
    now = time.time()
    red, states = {}, []
    for repo, path in REPOS.items():
        try:
            states.append(json.load(open(os.path.join(HERE, path))))
            red[repo] = states[-1].get("main_red")
        except (OSError, ValueError):
            pass
    prs = [p for repo in REPOS for p in gh_prs(repo)]
    log_age = loop_age([os.path.join(HERE, f) for f in ("review.log", "state.json")], now)
    lines, moving = [], set()
    for repo, path in REPOS.items():
        try:
            with open(os.path.join(HERE, path.replace("state", "review", 1).replace(".json", ".log"))) as f:
                lane_lines = f.read().splitlines()[-3000:]
        except OSError:
            continue
        lines += lane_lines
        if reviewed_lately(lane_lines, now):
            moving.add(repo)
    cyrus = cyrus_lines()
    live = {**held_builders(states), **live_issues(now, cyrus)}
    problems = find_problems(red, prs, live, log_age, now, no_pr_counts(lines, now), quiet_issues(live, cyrus, now, worktree_process_starts(now), linear_activity()),
                             queued_only(cyrus, now, process_issues()) | lock_waiters(
                                 subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn"], capture_output=True, text=True).stdout,
                                 subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True).stdout),
                             review_issues(subprocess.run(["lsof", "-a", "-d", "cwd", "-Fn"], capture_output=True,
                                                          text=True).stdout), moving)
    problems += setting_problems(BAD_REPOS)
    try:
        seen = json.load(open(SEEN))
    except (OSError, ValueError):
        seen = {}
    fresh = new_problems(problems, seen, now)
    lane = None if fresh else retro_lane(REPOS, LESSONS, seen, now)
    json.dump(seen, open(SEEN, "w"))
    if lane:
        return run_retro(lane, now)
    if not fresh:
        return
    stamp = time.strftime("%m-%d %H:%M")
    with open(LOG, "a") as log:
        log.write(f"{stamp} woke for: {'; '.join(fresh)}\n")
    args, stdin = head.command(get("FACTORY_HEAD", "claude"), PROMPT.format(problems="\n".join(f"- {p}" for p in fresh), bot=localcfg.BOT),
                               "opus", ["--permission-mode", "bypassPermissions"], write=True, claude=CLAUDE)
    r = subprocess.run(args, input=stdin, capture_output=True, text=True, cwd=WORKDIR, timeout=3600)
    with open(LOG, "a") as log:
        log.write(f"{time.strftime('%m-%d %H:%M')} report: {(r.stdout or r.stderr).strip()[-1500:]}\n")


def run_retro(repo, now):
    """Wake Claude for one lane's daily retro, with the fail-rate trend and the lessons scores from its state."""
    sys.path.insert(0, os.path.join(HERE, "github"))
    import ghstatus
    state_file = REPOS[repo]
    try:
        with open(os.path.join(HERE, state_file.replace("state", "review", 1).replace(".json", ".log"))) as f:
            idle = lane_idle(f.read().splitlines(), touched_prs(repo, now), now)
    except OSError:
        idle = False
    if idle:
        with open(LOG, "a") as log:
            log.write(f"{time.strftime('%m-%d %H:%M')} daily retro skipped: {repo} had no work in 2 days\n")
        return
    try:
        st = json.load(open(os.path.join(HERE, state_file)))
    except (OSError, ValueError):
        st = {}
    rows = st.get("reviews") or []
    trend = ghstatus.trend_line(ghstatus.review_trend(rows, now))
    scores = ghstatus.score_lines(ghstatus.lessons_scores(rows, st.get("runs") or []), rows)
    rev_line = reviewer_lines(st.get("reviewer_verdicts") or [], now)
    if rev_line:
        scores = f"{scores}\n{rev_line}" if scores else rev_line
    with open(LOG, "a") as log:
        log.write(f"{time.strftime('%m-%d %H:%M')} daily retro: {repo}\n")
    args, stdin = head.command(get("FACTORY_HEAD", "claude"), retro_prompt(repo, state_file, LESSONS, trend, scores),
                               "opus", ["--permission-mode", "bypassPermissions"], write=True, claude=CLAUDE)
    r = subprocess.run(args, input=stdin, capture_output=True, text=True, cwd=WORKDIR, timeout=3600)
    with open(LOG, "a") as log:
        log.write(f"{time.strftime('%m-%d %H:%M')} retro: {(r.stdout or r.stderr).strip()[-1500:]}\n")


if __name__ == "__main__":
    sys.exit(main())
