#!/usr/bin/env python3
"""Example Factory status page: http://127.0.0.1:3457 (local only, refreshes every 5 s)."""
import datetime
import calendar, html, json, os, re, secrets, subprocess, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

ACTION_TOKEN = secrets.token_hex(16)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the shared scripts in the repo root
import localcfg  # noqa: E402
from localcfg import get  # noqa: E402

REPO = get("FACTORY_REPO", "owner/repo")
REPOS = [r for r in get("FACTORY_REPORT_REPOS", REPO).split(",") if r]  # every project the page covers

LANE_STATES = dict(p.strip().split(":", 1) for p in get("FACTORY_SUPERVISE_REPOS", REPO.split("/")[-1] + ":state.json").split(",")
                   if ":" in p)  # {repo name: state file}

HOME = Path.home() / ".cyrus"
FACTORY = HOME / "factory"
_LD = "com." + localcfg.PRIMARY.lower()  # launchd label prefix
SERVICES = [f"{_LD}.cyrus", f"{_LD}.factory.tunnel", f"{_LD}.factory.review", f"{_LD}.factory.nightly"]
# (executable path must contain, allowed first arguments or () for any, agent name).
# Codex: match the native binary only (its node wrapper is named "node"), so one row per session.
KINDS = [("claude-agent-sdk", (), "claude"), ("agy", (), "antigravity"),
         ("codex", ("exec", "app-server"), "codex"), ("opencode", ("run",), "opencode"), ("grok", (), "grok")]


WORKTREE = re.compile(r"/(?:worktrees|agy-worktrees|grok-worktrees|factory/review-worktrees)/(PLA-\d+)")


def issue_of(cwd):
    m = WORKTREE.search(cwd or "")
    return m.group(1) if m else ""


def agents(ps_text, cwd_of, tree_text=""):
    """Rows of running agent processes from `ps -axo pid,etime,command` output.
    tree_text is `ps -axo pid,ppid,command`; when the agent's own cwd is not a worktree,
    the first child (in tree order) whose cwd is a worktree gives the issue."""
    rows = []
    for line in ps_text.splitlines()[1:]:
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, elapsed, cmd = parts
        words = cmd.split()
        exe, arg = words[0], (words[1] if len(words) > 1 else "")
        kind = next((k for needle, sub, k in KINDS
                     if (needle in exe if "/" in needle or "-" in needle else os.path.basename(exe) == needle)
                     and (not sub or arg in sub)), None)
        if not kind and os.path.basename(exe) != "claude":
            continue
        if "/.codex/packages/app-server-daemon/" in exe:  # the Codex desktop app's service, not factory work
            continue
        cwd = cwd_of(pid)
        planning = "/review-worktrees/plan-" in (cwd or "")  # the factory's local-plan step (Claude, read-only)
        if not kind and not issue_of(cwd) and not planning:  # the owner's claude session has no worktree cwd
            continue
        kind = kind or "claude"
        issue, where = issue_of(cwd), cwd or ""
        if not issue:
            for child, _ in descendants(tree_text, pid):
                child_cwd = cwd_of(child)
                if issue_of(child_cwd):
                    issue, where = issue_of(child_cwd), child_cwd
                    break
        role = "plan" if planning else ("review" if "/factory/review-worktrees/" in where else "build")
        if kind == "opencode" and where == str(FACTORY):  # factory probes and local plans
            issue = "-"
            role = "probe" if "Reply with: ok" in cmd else "plan"
        if kind in ("antigravity", "grok") and "reply with: ok" in cmd.lower():  # factory health probe, not work
            issue, role = "-", "probe"
        if kind == "grok" and not issue:  # the owner's own Grok session, not factory work
            continue
        rows.append({"pid": pid, "agent": kind, "issue": issue, "elapsed": elapsed, "role": role,
                     "model": model_of(words)})
    return rows


def model_of(words):
    """The value after --model or -m in a command's words, or ''."""
    for flag in ("--model", "-m"):
        if flag in words and words.index(flag) + 1 < len(words):
            return words[words.index(flag) + 1]
    return ""


def descendants(ps_text, pid):
    """(pid, command) of every process below pid, from `ps -axo pid,ppid,command` output."""
    kids = {}
    for line in ps_text.splitlines()[1:]:
        parts = line.split(None, 2)
        if len(parts) == 3:
            kids.setdefault(parts[1], []).append((parts[0], parts[2]))
    out, todo = [], [pid]
    while todo:
        for child in kids.get(todo.pop(0), []):
            out.append(child)
            todo.append(child[0])
    return out


def short(text, n=300):
    return " ".join((text or "").split())[:n]


def opencode_steps(rows):
    """Readable steps from opencode session_message data rows, oldest first."""
    steps = []
    for row in rows:
        try:
            content = json.loads(row).get("content", [])
        except ValueError:
            continue
        for c in content:
            if c.get("type") == "reasoning" and c.get("text", "").strip():
                steps.append("think: " + short(c["text"]))
            elif c.get("type") == "text" and c.get("text", "").strip():
                steps.append("say: " + short(c["text"]))
            elif c.get("type") == "tool":
                st = c.get("state", {})
                inp = st.get("input")
                inp = inp.get("command") or json.dumps(inp) if isinstance(inp, dict) else inp
                line = f"{c.get('name')} [{st.get('status')}]: {short(str(inp or ''), 200)}"
                out = " ".join(x.get("text", "") for x in st.get("content", []) if isinstance(x, dict)).strip()
                steps.append(line + (f"\n  -> {out[-300:]}" if out else ""))
    return steps


OPENCODE_DB = Path.home() / ".local/share/opencode/opencode.db"


def opencode_recent(directory, n=12):
    q = ("select data from session_message where session_id=(select id from session_v2 where directory=? "
         "order by time_updated desc limit 1) order by seq desc limit ?")
    try:
        import sqlite3
        db = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=2)
        rows = [r[0] for r in db.execute(q, (directory, n))][::-1]
        db.close()
        return opencode_steps(rows)
    except Exception as ex:
        return [f"(opencode db: {ex})"]


def run(*args, timeout=10):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        return f"({e})"


def cwd_of(pid):
    out = run("lsof", "-a", "-p", pid, "-d", "cwd", "-Fn")
    return next((l[1:] for l in out.splitlines() if l.startswith("n")), "")


def tail(path, n=6):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 20000))
            lines = f.read().decode(errors="replace").splitlines()
        return "\n".join(l[:200] for l in lines if l.strip())[-1500:].splitlines()[-n:]
    except OSError:
        return []


def card_line(lines):
    """One readable line for an agent card from a Cyrus session log: the last response text, or the last tool with its
    description, command or first plain parameter (never a raw "- **timeout**" or "[object Object]" line)."""
    params, last = {}, ""
    for line in lines:
        line = line.rstrip()
        m = re.match(r"#+ [\d:]+ - Tool: (\S+)", line)
        if m:
            params, last = {}, m.group(1)
            continue
        if re.match(r"#+ [\d:]+ - ", line):
            params, last = {}, ""
            continue
        p = re.match(r"- \*\*(\w+)\*\*: (.*)", line)
        if p and last:
            if "[object Object]" not in p.group(2):
                params.setdefault(p.group(1), p.group(2))
            continue
        if line and not last and not line.startswith(("-", "#", "`")):
            params = {"_text": line}
    if last:
        val = params.get("description") or params.get("command") or next(
            (v for k, v in params.items() if k not in ("timeout", "max_results")), "")
        return f"{last}: {val}" if val else last
    return params.get("_text", "")


def latest_log(row):
    if row["agent"] == "antigravity":
        return HOME / "agy-worktrees" / f"{row['issue']}-agy.log"
    if row["agent"] == "grok":
        return HOME / "grok-worktrees" / f"{row['issue']}-grok.log"
    logs = sorted((HOME / "logs" / row["issue"]).glob("session-*.md"), key=os.path.getmtime)
    return logs[-1] if logs else None


_prs = {"at": 0, "text": "", "list": [], "err": ""}


def pr_line(pr, status):
    """One Open PRs row: number, title, labels, mergeable state (and draft) and the latest factory review status."""
    labels = ",".join(label["name"] for label in pr.get("labels", []))
    draft = " \u00b7 draft" if pr.get("isDraft") else ""
    return f"#{pr['number']} {pr['title']}  [{labels}] {pr['mergeable']}{draft} \u00b7 review: {status or 'none'}"


def pr_status(sha, repo=None):
    """'state description' of the newest factory review commit status on sha, or ''."""
    from review import STATUS
    jq = f'(map(select(.context=="{STATUS}"))|first) // empty | "\\(.state) \\(.description)"'
    return run("gh", "api", f"repos/{repo or REPO}/commits/{sha}/statuses", "--jq", jq).strip()


def prs():
    if time.time() - _prs["at"] > 60:
        out, found = "", []
        try:
            for repo in REPOS:
                out = run("gh", "pr", "list", "-R", repo, "--json", "number,title,labels,mergeable,isDraft,headRefOid")
                found += [({**pr, "repo": repo}, pr_status(pr["headRefOid"], repo)) for pr in json.loads(out)]
            _prs["list"] = found
            _prs["text"] = "\n".join(pr_line(pr, status) for pr, status in _prs["list"])
            _prs["err"] = ""
        except (ValueError, KeyError, TypeError):  # never show an old list as current
            _prs.update(list=[], text=out, err=out.strip() or "gh pr list failed")
        _prs["at"] = time.time()
    return _prs["text"].strip() or "none"


def model_states(st, now, models):
    """[(model, text)]: ok, down until HH:MM, or not checked, from the factory's model health in state.json."""
    down, probed = st.get("model_down", {}), st.get("model_probed", {})
    out = []
    for m in models:
        if down.get(m, 0) > now:
            out.append((m, "down until " + time.strftime("%a %H:%M" if down[m] - now > 43200 else "%H:%M", time.localtime(down[m]))))
        else:
            out.append((m, "ok" if m in probed else "not checked"))
    return out


def lane_model_health(lanes):
    """Model health from every lane's state: per model, the lane with the newest probe decides."""
    down, probed = {}, {}
    for st in lanes:
        for m, t in (st.get("model_probed") or {}).items():
            if t > probed.get(m, -1):
                probed[m] = t
                down.pop(m, None)
                if m in (st.get("model_down") or {}):
                    down[m] = st["model_down"][m]
    return {"model_down": down, "model_probed": probed}


def agy_queue(st, now):
    """Queue text for Antigravity: the outage end while the factory waits for a quota reset, else the job."""
    if st.get("agy_down_until", 0) > now:
        return "Antigravity: out of quota until " + time.strftime("%Y-%m-%d %H:%M", time.localtime(st["agy_down_until"]))
    return "Antigravity: " + ((st.get("agy") or {}).get("key") or "idle")


def service_pill(name, state):
    """A service pill. Owner 2026-12-07 (UI smells): a dot only when the service is down; running or waiting is normal."""
    dot = '<i class="dot off"></i>' if state == "off" else ""
    return f'<span class="pill">{dot}{html.escape(name)}</span>'


def builder_dot(tone):
    return '<i class="dot off"></i>' if tone == "bad" else '<i class="dot blank"></i>'  # blank keeps the grid column


def tests_heading(runs):
    return f"<h2>Tests running · {len(runs)}</h2>" if runs else ""


def services():
    listed = run("launchctl", "list")
    out = []
    for s in SERVICES:
        line = next((l for l in listed.splitlines() if l.endswith(s)), None)
        pid = line.split()[0] if line else None
        up = bool(pid and pid != "-")
        scheduled = s.endswith(("review", "nightly"))
        out.append((s.split(".")[-1], "on" if up else ("idle" if line and scheduled else "off"),
                    "running" if up else ("waits for timer" if line and scheduled else "not loaded")))
    return out


def active_trees(changed, now, shown=(), window=600):
    """Worktrees changed in the last `window` seconds that no agent row names, with minutes since the change."""
    return sorted((issue, int(now - t) // 60) for issue, t in changed.items()
                  if issue not in shown and now - t <= window)


def worktree_changes():
    """Newest change per Cyrus worktree: the last commit or an uncommitted file's mtime."""
    out = {}
    for d in (Path.home() / ".cyrus/worktrees").glob("PLA-*"):
        times = []
        for line in run("git", "-C", str(d), "status", "--porcelain").splitlines():
            f = d / line[3:].strip().strip('"')
            try:
                times.append(f.stat().st_mtime)
            except OSError:
                pass
        ct = run("git", "-C", str(d), "log", "-1", "--format=%ct").strip()
        if ct.isdigit():
            times.append(int(ct))
        if times:
            out[d.name] = max(times)
    return out


def bench_tone(score):
    if score == "5/5":
        return "good"
    return "warn" if score[:1].isdigit() else "bad"


def bench_grid(rows):
    """(tasks, [(model, [(score, secs, tone) or None per task])]), keeping the latest result per model and task."""
    cell, models, tasks = {}, [], []
    for r in rows:
        models += [r["model"]] if r["model"] not in models else []
        tasks += [r["task"]] if r["task"] not in tasks else []
        cell[(r["model"], r["task"])] = (r["score"], r["secs"], bench_tone(r["score"]))
    return tasks, [(m, [cell.get((m, t)) for t in tasks]) for m in models]


def bench_rows(path=None):
    rows = []
    try:
        for line in (path or FACTORY / "bench.jsonl").read_text().splitlines():
            rows.append(json.loads(line))
    except (OSError, ValueError):
        pass
    return rows


def log_lines(path, size=200_000):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - size))
            return f.read().decode(errors="replace").splitlines()
    except OSError:
        return []


def supervisor_entries(lines, n=8):
    """supervise.log entries, newest first. An entry starts with "MM-DD HH:MM"; a report may span lines."""
    entries = []
    for line in lines:
        if re.match(r"\d\d-\d\d \d\d:\d\d ", line) or not entries:
            entries.append(line)
        elif line.strip():
            entries[-1] += "\n" + line
    return entries[::-1][:n]


def gate_state(st, review_lines):
    """(value, detail, tone) of the lane's newest main gate, from the lane state; its start time is in the review log."""
    gate, red, checked = st.get("main_gate"), st.get("main_red"), st.get("main_checked")
    sha = (gate or red or {}).get("sha") or checked
    if not sha:
        return ("none", "no run yet", "idle")
    start = next((l for l in reversed(review_lines) if f"started main gate on {sha[:9]}" in l), "")
    detail = sha[:8] + (f" · {start.split()[1][:5]}" if start else "")
    if gate:
        return ("running", detail, "warn")
    if red:
        return ("FAIL", detail, "bad")
    return ("timed out", detail, "bad") if st.get("main_timeout_sha") == checked else ("PASS", detail, "good")


def gate_overview(lanes):
    """The main gate tile for every project: the worst state, and the projects in it."""
    for value, tone in (("FAIL", "bad"), ("timed out", "bad"), ("running", "warn")):
        names = [x["name"] for x in lanes if x["gate"][0] == value]
        if names:
            return (value, ", ".join(names), tone)
    n = sum(1 for x in lanes if x["gate"][0] == "PASS")
    return ("PASS", f"{n} project{'s' if n > 1 else ''}", "good") if n else ("none", "no run yet", "idle")


def project_lanes(repos, states, folder):
    """Per repo: its project name, state, review log and main gate. states: {repo name: state file}."""
    out = []
    for repo in repos:
        short = repo.split("/")[-1]
        f = states.get(short)
        try:
            st = json.loads((folder / f).read_text()) if f else {}
        except (OSError, ValueError):
            st = {}
        log = log_lines(folder / f.replace("state", "review", 1).replace(".json", ".log"), 2_000_000) if f else []
        name = (st.get("linear_stats") or {}).get("project") or short.replace("-", " ").capitalize()
        out.append({"repo": repo, "name": name, "st": st, "log": log, "gate": gate_state(st, log)})
    return out


def owner_inbox_prs(pr_list):
    """Open PRs labeled needs-owner, preserving (pr, status) pairs."""
    return [(pr, status) for pr, status in pr_list if any(l.get("name") == "needs-owner" for l in pr.get("labels") or ())]


def run_inbox_action(action, repo, number, token, expected_token, runner=None):
    """Execute a verified Owner Inbox action (approve = squash merge PR) and return (ok, message)."""
    if not token or not secrets.compare_digest(str(token), str(expected_token)):
        return False, "invalid token"
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", str(repo or "")) or not re.fullmatch(r"\d+", str(number or "")):
        return False, "invalid repo or PR number"
    call = runner or (lambda *a: subprocess.run(a, capture_output=True, text=True, timeout=60))
    if action == "approve":
        res = call("gh", "pr", "merge", str(number), "--repo", str(repo), "--squash", "--delete-branch")
        if hasattr(res, "returncode") and res.returncode != 0:
            return False, (res.stderr or res.stdout or "merge failed")[-200:]
        return True, f"merged {repo}#{number}"
    return False, f"unknown action: {action}"


def review_counts(lanes, day):
    """(total, per reviewer) of today's reviews in every lane."""
    counts = {}
    for st in lanes:
        today = st.get("reviews_today") or {}
        for k, v in today.items() if today.get("day") == day else ():
            if k != "day":
                counts[k] = counts.get(k, 0) + v
    if not counts:
        return (0, "none yet")
    return (sum(counts.values()), " · ".join(f"{k} {v}" for k, v in sorted(counts.items())))


def review_health(lanes, now, days=7):
    """Aggregate 7-day review fail rate, top fail kinds, and per-reviewer fail rates across all lane state files."""
    cutoff = now - days * 86400
    total = fails = 0
    kinds = {}
    by_rev = {}
    for st in lanes:
        for r in st.get("reviews") or ():
            if len(r) < 3 or r[0] < cutoff:
                continue
            total += 1
            if r[2] == "fail":
                fails += 1
                for k in (r[4] if len(r) > 4 and r[4] else ()):
                    kinds[k] = kinds.get(k, 0) + 1
        for r in st.get("reviewer_verdicts") or ():
            if len(r) < 4 or r[0] < cutoff:
                continue
            p, f = by_rev.get(r[1], (0, 0))
            by_rev[r[1]] = (p + 1, f + (1 if r[3] == "fail" else 0))
    if not total:
        return []
    parts = [f"{round(100 * fails / total)}% fail ({fails}/{total})"]
    if kinds:
        top = sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        parts.append("top: " + " · ".join(f"{k} {n}" for k, n in top))
    if by_rev:
        revs = [f"{rev} {round(100 * f / n)}% ({f}/{n})" for rev, (n, f) in sorted(by_rev.items())]
        parts.append("by reviewer: " + " · ".join(revs))
    return parts


def routing_health(lanes, now, models=None, cost_weights=None):
    """Aggregate 28-day learned routing scorecard across all lane state files."""
    import routing as _routing
    outcomes = []
    quota_hits = {}
    for st in lanes:
        outcomes.extend(st.get("builder_outcomes") or ())
        for v, hits in (st.get("quota_hits") or {}).items():
            quota_hits.setdefault(v, []).extend(hits or ())
    if not outcomes and not any(quota_hits.values()):
        return []
    vendors = [v for v in ("opencode", "antigravity", "codex", "claude")
               if any(len(r) >= 6 and r[1] == v for r in outcomes) or quota_hits.get(v)]
    parts = []
    for v in vendors:
        s = _routing.vendor_stats(v, outcomes, model=(models or {}).get(v), now=now)
        qh = _routing.recent_quota_hits(quota_hits, v, now=now)
        sc = _routing.builder_score(v, outcomes=outcomes, model=(models or {}).get(v),
                                    quota_hits=quota_hits, cost_weights=cost_weights, now=now)
        pct = f"{round(100 * s['passes'] / s['n'])}% 1st ({s['passes']}/{s['n']})" if s["n"] else "no runs"
        bits = [f"{v} {pct}"]
        if s["median_s"]:
            bits.append(f"{max(1, round(s['median_s'] / 60))}m")
        if s["takeovers"]:
            bits.append(f"{s['takeovers']} tov")
        if qh:
            bits.append(f"{qh}q")
        bits.append(f"sc {sc:.2f}")
        parts.append(" · ".join(bits))
    return parts


def test_kind(cmd):
    """Kind of test run from the program (and, for a shell, its script); None when the command only mentions one."""
    argv = cmd.split()
    prog = argv[0].split("/")[-1] if argv else ""
    if prog in ("bash", "sh", "zsh") and len(argv) > 1 and not argv[1].startswith("-"):
        script = argv[1]
        for end, kind in (("bench/run.sh", "model test"), ("gate.sh", "full gate"), ("sim-test.sh", "simulator tests"),
                          ("full-ui.sh", "simulator tests"), ("balance.sh", "balance bot")):
            if script.endswith(end):
                return kind
        return None
    if prog == "xcodebuild" and "test" in argv[1:]:
        return "simulator tests"
    if prog == "swift" and argv[1:2] == ["test"]:
        return "GameCore tests"
    return None


def test_runs(tree_text, etime_of, cwd_of):
    """(kind, target, why, elapsed) per top-level test run; child runs of another test run are folded into it."""
    parent, procs = {}, {}
    for line in tree_text.splitlines()[1:]:
        parts = line.split(None, 2)
        if len(parts) == 3:
            parent[parts[0]] = parts[1]
            if test_kind(parts[2]):
                procs[parts[0]] = (parts[1], parts[2])

    def under_test(pid):
        seen, p = set(), parent.get(pid)
        while p and p not in seen:
            if p in procs:
                return True
            seen.add(p)
            p = parent.get(p)
        return False

    out = []
    for pid, (ppid, cmd) in procs.items():
        if under_test(pid):
            continue
        kind, cwd = test_kind(cmd), cwd_of(pid) or ""
        if kind == "model test":
            target, why = " ".join(a.split("/")[-1] for a in cmd.split()[-2:]), "model comparison"
        elif "factory/main-gate" in cwd:
            kind = "main gate" if kind == "full gate" else kind
            target, why = "main", "checks main after a merge"
        elif "review-worktrees" in cwd:
            target, why = f"{issue_of(cwd)} review".strip(), "reviewer checks the PR"
        elif issue_of(cwd):
            target, why = issue_of(cwd), "builder checks its change"
        else:
            target, why = cwd.replace(str(Path.home()), "~") or "?", "started by hand"
        out.append((kind, target, why, etime_of(pid) or ""))
    return out


def period_counts(days, today):
    """(today, last 7 days, all time) counts of dates."""
    return (sum(1 for d in days if d == today), sum(1 for d in days if (today - d).days < 7), len(days))


def review_days(lines, year):
    out = {"pass": [], "fail": []}
    for l in lines:
        m = re.match(r"(\d\d)-(\d\d) \S+ review PR #\d+ \(PLA-\d+\): (pass|fail) by", l)
        if m:
            out[m.group(3)].append(datetime.date(year, int(m.group(1)), int(m.group(2))))
    return out


def _local_day(iso):
    return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().date()


def pr_days(prs):
    out = {"merged": [], "closed": []}
    for pr in prs:
        if pr.get("mergedAt"):
            out["merged"].append(_local_day(pr["mergedAt"]))
        elif pr.get("state") == "CLOSED" and pr.get("closedAt"):
            out["closed"].append(_local_day(pr["closedAt"]))
    return out


def linear_line(ls):
    """(open work, pace) of one project's issues."""
    if not ls:
        return ("", "")
    pace = [f'oldest {ls["oldest"][0]}, {ls["oldest"][1]} d'] if ls.get("oldest") else []
    if ls.get("cycle_hours") is not None:
        pace.append(f'median {ls["cycle_hours"]} h to done')
    return (f'{ls["todo"]} to do · {ls["in_progress"]} in progress · {ls["owner"]} wait for you', " · ".join(pace))


def store_apps(text, repo, app):
    """{repo name: App Store Connect app id} from FACTORY_ASC_APPS; without it, the primary repo's FACTORY_ASC_APP_ID."""
    return dict(p.strip().split(":", 1) for p in text.split(",") if ":" in p) or ({repo: app} if app else {})


def project_table(lanes, data, today):
    """One row per project, sorted by activity (today then 7-day). Projects with no activity in 7 days
    collapse behind a toggle. A value that could not be read is "?", never 0; no store app has a dash."""
    e = html.escape

    def cell(main, sub="", tone=""):
        return f'<td><b class="{tone}">{e(str(main))}</b><div class="ms">{e(sub)}</div></td>'

    def pair_counts(good, bad):
        (gt, gw, _), (bt, bw, _) = period_counts(good, today), period_counts(bad, today)
        cell_html = (f'<td><b class="{"good" if gt else ""}">{gt}</b> / <b class="{"bad" if bt else ""}">{bt}</b>'
                     f'<div class="ms">{gw} / {bw} in 7 days</div></td>')
        return cell_html, gt + bt, gw + bw

    entries = []
    for idx, lane in enumerate(lanes):
        d, ls = data.get(lane["repo"]) or {}, lane["st"].get("linear_stats") or {}
        rv = review_days(lane["log"], today.year)
        rv_html, rv_t, rv_w = pair_counts(rv["pass"], rv["fail"])
        pr = pr_days(d["prs"]) if d.get("prs") is not None else None
        pr_html, pr_t, pr_w = pair_counts(pr["merged"], pr["closed"]) if pr else (cell("?"), 0, 0)
        done_t, done_w = (ls["done_today"], ls["done_7d"]) if ls else (0, 0)
        work, pace = linear_line(ls)
        if d.get("testflight") == "–":
            tf, up_t, up_w = cell("–"), 0, 0
        else:
            up = period_counts(d.get("uploads") or [], today)
            up_t, up_w = (up[0], up[1]) if d.get("uploads") is not None else (0, 0)
            tf = cell(d.get("testflight", "?"), (f"{up[0]} today, {up[1]} in 7 days · " if d.get("uploads") is not None else "")
                      + f'next {d.get("local", "?")}')
        version, _, state = d.get("store", "?").partition(" · ")
        value, detail, tone = lane["gate"]
        row_html = (f'<tr><td><a href="https://github.com/{e(lane["repo"])}/pulls"><b>{e(lane["name"])}</b></a></td>'
                    + rv_html + pr_html
                    + (cell(done_t, f'{done_w} in 7 days', "good" if done_t else "") if ls else cell("?"))
                    + f'<td>{e(work or "?")}<div class="ms">{e(pace)}</div></td>'
                    + cell(value, detail if value != "none" else "", tone if value != "PASS" else "")
                    + tf + cell(version, state) + "</tr>")
        today_act = rv_t + pr_t + done_t + up_t
        week_act = rv_w + pr_w + done_w + up_w
        entries.append((today_act, week_act, idx, row_html))

    entries.sort(key=lambda x: (-x[0], -x[1], x[2]))
    active_rows = "".join(r for _, w, _, r in entries if w > 0)
    inactive_list = [r for _, w, _, r in entries if w == 0]
    heads = ("Project", "Reviews passed / failed", "PRs merged / closed", "Issues done", "Open issues", "Main gate", "TestFlight", "App Store")
    toggle_html = ""
    if inactive_list:
        n = len(inactive_list)
        label = f"{n} inactive (7+ days)"
        toggle_html = (
            f'<tbody><tr class="inactive-toggle"><td colspan="{len(heads)}">'
            f'<button type="button" class="toggle-btn" id="toggle-inactive" '
            f'data-label="{e(label)}">&#9656; Show {e(label)}</button></td></tr></tbody>'
            f'<tbody id="inactive-projects" hidden>{"".join(inactive_list)}</tbody>'
            "<script>(function(){var b=document.getElementById('toggle-inactive'),t=document.getElementById('inactive-projects');"
            "if(!b||!t)return;var l=b.dataset.label,k='fw_show_inactive';"
            "function set(v){t.hidden=!v;b.textContent=(v?'\\u25be Hide ':'\\u25b8 Show ')+l;}"
            "set(localStorage.getItem(k)==='1');"
            "b.onclick=function(){var v=t.hidden;localStorage.setItem(k,v?'1':'0');set(v);};})();</script>"
        )
    return (f'<div class="wide"><table class="projects"><thead><tr>{"".join(f"<th>{h}</th>" for h in heads)}</tr></thead>'
            f'<tbody>{active_rows}</tbody>{toggle_html}</table></div>')


_project = {"at": 0, "data": None}


def project_data():
    """Cached project data; a background thread refreshes it every 10 minutes so the page never waits."""
    if time.time() - _project["at"] >= 600:
        _project["at"] = time.time()
        import threading
        threading.Thread(target=_refresh_project, daemon=True).start()
    return _project["data"]


def _store_data(app):
    """TestFlight and App Store values of one app."""
    import asc
    b = asc.get(f"/v1/builds?filter[app]={app}&sort=-uploadedDate&limit=200&fields[builds]=version,uploadedDate")["data"]
    d = {"uploads": [_local_day(x["attributes"]["uploadedDate"]) for x in b],
         "testflight": b[0]["attributes"]["version"] if b else "none", "store": "none"}
    v = asc.get(f"/v1/apps/{app}/appStoreVersions?include=build&limit=1&fields[builds]=version")
    if v["data"]:
        x = v["data"][0]
        inc = {i["id"]: i["attributes"]["version"] for i in v.get("included", [])}
        bid = (x["relationships"]["build"].get("data") or {}).get("id")
        state = x["attributes"]["appStoreState"].replace("_", " ").lower()
        d["store"] = x["attributes"]["versionString"] + (f" ({inc[bid]})" if bid in inc else "") + f" · {state}"
    return d


def _refresh_project():
    apps = store_apps(get("FACTORY_ASC_APPS"), REPO.split("/")[-1], get("FACTORY_ASC_APP_ID"))
    data = {}
    for repo in REPOS:
        short = repo.split("/")[-1]
        d = data[repo] = {"testflight": "?", "store": "?"}
        try:
            d["prs"] = json.loads(run("gh", "pr", "list", "-R", repo, "--state", "all", "--limit", "300",
                                      "--json", "state,mergedAt,closedAt", timeout=30))
        except ValueError:
            pass  # the table shows "?"
        n = run("git", "-C", str(HOME / "repos" / short), "rev-list", "--count", "origin/main").strip()
        d["local"] = n if n.isdigit() else "?"
        if short not in apps:
            d["testflight"] = d["store"] = "–"
            continue
        try:
            d.update(_store_data(apps[short]))
        except Exception as err:  # the table shows "?"
            print(f"store data of {short}: {err}", file=sys.stderr)
    _project["data"] = data


def first_pass(lines, model):
    """(passed, reviewed): first review verdicts on issues dispatched to `model`."""
    mine, first = set(), {}
    for l in lines:
        m = re.search(r"dispatched (PLA-\d+) to \w+ \((.+?)\)", l)
        if m and m.group(2) == model:
            mine.add(m.group(1))
        m = re.search(r"review PR #\d+ \((PLA-\d+)\): (pass|fail) by", l)
        if m and m.group(1) in mine and m.group(1) not in first:
            first[m.group(1)] = m.group(2)
    return (sum(1 for v in first.values() if v == "pass"), len(first))


BUILDERS = ("claude", "codex", "antigravity", "opencode")  # Grok retired 2026-12-01


def lane_log(folder, n):
    """The newest n stamped lines of every lane's review log, newest first; a side lane's lines name it."""
    stamp = re.compile(r"^\d\d-\d\d \d\d:\d\d:\d\d ")
    out = []
    for f in sorted(folder.glob("review*.log")):
        lane = f.stem[len("review-"):] if f.stem.startswith("review-") else ""
        out += [l[:15] + (f"{lane}: " if lane else "") + l[15:] for l in log_lines(f, 8000)[-n:] if stamp.match(l)]
    return sorted(out, reverse=True)[:n]


def dispatch_log(folder):
    """Review log lines from every factory instance (review.log, review-appfive.log, ...)."""
    return [l for f in sorted(folder.glob("review*.log")) for l in log_lines(f, 2_000_000)]


def dispatched_agent(log, issue):
    """The agent the factory last dispatched `issue` to, from review.log."""
    agent = "agent"
    for l in log:
        m = re.search(r"dispatched (PLA-\d+) to (\w+)", l)
        if m and m.group(1) == issue:
            agent = m.group(2)
    return agent


def agent_counts(rows, busy, label=lambda issue: "codex"):
    counts = {}
    for r in rows:
        counts[r["agent"]] = counts.get(r["agent"], 0) + 1
    for issue, _ in busy:  # sessions with no visible process show only as worktree changes
        counts[label(issue)] = counts.get(label(issue), 0) + 1
    return " · ".join(f"{a} {n}" for a, n in sorted(counts.items())) or "idle"


def queued_sessions(log_text):
    """[(issue, since)] for Cyrus sessions waiting at maxConcurrentSessions: queued and not heard from since."""
    lines = (log_text or "").splitlines()
    queued = {}
    for n, l in enumerate(lines):
        if "Session start queued" in l:
            for prev in reversed(lines[max(0, n - 3):n]):
                m = re.search(r"\{session=(\w+), issue=([A-Z]+-\d+)\} Building initial prompt", prev)
                if m:
                    queued[m.group(1)] = (m.group(2), l[:19], n)
                    break
    out = []
    for sid, (issue, since, n) in queued.items():
        if not any(f"session={sid}" in l for l in lines[n + 1:]):
            out.append((issue, since))
    return out


def current_builder(issue_md):
    """Builder of a Cyrus session from the issue's newest tags (the factory retags; first dispatch goes stale).
    Cyrus has no Antigravity runner: an antigravity-tagged issue in a Cyrus slot runs Claude."""
    t = (issue_md or "").replace("\\", "")
    agents = re.findall(r"\[(?:agent|builder)=([a-z]+)\]", t)
    agent = agents[-1] if agents else "claude"
    if agent == "antigravity":
        agent = "claude"
    models = re.findall(r"\[model=([\w./-]+)\]", t)
    return f"claude {models[-1]}" if agent == "claude" and models and "/" not in models[-1] else agent


def busy_label(log, issue, issue_md):
    """Builder tag for a busy worktree: the factory's dispatch line, else the issue's newest tags."""
    agent = dispatched_agent(log, issue)
    return agent if agent != "agent" else current_builder(issue_md)


def issue_md(issue):
    try:
        return (Path.home() / f".cyrus/worktrees/{issue}/.factory/ISSUE.md").read_text()[:4000]
    except OSError:
        return None


def queued_minutes(since, now=None):
    return max(0, int(((now or time.time()) - calendar.timegm(time.strptime(since, "%Y-%m-%dT%H:%M:%S"))) // 60))


def queued_by_issue(queued):
    """[(issue, oldest since, sessions)] in first-seen order."""
    out = {}
    for issue, since in queued:
        first, n = out.get(issue, (since, 0))
        out[issue] = (first, n + 1)
    return [(k, v[0], v[1]) for k, v in out.items()]


def builder_rows(rows, st, oc_states, tiers, now=None, log=None):
    """(name, tone, state, detail) per configured builder."""
    now = time.time() if now is None else now
    out = []
    for b in (b for b in BUILDERS if b in tiers):
        n = sum(1 for r in rows if r["agent"] == b)
        m = tiers[b]["exec"]
        model = (m[0] if isinstance(m, tuple) else m).split("/")[-1]
        if b == "antigravity":
            q = agy_queue(st, now).split(": ", 1)[-1]
            out.append((b, "bad" if "quota" in q else "good", "out" if "quota" in q else ("ready" if q == "idle" else q), model))
            continue
        if b == "grok":
            up = st.get("grok_ok", True)
            job = (st.get("grok") or {}).get("key")
            out.append((b, "good" if up else "bad", job or ("ready" if up else "out"), model))
            continue
        if b == "opencode":
            up = any(t == "ok" for t in oc_states.values())
            detail = " · ".join(f"{m.split('/')[-1]} {t}" for m, t in oc_states.items())
            local = next((m for m in oc_states if m.startswith(localcfg.BOX + "/")), None)
            lead = []
            if local and log is not None:
                passed, reviewed = first_pass(log, local)
                lead += [f"linuxbox first-pass {passed}/{reviewed}"] if reviewed else []
            detail = " · ".join(lead + [detail])
        else:
            up, detail = st.get(f"{b}_ok", True), model
        out.append((b, "good" if up else "bad", f"{n} working" if n else ("ready" if up else "out"), detail))
    return out


def tile(label, value, sub="", tone="", extra="", href=""):
    e = html.escape
    sub_nb = re.sub(r"([a-z]) (\d)", "\\1\u00a0\\2", sub)  # keep "name 9" together when the caption wraps
    tag = f'a class="tile" href="{e(href)}"' if href else 'div class="tile"'
    end = "a" if href else "div"
    return (f'<{tag}><div class="tl">{e(label)}<span>{e(extra)}</span></div>'
            f'<div class="tv {tone}">{e(str(value))}</div><div class="ts">{e(sub_nb)}</div></{end}>')


def page():
    e = html.escape
    now = time.time()
    ps = run("ps", "-axo", "pid,etime,command")
    tree = run("ps", "-axo", "pid,ppid,command")
    rows = agents(ps, cwd_of, tree)
    etimes = {l.split()[0]: l.split()[1] for l in ps.splitlines()[1:] if len(l.split()) > 1}
    runs = test_runs(tree, etimes.get, cwd_of)
    busy = active_trees(worktree_changes(), now, shown={r["issue"] for r in rows})
    rlog = dispatch_log(FACTORY)
    try:
        st = json.loads((FACTORY / "state.json").read_text())
    except (OSError, ValueError):
        st = {}
    try:
        from review import TIERS
        models = list(dict.fromkeys(TIERS["opencode"][t] for t in ("plan", "exec", "easy")))
    except Exception:
        TIERS, models = {}, []
    prs()
    pr_list = _prs["list"]
    owner = sum(1 for pr, _ in pr_list if any(l["name"] == "needs-owner" for l in pr.get("labels", [])))
    sims = len(re.findall(r"xcodebuild.* test", ps))
    working = len(rows) + len(busy)
    agy = agy_queue(st, now).split(": ", 1)[-1]
    lanes = []
    for f in sorted(FACTORY.glob("state*.json")):
        try:
            lanes.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            pass
    projects = project_lanes(REPOS, LANE_STATES, FACTORY)
    gate = gate_overview(projects)
    reviews, by = review_counts(lanes, time.strftime("%Y-%m-%d"))
    states = dict(model_states(lane_model_health(lanes), now, models))
    oc = " · ".join(f"{m.split('/')[-1]} {t}" for m, t in states.items())
    oc_up = any(t == "ok" for t in states.values())
    pills = "".join(service_pill(n, stt) for n, stt, _ in services())

    tiles = "".join([
        tile("Agents working", working, agent_counts(rows, busy, lambda i: dispatched_agent(rlog, i)), "good" if working else ""),
        tile("Main gate", gate[0], gate[1], gate[2]),
        tile("Open PRs", len(pr_list), f"{owner} wait for you" if owner else "none wait for you", "warn" if owner else "",
             href=f"https://github.com/{REPO}/pulls"),
        tile("Reviews today", reviews, by),
    ])

    cards = ""
    for r in rows:
        if r["agent"] == "opencode":
            lines = " ".join((opencode_recent(cwd_of(r["pid"]), 1) or [""])[-1].split())
        else:
            log = latest_log(r) if r["issue"] else None
            lines = " ".join(card_line(tail(log, 40)).split()) if log else ""
        role = f' {r["role"]}' if r["role"] in ("review", "probe", "plan") else ""
        cards += (f'<a class="agent" href="/agent/{e(r["pid"])}"><div class="ah">'
                  f'<b>{e(r["issue"] or "-")}</b><span class="tag">{e(r["agent"] + role)}</span>'
                  f'<span class="meta">{e(r["model"] or "")} · up {e(r["elapsed"])}</span><span class="go">details &rarr;</span></div>'
                  f'<pre>{e(lines) or "starting..."}</pre></a>')
    for issue, mins in busy:
        cards += (f'<div class="agent"><div class="ah"><b>{e(issue)}</b><span class="tag">{e(busy_label(rlog, issue, issue_md(issue)))}</span>'
                  f'<span class="meta">worktree changed {mins} min ago</span></div></div>')
    for issue, since, n in queued_by_issue(queued_sessions("\n".join(log_lines(Path.home() / ".cyrus/cyrus.log", 400_000)))):
        mins = queued_minutes(since, now)
        try:
            who = current_builder((Path.home() / f".cyrus/worktrees/{issue}/.factory/ISSUE.md").read_text()[:4000])
        except OSError:
            who = dispatched_agent(rlog, issue)
        more = f" · {n} sessions" if n > 1 else ""
        cards += (f'<div class="agent"><div class="ah"><b>{e(issue)}</b><span class="tag">{e(who)}</span>'
                  f'<span class="meta">queued {mins} min{more} · waits for a free Cyrus slot</span></div></div>')
    agents_html = cards or '<div class="empty">No agents working</div>'

    builders = "".join(
        f'<div class="b">{builder_dot(tone)}'
        f'<b>{e(name)}</b><span class="bs {tone}">{e(state)}</span><span class="bd">{e(detail)}</span></div>'
        for name, tone, state, detail in builder_rows(rows + [{"agent": dispatched_agent(rlog, i), "issue": i} for i, _ in busy], st, states, TIERS, now, rlog))

    tests_html = ('<section class="card runs">' + "".join(
        f'<div class="run"><b>{e(k)}</b><span class=m>{e(t)}</span>'
        f'<span class="why">{e(w)}</span><span class="sec">{e(el)}</span></div>' for k, t, w, el in runs)
        + "</section>") if runs else ""
    pd = project_data()
    if pd:
        rh = review_health(lanes, now)
        rth = routing_health(lanes, now)
        project = (project_table(projects, pd, datetime.date.today())
                   + (f'<div class="nums"><span class="nl">Health 7d, all projects</span>{"".join(f"<span>{e(x)}</span>" for x in rh)}</div>' if rh else "")
                   + (f'<div class="nums"><span class="nl">Routing 28d, all projects</span>{"".join(f"<span>{e(x)}</span>" for x in rth)}</div>' if rth else ""))
    else:
        project = '<div class="empty">Loading project stats…</div>'
    chips = lambda pr: "".join(f'<span class=chip>{e(l["name"])}</span>' for l in pr.get("labels", []))
    pr_rows = "".join(
        f'<tr><td class=m><a href="https://github.com/{pr.get("repo", REPO)}/pull/{pr["number"]}" target="_blank" rel="noopener">#{pr["number"]}</a></td>'
        f'<td>{e(pr.get("repo", REPO).split("/")[-1])}: {e(pr["title"])}{" <span class=tag>draft</span>" if pr.get("isDraft") else ""}</td>'
        f'<td>{chips(pr)}</td>'
        f'<td class=sec>{e(status or "not reviewed")}</td></tr>' for pr, status in pr_list)
    pr_html = (f'<div class="empty">Cannot read open PRs: {e(_prs["err"][:200])}</div>' if _prs["err"]
               else f"<table>{pr_rows}</table>" if pr_rows else '<div class="empty">No open PRs</div>')

    inbox_prs = owner_inbox_prs(pr_list)
    inbox_rows = "".join(
        f'<tr><td class=m><a href="https://github.com/{e(pr.get("repo", REPO))}/pull/{pr["number"]}" target="_blank" rel="noopener">#{pr["number"]}</a></td>'
        f'<td>{e(pr.get("repo", REPO).split("/")[-1])}: {e(pr["title"])}</td>'
        f'<td class=sec>{e(status or "not reviewed")}</td>'
        f'<td><form method=post action="/action" style="margin:0"><input type=hidden name=token value="{ACTION_TOKEN}">'
        f'<input type=hidden name=action value="approve"><input type=hidden name=repo value="{e(pr.get("repo", REPO))}">'
        f'<input type=hidden name=number value="{pr["number"]}"><button type=submit>Approve &amp; merge</button></form></td></tr>'
        for pr, status in inbox_prs)
    inbox_html = (f'<section class="card"><h3>Needs you <span>{len(inbox_prs)} waiting</span></h3><table>{inbox_rows}</table></section>'
                  if inbox_prs else "")

    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta http-equiv=refresh content=5><title>{html.escape(localcfg.TITLE)}</title>{STYLE}
<header><h1>{html.escape(localcfg.TITLE)}</h1>{pills}<a class="pill" href="/tests">model tests</a><span class="clock">{time.strftime('%H:%M:%S')}</span></header>
<main>
<section class="tiles">{tiles}</section>
{inbox_html}
{tests_heading(runs)}{tests_html}
<h2>Agents working</h2>{agents_html}
<h2>Projects</h2><section class="card">{project}</section>
<h2>Builders</h2><section class="card builders">{builders}</section>
<section class="card"><h3>Open PRs <span><a href="https://github.com/{REPO}/pulls?q=is%3Aopen+label%3Aneeds-owner">waiting for you &rarr;</a></span></h3>{pr_html}</section>
<section class="card"><h3>Supervisor <span>woken only for new problems · newest first</span></h3><pre class="log">{e(chr(10).join(supervisor_entries(log_lines(FACTORY / 'supervise.log', 20000))) or "Nothing stuck yet.")}</pre></section>
<section class="card"><h3>Factory log <span>newest first</span></h3><pre class="log">{e(chr(10).join(lane_log(FACTORY, 40)))}</pre></section>
</main>"""


STYLE = """<style>
:root{--bg:#f6f5f2;--card:#fff;--line:#e6e2da;--text:#1d1b17;--muted:#7a7468;--accent:#a8762c;
--good:#1f9d55;--warn:#c27c0e;--bad:#d03b2f;--idle:#b9b2a5;--pre:#faf9f6;
--sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",sans-serif;--mono:ui-monospace,"SF Mono",Menlo,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#14120f;--card:#1d1a16;--line:#2f2a23;--text:#ece6da;--muted:#968d7e;
--accent:#e0ac5a;--good:#3ccf7a;--warn:#f0a73a;--bad:#ff6a5c;--idle:#5a5348;--pre:#181511}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 var(--sans)}
a{color:inherit;text-decoration:none}a:hover{text-decoration:underline}
header{display:flex;align-items:center;gap:6px 8px;flex-wrap:wrap;padding:10px 16px;background:var(--card);border-bottom:1px solid var(--line)}
h1{font-size:16px;font-weight:650;margin:0 8px 0 0;letter-spacing:-.01em}
.pill{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border:1px solid var(--line);border-radius:99px;font-size:12px;color:var(--muted)}
.clock{margin-left:auto;font:12px var(--mono);color:var(--muted)}
main{padding:12px 16px 32px;max-width:1280px;margin:0 auto}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px}
.tile,.card,.agent{background:var(--card);border:1px solid var(--line);border-radius:12px}
.tile{display:block;padding:10px 12px;min-width:0}a.tile:hover{text-decoration:none;border-color:var(--accent)}.tl{display:flex;justify-content:space-between;font-size:12px;color:var(--muted)}
.tv{font-size:22px;font-weight:650;letter-spacing:-.02em;margin:2px 0 0}.ts{font-size:12px;color:var(--muted);line-height:1.35}
.good{color:var(--good)}.warn{color:var(--warn)}.bad{color:var(--bad)}
h2{font-size:12px;font-weight:650;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:18px 0 8px}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px;margin-top:12px}
.card{padding:10px 12px;margin:0 0 8px}.cols .card{margin-top:0}
h3{display:flex;justify-content:space-between;font-size:14px;font-weight:600;margin:0 0 10px}h3 span{font-size:12px;font-weight:400;color:var(--muted)}
.agent{display:block;padding:10px 12px;margin-bottom:8px}.agent:hover{text-decoration:none;border-color:var(--accent)}
.ah{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.meta{font-size:12px;color:var(--muted)}.go{margin-left:auto;font-size:12px;color:var(--accent)}
.tag,.chip{font-size:11px;padding:1px 8px;border-radius:99px;background:var(--pre);border:1px solid var(--line);color:var(--muted)}
.chip{margin-right:4px}
.dot{width:8px;height:8px;border-radius:50%;background:var(--idle);display:inline-block}.dot.on{background:var(--good)}.dot.off{background:var(--bad)}.dot.idle{background:var(--warn)}.dot.blank{visibility:hidden}
.pulse{animation:p 1.6s ease-in-out infinite}@keyframes p{50%{opacity:.35}}
pre{font:12px/1.5 var(--mono);color:var(--muted);white-space:pre-wrap;margin:8px 0 0;background:var(--pre);border:1px solid var(--line);border-radius:8px;padding:8px 10px}
pre.log{margin:0;max-height:320px;overflow:auto}
.agent pre{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:5px 8px}
table{width:100%;border-collapse:collapse;font-size:13px}th{text-align:left;font-weight:500;font-size:12px;color:var(--muted);padding:0 8px 6px 0}
td{padding:5px 8px 5px 0;border-top:1px solid var(--line);vertical-align:top}td.m{font-family:var(--mono);font-size:12px;white-space:nowrap}
.score{font-weight:600}.sec{font:12px var(--mono);color:var(--muted)}
.empty{padding:18px;text-align:center;color:var(--muted);border:1px dashed var(--line);border-radius:12px;font-size:13px}
small{color:var(--muted)}h1 small{font-weight:400;font-size:12px}
.builders{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:2px 20px}
.b{display:grid;grid-template-columns:14px auto 1fr;align-items:center;column-gap:6px;padding:4px 0}
.b b{font-weight:600}.bs{justify-self:end;font-size:13px;font-weight:600}.bd{grid-column:2/4;font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
td.n,th.n{text-align:right;width:70px;font-variant-numeric:tabular-nums}
.nums{display:flex;flex-wrap:wrap;gap:2px 14px;margin-top:8px;font-size:12px;color:var(--muted)}.nums b{color:var(--text);font-weight:600}
.runs{padding:6px 12px}.run{display:flex;align-items:center;gap:8px;font-size:13px;padding:3px 0;white-space:nowrap}
.run .why{color:var(--muted);overflow:hidden;text-overflow:ellipsis;flex:1}.run .m{font:12px var(--mono)}
.wide{overflow-x:auto}.projects td,.projects th{white-space:nowrap;padding-right:18px;font-variant-numeric:tabular-nums}.projects b{font-weight:600}
.inactive-toggle td{padding:6px 0;border-top:1px solid var(--line)}.toggle-btn{background:none;border:0;padding:2px 0;font:12px var(--sans);color:var(--muted);cursor:pointer}.toggle-btn:hover{color:var(--text)}
.ms{font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}.nums{margin-top:6px}.nl{font-weight:600;color:var(--text);min-width:52px}
.detail{padding:20px 24px;max-width:1100px;margin:0 auto}.detail h2{margin-top:24px}
</style>"""


def detail(pid):
    e = html.escape
    ps = run("ps", "-axo", "pid,etime,command")
    tree = run("ps", "-axo", "pid,ppid,command")
    row = next((r for r in agents(ps, cwd_of, tree) if r["pid"] == pid), None)
    if not row:
        return f"<meta charset=utf-8>{STYLE}<p>Agent {e(pid)} has finished. <a href='/'>Back</a></p>"
    cwd = cwd_of(pid)
    kids = descendants(tree, pid)
    now = "\n".join(f"{p}  {c[:220]}" for p, c in kids) or "(no child process: the agent is thinking or waiting for the model)"
    if row["agent"] == "opencode":
        steps = "\n\n".join(opencode_recent(cwd, 15))
    else:
        log = latest_log(row) if row["issue"] else None
        steps = "\n".join(tail(log, 60) if log else []) or "(no live log yet: Antigravity writes its log when it finishes; see changes below)"
    git = lambda *a: run("git", "-C", cwd, *a).strip()
    changes = (f"$ git status --short\n{git('status', '--short') or '(clean)'}\n\n"
               f"$ git log --oneline origin/main..HEAD\n{git('log', '--oneline', 'origin/main..HEAD') or '(no commits yet)'}\n\n"
               f"$ git diff --stat origin/main\n{git('diff', '--stat', 'origin/main') or '(no changes)'}")
    return f"""<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=5><title>{e(row['issue'])} {e(row['agent'])}</title>{STYLE}
<div class="detail"><p><a href="/">&larr; Factory</a></p>
<h1>{e(row['agent'])} {e(row['issue'] or '-')} <small>pid {e(pid)} · up {e(row['elapsed'])} · {time.strftime('%H:%M:%S')}</small></h1>
<small>{e(cwd)}</small>
<h2>Running now</h2><pre>{e(now)}</pre>
<h2>Recent steps</h2><pre>{e(steps)}</pre>
<h2>Changes in the worktree</h2><pre>{e(changes)}</pre></div>"""


def tests_page():
    e = html.escape
    tasks, grid = bench_grid(bench_rows())
    head = "".join(f"<th>{e(t)}</th>" for t in tasks)
    body = "".join(f"<tr><td class=m>{e(m)}</td>" + "".join(
        f'<td><span class="score {c[2]}">{e(c[0])}</span> <span class="sec">{c[1]}s</span></td>' if c else '<td class=sec>-</td>'
        for c in cells) + "</tr>" for m, cells in grid)
    table = f"<table><tr><th>model</th>{head}</tr>{body}</table>" if grid else '<div class="empty">No model tests yet</div>'
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Model tests</title>{STYLE}
<div class="detail"><p><a href="/">&larr; Factory</a></p><h1>Model tests</h1>
<p><small>Four Swift tasks with hidden checks (bench/README.md). Latest result per model and task. Run: bench/run.sh &lt;model&gt; &lt;task&gt;</small></p>
<section class="card">{table}</section></div>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            m = re.fullmatch(r"/agent/(\d+)", self.path)
            body = (detail(m.group(1)) if m else tests_page() if self.path == "/tests" else page()).encode()
        except Exception as ex:  # show the error rather than an empty reply
            body = f"<meta http-equiv=refresh content=5><pre>status page error: {html.escape(repr(ex))}</pre>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/action":
            self.send_error(404)
            return
        n = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(min(n, 4096)).decode("utf-8", "replace"))
        first = lambda k: (form.get(k) or [""])[0]
        ok, msg = run_inbox_action(first("action"), first("repo"), first("number"), first("token"), ACTION_TOKEN)
        if ok:
            _prs["at"] = 0  # refresh PR list on redirect
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()
            return
        self.send_response(400)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(msg.encode())

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 3457), Handler).serve_forever()
