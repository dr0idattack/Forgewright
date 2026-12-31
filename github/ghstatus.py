#!/usr/bin/env python3
"""Status of a GitHub-backend factory on a Linux host (linuxbox), as JSON.

  python3 github/ghstatus.py demogame        print the snapshot
  snapshot("demogame")                 the same dict, for the :1234/dash Factory tab (~/llm/dashboard)

The Mac's mac/status.py stays the page for Linear/Cyrus projects. This one reads only what the GitHub backend
writes: the project's state file and log, its systemd timer, and the repo's issues and PRs (cached 60 s).
Stdlib only; never writes anything.
"""
import calendar
import http.client
import json
import os
import sqlite3
import re
import shutil
import subprocess
import sys
import time
try:
    import tomllib  # Python 3.11+; the Mac supervisor's retro imports this module on /usr/bin/python3 (3.9)
except ImportError:
    tomllib = None

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the repo root (projects/)
STAGES = ["fx:plan", "fx:plan-review", "fx:ready", "fx:building", "fx:review", "fx:approved", "fx:merging",
          "fx:needs-owner", "fx:blocked", "fx:paused", "fx:backlog", "fx:merged"]
ACTIVE = STAGES[:9]
LANES = {"oc": "OpenCode (local)", "cl": "Claude", "agy": "Antigravity"}  # agy: projects with agy_build_lane
_cache = {}
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\[[0-9;]*m")  # terminal colors in builder logs
REVIEWED = re.compile(r"review PR #(\d+) \(([A-Z]+-\d+)\): (pass|fail) by (\w[\w-]*)")
GH = shutil.which("gh") or os.path.expanduser("~/.local/bin/gh")  # the dashboard service has no ~/.local/bin on PATH


def project_file(project):
    with open(os.path.join(HERE, "projects", f"{project}.toml"), "rb") as f:
        return tomllib.load(f)


def run(*args, timeout=20):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def gh_json(*args, ttl=60):
    """Cached `gh ... --json` call; the dashboard polls, GitHub rate-limits."""
    key, now = args, time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    out = run(GH, *args)
    try:
        val = json.loads(out) if out else None
    except ValueError:
        val = None
    if val is None and hit:
        return hit[1]  # keep the last good answer through a GitHub hiccup
    _cache[key] = (now, val)
    return val


def unit_props(unit, *props):
    out = run("systemctl", "--user", "show", unit, "-p", ",".join(props))
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def usec(v):
    """systemd microsecond timestamps -> epoch seconds (0 when unset)."""
    try:
        return int(v) / 1e6
    except (TypeError, ValueError):
        return 0


def timer(project):
    t = unit_props(f"forgewright@{project}.timer", "ActiveState", "UnitFileState", "LastTriggerUSec")
    s = unit_props(f"forgewright@{project}.service", "ActiveState", "ExecMainStatus", "ExecMainExitTimestamp")
    return {"timer": t.get("ActiveState", "unknown"), "enabled": t.get("UnitFileState", ""),
            "pass_running": s.get("ActiveState") == "activating",
            "last_exit": s.get("ExecMainStatus", ""),
            "last_pass": t.get("LastTriggerUSec", ""), "every": "2 min"}


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def tail(path, n=40, size=200_000):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - size))
            lines = f.read().decode("utf8", "replace").splitlines()
    except OSError:
        return []
    return [ANSI.sub("", l) for l in lines if ANSI.sub("", l).strip()][-n:]


def live_builders(project):
    """Builders running now, from /proc: the factory saves its state only at the end of a pass, so a builder it
    just started is not in the state file yet. {job: {"pid", "issue", "tree"}} by the lane mark in the command."""
    found, mark = {}, f"forgewright-lane:{project}"
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode("utf8", "replace")
            if mark not in cmd or cmd.startswith(("timeout ", "/bin/bash", "bash ")):
                continue
            tree = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        first = cmd.split(" ", 1)[0]
        job = "agy" if os.path.basename(first) == "agy" else \
            "oc" if "opencode" in first or " run " in cmd and "opencode" in cmd else "cl" if "claude" in cmd else None
        if job and job not in found:
            found[job] = {"pid": int(pid), "issue": os.path.basename(tree), "tree": tree}
    return found


def lanes(st, now, project=""):
    rows = []
    live = live_builders(project) if project else {}
    for job, name in LANES.items():
        if job == "agy" and "agy" not in st and job not in live:
            continue  # this project has no Antigravity build lane
        slots = [j for j in ([st.get(job)] + list(st.get(f"{job}_extra") or [])) if isinstance(j, dict)]
        if not slots and job in live:  # started this pass; the state file catches up when the pass ends
            lv = live[job]
            slots = [{"pid": lv["pid"], "key": lv["issue"], "tree": lv["tree"], "model": "", "branch": "",
                      "log": os.path.join(os.path.dirname(lv["tree"]), f"{lv['issue']}-{job}.log")}]
        if not slots:
            rows.append({"lane": name, "busy": False})
            continue
        for idx, j in enumerate(slots):
            started = os.path.getmtime(j["log"]) if os.path.exists(j.get("log", "")) else None
            try:
                started = os.stat(j["tree"]).st_ctime
            except (OSError, KeyError):
                pass
            label = name if idx == 0 else f"{name} #{idx + 1}"
            rows.append({"lane": label, "busy": True, "issue": j.get("key"), "model": j.get("model"), "branch": j.get("branch"),
                         "running": alive(j.get("pid")), "minutes": round((now - started) / 60) if started else None,
                         "log": tail(j.get("log", ""), 12)})
    return rows


def issues(repo):
    raw = gh_json("issue", "list", "--repo", repo, "--state", "open", "--limit", "300",
                  "--json", "number,title,labels,updatedAt") or []
    by = {s: [] for s in STAGES}
    for i in raw:
        names = [lb["name"] for lb in i["labels"]]
        st = next((s for s in STAGES if s in names), "fx:backlog")
        owner = next((n.split(":", 1)[1] for n in names if n.startswith("owner:")), "")
        by[st].append({"number": i["number"], "title": i["title"], "owner": owner, "updated": i["updatedAt"],
                       "gate": "gate:owner" in names})
    done = gh_json("issue", "list", "--repo", repo, "--state", "closed", "--limit", "8",
                   "--json", "number,title,closedAt", ttl=120) or []
    return {"counts": {s: len(v) for s, v in by.items()}, "active": {s: by[s] for s in ACTIVE if by[s]},
            "closed": done}


def prs(repo):
    rows = gh_json("pr", "list", "--repo", repo, "--state", "open", "--json",
                   "number,title,headRefName,headRefOid,isDraft,labels,url") or []
    out = []
    for p in rows:
        sts = gh_json("api", f"repos/{repo}/commits/{p['headRefOid']}/statuses", ttl=45) or []
        review = next((s for s in sts if s.get("context") == "factory/review"), None)
        out.append({"number": p["number"], "title": p["title"], "branch": p["headRefName"], "draft": p["isDraft"],
                    "url": p["url"], "needs_owner": any(l["name"] == "needs-owner" for l in p["labels"]),
                    "review": (review or {}).get("state"), "review_text": (review or {}).get("description", "")})
    return out


def roles(cfg):
    """Which model does which job, from the project file (defaults as in review.py)."""
    return [
        {"role": "Builder (default)", "who": "OpenCode", "model": cfg.get("opencode_model", "")},
        {"role": "Step plan for the local model", "who": "Claude", "model": "sonnet"},
        {"role": "Plan review", "who": "Claude", "model": cfg.get("plan_review_model", "opus")},
        {"role": "PR review (cross-vendor)", "who": " / ".join(cfg.get("reviewers", ["claude"])), "model": ""},
        {"role": "Arbiter (stuck PRs)", "who": "Claude", "model": "opus"},
        {"role": f"Builder after {cfg.get('local_attempts', 3)} failed local tries", "who": cfg.get("escalate_to", "claude"),
         "model": cfg.get("claude_model", "") if cfg.get("escalate_to", "claude") == "claude" else ""},
    ]


def reviews_from_log(lines):
    """{issue key: "pass by antigravity"} for the latest review of each issue in the log."""
    out = {}
    for l in lines:
        m = REVIEWED.search(l)
        if m:
            out[m.group(2)] = f"{m.group(3)} by {m.group(4)}"
    return out


LLM_HOST, LLM_PORT = "127.0.0.1", 1235  # llama-server behind the :1234 dashboard proxy
DASH_DB = os.path.expanduser("~/llm/dashboard/data.db")  # the dashboard's request log (read-only here)


def llm(configured):
    """What llama-server really serves for the factory's local model, and the model requests of the last 15 min."""
    now = time.time()
    hit = _cache.get("llm-models")
    if not hit or now - hit[0] > 30:
        try:
            conn = http.client.HTTPConnection(LLM_HOST, LLM_PORT, timeout=5)
            conn.request("GET", "/v1/models")
            models = json.loads(conn.getresponse().read()).get("data", [])
        except Exception:
            models = []
        _cache["llm-models"] = hit = (now, models)
    models = hit[1]
    want = (configured or "").split("/", 1)[-1]
    served = next((m for m in models if want and (m.get("id") == want or want in (m.get("aliases") or []))), None)
    recent = []
    try:
        db = sqlite3.connect(f"file:{DASH_DB}?mode=ro", uri=True, timeout=2)
        db.row_factory = sqlite3.Row
        recent = [{"model": r["model"] or "(none)", "requests": r["n"], "last": r["last"], "tokens": r["tok"] or 0,
                   "tps": round(r["tps"] or 0, 1)}
                  for r in db.execute("SELECT model, COUNT(*) n, MAX(ts_start) last, SUM(predicted_n) tok, "
                                      "AVG(predicted_per_s) tps FROM requests WHERE ts_start >= ? GROUP BY model "
                                      "ORDER BY n DESC", (now - 900,))]
        db.close()
    except sqlite3.Error:
        pass
    return {"configured": configured, "requested_as": want, "loaded": [m.get("id") for m in models],
            "served_by": served.get("id") if served else None, "via_alias": bool(served and served.get("id") != want),
            "recent": recent}


OWNER_STATES = ("fx:needs-owner", "fx:blocked")


def last_factory_note(comments):
    """The newest factory comment: the reason the issue or PR waits (plan review question, BLOCKED output...)."""
    for c in reversed(comments or []):
        body = c.get("body") or ""
        if "<!-- factory -->" in body:
            return body.replace("<!-- factory -->", "").strip()
    return ""


def branch_issue_number(branch, prefix="DR"):
    """Extract the issue number from a PR branch name, preferring the project's key prefix."""
    b = branch or ""
    if prefix:
        m = re.search(rf"(?<![a-z0-9]){re.escape(prefix)}-(\d+)(?!\d)", b, re.I)
        if m:
            return int(m.group(1))
    matches = re.findall(r"(?:^|[/-])(?:[a-z]+-)?(\d+)(?!\d)", b, re.I)
    return int(matches[-1]) if matches else None


def inbox(repo):
    """Everything that waits for the owner, with what the factory said and the play command for sound PRs."""
    items = []
    for p in gh_json("pr", "list", "--repo", repo, "--state", "open", "--label", "needs-owner", "--json",
                     "number,title,url,headRefName,comments", ttl=30) or []:
        notes = [c.get("body") or "" for c in p.get("comments") or []]
        play = next((re.search(r"```bash\n(.*?)\n```", n, re.S).group(1) for n in reversed(notes)
                     if "waits for the owner to listen" in n and "```bash" in n), "")
        sounds = re.findall(r"origin/\S+?:(assets/\S+\.(?:wav|ogg|mp3))", play)
        num = branch_issue_number(p["headRefName"])
        items.append({"kind": "pr", "number": p["number"], "issue": num, "title": p["title"],
                      "url": p["url"], "why": "Waits for your approval" + (" (it adds sound: listen first)" if play else "."),
                      "play": play, "branch": p["headRefName"], "sounds": sounds})
    pr_issues = {it["issue"] for it in items if it.get("issue") is not None}
    for st in OWNER_STATES:
        for i in gh_json("issue", "list", "--repo", repo, "--state", "open", "--label", st, "--json",
                         "number,title,url,comments,labels,body", ttl=30) or []:
            gate = any(lb.get("name") == "gate:owner" for lb in i.get("labels") or [])
            if not gate and i["number"] in pr_issues:
                continue  # already shown as a needs-owner PR card (avoids duplicate dashboard prompt)
            if gate:  # an owner gate: the issue body says what to check, and may name review images on main
                body = i.get("body") or ""
                why = re.sub(r"^\*\*M\d+-\d+\*\*.*\n+|^Depends on:.*$|^_Seeded from.*$", "", body, flags=re.M).strip()
                images = sorted(set(re.findall(r"`?((?:docs|assets)/[\w./-]+\.png)`?", body)))
            else:
                note = last_factory_note(i.get("comments"))
                q = re.search(r"\*\*Question:\*\*\s*(.+)", note, re.S)
                why, images = (q.group(1) if q else note), []
            items.append({"kind": "issue", "state": st, "number": i["number"], "title": i["title"], "url": i["url"],
                          "why": why[:2500], "gate": gate, "images": images})
    return items


def pr_file(project, branch, path):
    """(bytes, content type) of a sound file on a PR branch, or a review image on main, from the factory's clone."""
    sound = re.fullmatch(r"assets/[\w./-]+\.(wav|ogg|mp3)", path or "")
    image = branch == "main" and re.fullmatch(r"(docs|assets)/[\w./-]+\.png", path or "")  # owner-gate review images
    if not re.fullmatch(r"[\w./-]+", branch or "") or not (sound or image) or ".." in path or ".." in branch:
        return None, None
    cfg = project_file(project)
    src = os.path.expanduser(cfg.get("source", f"~/.forgewright/{project}/repo"))
    subprocess.run(["git", "-C", src, "fetch", "-q", "origin", branch], capture_output=True, timeout=60)
    r = subprocess.run(["git", "-C", src, "show", f"origin/{branch}:{path}"], capture_output=True, timeout=30)
    if r.returncode:
        return None, None
    return r.stdout, {"wav": "audio/wav", "ogg": "audio/ogg", "mp3": "audio/mpeg", "png": "image/png"}[path.rsplit(".", 1)[1]]


BUILDER_OWNERS = ("owner:local", "owner:claude", "owner:agy")


def answer_routing(labels, text, agy_lane=False):
    """(owner_label_or_None, model_tag_or_empty) when an owner reply sends a card back to fx:plan."""
    t = text or ""
    owner, mtag = None, ""
    if agy_lane and re.search(r"\b(?:antigravity|agy|neon|helium)\b", t, re.I):
        owner = "owner:agy"
        if "model=" not in t:
            if re.search(r"\bneon\b", t, re.I):
                mtag = "[model=gemini-4-neon]"
            elif re.search(r"\bhelium\b", t, re.I):
                mtag = "[model=gemini-helium]"
    elif re.search(r"\b(?:claude|opus|sonnet|haiku)\b", t, re.I):
        owner = "owner:claude"
        if "model=" not in t and (m := re.search(r"\b(opus|sonnet|haiku)\b", t, re.I)):
            mtag = f"[model={m.group(1).lower()}]"
    elif re.search(r"\b(?:local|opencode)\b", t, re.I):
        owner = "owner:local"
    elif not (set(labels) & set(BUILDER_OWNERS)):
        owner = "owner:local"
    return owner, mtag


def act(project, action, number, text=""):
    """Owner actions from the dashboard (local machine only). Returns {"ok": bool, "message": str}.
    approve <issue>: comment `approved` on the issue; the factory merges its PR once the review passed.
    reject <pr>: close the PR; its issue goes back to fx:plan with the reason in the body.
    answer <issue>: add the answer to the issue body as an owner decision and send it back to fx:plan."""
    cfg = project_file(project)
    repo = cfg["repo"]
    n, text = str(int(number)), (text or "").strip()
    stamp = time.strftime("%Y-%m-%d")

    def gh(*args, input=None):
        r = subprocess.run([GH, *args], capture_output=True, text=True, input=input, timeout=60)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[-300:])
        return r.stdout

    def to_plan(issue_no, section, note=""):
        labels = [l["name"] for l in json.loads(gh("issue", "view", issue_no, "--repo", repo, "--json", "labels"))["labels"]]
        owner, mtag = answer_routing(labels, note, agy_lane=bool(cfg.get("agy_build_lane")))
        if mtag:
            section = f"{section}\n\n{mtag}"
        body = json.loads(gh("issue", "view", issue_no, "--repo", repo, "--json", "body"))["body"] or ""
        gh("issue", "edit", issue_no, "--repo", repo, "--body-file", "-", input=f"{body.rstrip()}\n\n{section}\n")
        old = [l for l in labels if l.startswith("fx:") or l == "owner:human"
               or (owner and l in BUILDER_OWNERS and l != owner)]
        add = ["fx:plan"] + ([owner] if owner and owner not in labels else [])
        args = ["issue", "edit", issue_no, "--repo", repo]
        for l in add:
            args += ["--add-label", l]
        for l in old:
            if l not in add:
                args += ["--remove-label", l]
        gh(*args)

    try:
        if action == "approve":
            recent = json.loads(gh("issue", "view", n, "--repo", repo, "--json", "comments"))["comments"][-5:]
            if any((c.get("body") or "").lower().startswith("approved") and
                   time.time() - calendar.timegm(time.strptime(c["createdAt"], "%Y-%m-%dT%H:%M:%SZ")) < 600
                   for c in recent):
                return {"ok": True, "message": f"#{n} is already approved; the factory merges it on the next pass."}
            gh("issue", "comment", n, "--repo", repo, "--body", "approved" + (f": {text}" if text else ""))
            msg = f"Approved #{n}; the factory merges its PR on the next pass (within about 2 min)."
        elif action == "reject":
            pr = json.loads(gh("pr", "view", n, "--repo", repo, "--json", "headRefName"))
            num = branch_issue_number(pr["headRefName"], cfg.get("key_prefix") or "DR")
            gh("pr", "close", n, "--repo", repo, "--comment", "Rejected by the owner" + (f": {text}" if text else "."))
            if num is not None:
                to_plan(str(num), f"## Owner rejected PR #{n} ({stamp})\n\n{text or 'No reason given.'}\n\n"
                                    "Planner: plan again and address this.", note=text)
            msg = f"Closed PR #{n}" + (f"; issue #{num} goes back to planning with your reason." if num is not None else ".")
        elif action == "answer":
            if not text:
                return {"ok": False, "message": "Write an answer first."}
            info = json.loads(gh("issue", "view", n, "--repo", repo, "--json", "labels,title,body"))
            labels = [l["name"] for l in info["labels"]]
            if "gate:owner" in labels:  # change notes on an owner gate: a fix for the local model, then the gate again
                ms = [l for l in labels if re.fullmatch(r"m\d+", l)]
                args = ["issue", "create", "--repo", repo, "--title", f"Owner notes on #{n}: {info['title'][:60]}",
                        "--label", "fx:plan", "--label", "owner:local"] + sum((["--label", m] for m in ms), [])
                body = (f"## Task\nApply the owner's change notes from the gate #{n} ({info['title']}).\n\n"
                        f"## Owner notes ({stamp}), binding\n\n{text}\n")
                url = gh(*args, "--body-file", "-", input=body).strip()
                fix = url.rsplit("/", 1)[-1]
                gate = re.sub(r"^Depends on: (.*)$", lambda m: f"Depends on: {m.group(1)}, #{fix}", info["body"] or "",
                              count=1, flags=re.M)
                if gate == (info["body"] or ""):
                    gate = f"{gate.rstrip()}\n\nDepends on: #{fix}\n"
                gh("issue", "edit", n, "--repo", repo, "--body-file", "-", input=gate)
                old = [l for l in labels if l.startswith("fx:")]
                gh("issue", "edit", n, "--repo", repo, "--add-label", "fx:backlog", *sum((["--remove-label", l] for l in old if l != "fx:backlog"), []))
                gh("issue", "comment", n, "--repo", repo, "--body",
                   f"Owner sent change notes from the dashboard; the local model builds them in #{fix}. "
                   "This gate comes back to the owner when that is merged.")
                _cache.clear()
                return {"ok": True, "message": f"Filed #{fix} with your notes; #{n} comes back to you when it is merged."}
            to_plan(n, f"## Owner answer ({stamp}), binding for this issue\n\n{text}", note=text)
            gh("issue", "comment", n, "--repo", repo, "--body",
               "<!-- factory -->\nOwner answered on the dashboard; the answer is in the issue body. Back to planning.")
            msg = f"Answer saved on #{n}; it goes back to planning on the next pass."
        else:
            return {"ok": False, "message": f"unknown action {action}"}
    except Exception as e:  # report to the page, never raise into the dashboard
        return {"ok": False, "message": str(e)}
    _cache.clear()
    return {"ok": True, "message": msg}


WEEK = 7 * 24 * 3600


def review_trend(rows, now):
    """Review verdicts ([time, key, "pass"|"fail"], kept by review.record_review) for this week and last week."""
    def week(lo, hi):
        got = [r for r in rows if lo <= now - r[0] < hi]
        fails = sum(r[2] == "fail" for r in got)
        return {"reviews": len(got), "fails": fails, "rate": round(100 * fails / len(got)) if got else None}
    return {"this_week": week(0, WEEK), "last_week": week(WEEK, 2 * WEEK)}


def trend_line(t):
    show = lambda w: f"{w['rate']}% ({w['fails']} of {w['reviews']})" if w["reviews"] else "no reviews"
    return f"Review fail rate: this week {show(t['this_week'])}, last week {show(t['last_week'])}."


MIN_ISSUES = 5  # finished issues a lessons version needs before it is compared
AB_MIN = 30  # issues each A/B arm needs before the arms are compared: below that a 15-point gap is noise


def is_holdout(row):
    """A review of an issue in the A/B holdout arm (review.lessons_arm): it saw no lessons, so it never scores a
    lessons version."""
    return len(row) > 5 and row[5] == "holdout"


def lessons_scores(rows, runs=()):
    """For each lessons version, in the order it went live: the issues whose first review ran under it,
    the share that passed the first review, the average review rounds, and the cost
    (review.record_run rows): agent minutes per issue, and tokens per issue over the issues whose every run
    reported tokens (None when none did)."""
    rows = [r for r in rows if not is_holdout(r)]
    cost = {}
    for r in runs:
        cost.setdefault(r[1], []).append(r)
    by_key = {}
    for r in sorted(rows, key=lambda r: r[0]):
        by_key.setdefault(r[1], []).append(r)
    versions = {}
    for got in by_key.values():
        verdicts = [r[2] for r in got]
        version = (got[0][3] if len(got[0]) > 3 else "") or "unknown"
        entry = versions.setdefault(version, [got[0][0], []])
        if got[0][0] > entry[0]:
            entry[0] = got[0][0]
        entry[1].append((len(verdicts), verdicts[0] == "pass", cost.get(got[0][1], [])))
    out = []
    for version, (_, done) in sorted(versions.items(), key=lambda kv: kv[1][0]):
        rounds = [n for n, _, _ in done]
        full = [sum(r[3] for r in c) for _, _, c in done if c and all(r[3] is not None for r in c)]
        out.append({"version": version, "issues": len(rounds), "first_try": round(100 * sum(first for _, first, _ in done) / len(rounds)),
                    "rounds": round(sum(rounds) / len(rounds), 1),
                    "minutes": round(sum(r[2] for _, _, c in done for r in c) / 60 / len(done), 1),
                    "tokens": round(sum(full) / len(full)) if full else None})
    return out


def lessons_verdict(scores):
    """The newest lessons version against the one before: better, worse, same or too early."""
    ready = [s for s in scores if s["issues"] >= MIN_ISSUES]
    if len(scores) < 2 or len(ready) < 2 or ready[-1] is not scores[-1]:
        return "too early"
    new, old = ready[-1], ready[-2]
    a, b = (new["first_try"], -new["rounds"]), (old["first_try"], -old["rounds"])
    mo, mn = old.get("minutes") or 0, new.get("minutes") or 0
    dearer, cheaper = mo > 0 and mn > 1.25 * mo, mo > 0 and mn <= 0.8 * mo  # 25% more agent time; 20% less
    if a > b:
        return "costly" if dearer else "better"
    if a < b:
        return "worse"
    return "better" if cheaper else "worse" if dearer else "same"


MIN_FAILS = 3  # fails of one kind before a change in that kind counts as real, not noise

KINDS_SINCE = 1_797_888_000  # 2026-12-21: review.fail_kinds got new names; older rows cannot be compared


def kind_changes(rows):
    """Kinds of failure (review.fail_kinds) whose share of reviews rose ("broken") or fell ("fixed") by 10
    points or more from the lessons version before to the newest one; each version needs MIN_ISSUES reviews."""
    order, per = [], {}
    for r in sorted(rows, key=lambda r: r[0]):
        if len(r) < 5 or is_holdout(r) or r[0] < KINDS_SINCE:
            continue  # rows from before the kinds had these names
        if r[3] in per:
            order.remove(r[3])
        order.append(r[3])
        per.setdefault(r[3], []).append(r[4])
    out = {"broken": [], "fixed": []}
    if len(order) < 2 or min(len(per[v]) for v in order[-2:]) < MIN_ISSUES:
        return out
    old, new = per[order[-2]], per[order[-1]]
    for kind in sorted({k for ks in old + new for k in ks}):
        a, b = (sum(kind in ks for ks in got) for got in (old, new))
        pa, pb = round(100 * a / len(old)), round(100 * b / len(new))
        if pb - pa >= 10 and b >= MIN_FAILS:
            out["broken"].append((kind, pa, pb))
        elif pa - pb >= 10 and a >= MIN_FAILS:
            out["fixed"].append((kind, pa, pb))
    return out


def holdout_scores(rows):
    """The A/B holdout (owner 2026-12-16): for each arm ("lessons", "holdout"), over the reviews that recorded an arm,
    the issues reviewed, the share whose first review passed (open and failing issues count too), the share that
    passed by now, and the average review rounds until the pass. Both arms ran on the same days, models and queue."""
    by_key = {}
    for r in sorted((r for r in rows if len(r) > 5 and r[5]), key=lambda r: r[0]):
        by_key.setdefault(r[1], []).append(r)
    arms = {}
    for got in by_key.values():
        verdicts = [r[2] for r in got]
        arms.setdefault(got[0][5], []).append(verdicts.index("pass") + 1 if "pass" in verdicts else 0)
    out = {}
    for arm, rounds in arms.items():
        passed = [n for n in rounds if n]
        out[arm] = {"issues": len(rounds), "first_try": round(100 * rounds.count(1) / len(rounds)),
                    "passed": round(100 * len(passed) / len(rounds)),
                    "rounds": round(sum(passed) / len(passed), 1) if passed else None}
    return out


def holdout_verdict(arms):
    """("helping" | "hurting" | "no clear difference" | "too early", points, low, high): the first-review pass rate of
    the lessons arm minus the holdout arm, with a 95% range (normal approximation). Too early below AB_MIN per arm."""
    a, b = arms.get("lessons"), arms.get("holdout")
    if not a or not b or min(a["issues"], b["issues"]) < AB_MIN:
        return "too early", None, None, None
    p1, p2 = a["first_try"] / 100, b["first_try"] / 100
    se = (p1 * (1 - p1) / a["issues"] + p2 * (1 - p2) / b["issues"]) ** 0.5
    d = 100 * (p1 - p2)
    low, high = round(d - 196 * se), round(d + 196 * se)
    verdict = "helping" if low > 0 else "hurting" if high < 0 else "no clear difference"
    return verdict, round(d), low, high


HOLDOUT_TEXT = {
    "helping": "The lessons help: keep them.",
    "hurting": "The lessons HURT: issues without them pass more first reviews. Cut or rewrite the lessons.",
    "no clear difference": "No clear difference yet between the arms: do not add lessons on the strength of this.",
    "too early": f"Too early to compare the arms: each needs {AB_MIN} reviewed issues.",
}


def holdout_lines(rows):
    """The A/B holdout result as text for the retro and the status page ("" when no review recorded an arm)."""
    arms = holdout_scores(rows)
    if not arms:
        return ""
    parts = []
    for arm, label in (("lessons", "with lessons"), ("holdout", "holdout, no lessons")):
        s = arms.get(arm)
        if s:
            rounds = f", {s['rounds']} rounds to pass" if s["rounds"] is not None else ""
            parts.append(f"{label}: {s['issues']} issues, {s['first_try']}% passed the first review, "
                         f"{s['passed']}% passed by now{rounds}")
    verdict, d, low, high = holdout_verdict(arms)
    gap = f" Difference {d:+d} points (95% range {low:+d} to {high:+d})." if d is not None else ""
    return "A/B holdout, " + "; ".join(parts) + "." + gap + " " + HOLDOUT_TEXT[verdict]


VERDICT_TEXT = {
    "better": "The newest lessons are better than the version before.",
    "worse": "The newest lessons are WORSE than the version before: revert the last lessons change.",
    "same": "The newest lessons score the same as the version before.",
    "costly": ("The newest lessons pass more reviews but cost 25% or more agent time per issue: keep them only if the "
               "gain is worth it, else make them shorter."),
    "too early": f"Too early to compare: each lessons version needs {MIN_ISSUES} finished issues.",
}


def score_lines(scores, rows=()):
    def cost(s):
        if not s.get("minutes"):
            return ""
        tokens = f" and {s['tokens']} tokens" if s.get("tokens") else ""
        return f", {s['minutes']} agent minutes{tokens} per issue"
    lines = [f"Lessons {s['version']}: {s['issues']} issues, {s['first_try']}% passed the first review, "
             f"{s['rounds']} review rounds on average{cost(s)}." for s in scores[-3:]]
    lines.append(VERDICT_TEXT[lessons_verdict(scores)])
    c = kind_changes(rows)
    for name, label in (("broken", "Broken since the last lessons change"), ("fixed", "Fixed")):
        if c[name]:
            lines.append(f"{label}: " + ", ".join(f"{k} ({a}% to {b}% of reviews)" for k, a, b in c[name]) + ".")
    ab = holdout_lines(rows)
    if ab:
        lines.append(ab)
    return "\n".join(lines)


def snapshot(project):
    now = time.time()
    cfg = project_file(project)
    repo = cfg["repo"]
    home = os.path.expanduser(cfg.get("home", f"~/.forgewright/{project}"))
    try:
        st = json.load(open(os.path.join(home, f"state-{project}.json")))
    except (OSError, ValueError):
        st = {}
    log = tail(os.path.join(home, "review.log"), 60)
    reviewed = reviews_from_log(tail(os.path.join(home, "review.log"), 2000))
    iss = issues(repo)
    for i in iss["closed"]:
        i["review"] = reviewed.get(f"{cfg.get('key_prefix', project.upper()[:3])}-{i['number']}", "")
    return {
        "project": project, "repo": repo, "at": now,
        "host": {**timer(project), "paused": os.path.exists(os.path.join(home, "PAUSE"))},
        "builders": {"local_model": cfg.get("opencode_model"), "claude_model": cfg.get("claude_model"),
                     "claude_up": st.get("claude_ok"), "model_down": st.get("model_down", {})},
        "now": st.get("now"),
        "inbox": inbox(repo),
        "llm": llm(cfg.get("opencode_model", "")),
        "roles": roles(cfg),
        "lanes": lanes(st, now, project),
        "issues": iss,
        "prs": prs(repo),
        "learning": {"trend": trend_line(review_trend(st.get("reviews") or [], now)),
                     "scores": score_lines(lessons_scores(st.get("reviews") or [], st.get("runs") or []),
                                           st.get("reviews") or []),
                     "lessons_file": cfg.get("lessons_file") or ""},
        "alarms": [{"key": k, "at": v} for k, v in sorted((st.get("alarmed") or {}).items(), key=lambda kv: -kv[1])][:10],
        "log": [l for l in log if not re.match(r"^\s*$", l)],
    }


def projects():
    folder = os.path.join(HERE, "projects")
    names = sorted(f[:-5] for f in os.listdir(folder) if f.endswith(".toml")) if os.path.isdir(folder) else []
    return [n for n in names if project_file(n).get("backend") == "github"]


if __name__ == "__main__":
    print(json.dumps(snapshot(sys.argv[1] if len(sys.argv) > 1 else projects()[0]), indent=1, default=str))
