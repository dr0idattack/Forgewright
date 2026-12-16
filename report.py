#!/usr/bin/env python3
"""Daily factory report: mail (Gmail SMTP or Mail.app), or on Linux without mail a phone push through ntfy.
Run it each morning. Recipient: REPORT_EMAIL. `--print` shows it without sending. The GitHub backend reads the
factory state and review.log; the Linear backend reads Cyrus through mac/."""
import json
import os
import re
import subprocess
import sys
import time

import localcfg
import projectcfg
from localcfg import get

BACKEND = projectcfg.get("backend", "linear", local=False)
REPO = get("FACTORY_REPO", "") or projectcfg.get("repo", "owner/repo")  # GitHub backend: the project's own repo
REPOS = get("FACTORY_REPORT_REPOS", REPO).split(",")  # the daily digest covers every factory project
FACTORY = os.path.expanduser("~/.cyrus/factory")
HOME = projectcfg.path("home", FACTORY)  # GitHub backend: state and review.log live here
# The status page link. A link to 127.0.0.1 only works on the Mac itself; elsewhere set dashboard_url, or it is left out.
STATUS_URL = projectcfg.get("dashboard_url", "", local=False) or ("http://127.0.0.1:3457" if sys.platform == "darwin" else "")


def build_report(day, merged, owner, working, nightly, phone="", spend=(), status=None):
    subject = f"{localcfg.PRIMARY} factory, {day}: {len(merged)} merged" + (f", {len(owner)} needs you" if owner else "")
    out = [f"Built and merged in the last 24 hours ({len(merged)}):"]
    out += [f"- #{p['number']} {p['title']} (+{p['additions']}/-{p['deletions']})\n  {p['url']}" for p in merged] \
        or ["- Nothing merged."]
    out += ["", f"Needs you, passed review but you must merge ({len(owner)}):"]
    out += [f"- #{p['number']} {p['title']}\n  {p['url']}" for p in owner] or ["- Nothing."]
    out += ["", "Agents working now:"]
    out += [f"- {w}" for w in working] or ["- None."]
    if nightly:
        out += ["", f"Nightly check: {nightly}"]
    if phone:
        out += [f"Phone build: {phone}"]
    if spend:
        out += ["", *spend]
    status = STATUS_URL if status is None else status
    if status:
        out += ["", f"Live status: {status}"]
    return subject, "\n".join(out)


def gh_json(*args, repo=None):
    r = subprocess.run(["gh", *args, "--repo", repo or REPO], capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout or "[]")


def prs_across_repos():
    """Merged-in-24h and needs-owner PRs of every repo in REPOS; titles get the repo name when there are several."""
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 86400))
    merged, owner = [], []
    for repo in REPOS:
        tag = (lambda p: {**p, "title": f"{repo.split('/')[-1]}: {p['title']}"}) if len(REPOS) > 1 else (lambda p: p)
        merged += [tag(p) for p in gh_json("pr", "list", "--state", "merged", "--search", f"merged:>={since}", "--limit",
                                           "100", "--json", "number,title,url,additions,deletions,headRefName", repo=repo)]
        owner += [tag(p) for p in gh_json("pr", "list", "--label", "needs-owner", "--json", "number,title,url", repo=repo)]
    return merged, owner


def mac_path():
    """status.py and cost.py are Mac-only scripts in mac/."""
    mac = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac")
    if mac not in sys.path:
        sys.path.insert(0, mac)


def elapsed(secs):
    secs = max(0, int(secs))
    return f"{secs // 3600}:{secs % 3600 // 60:02d}"


def github_agents(st, lanes, now=None):
    """GitHub backend: the builder job each lane runs now, from the factory state (no Cyrus, no ps)."""
    now = now or time.time()
    out = []
    for lane, job in lanes.items():
        j = st.get(job) or {}
        if j.get("key"):
            out.append(f"{j['key']} ({lane}, {j.get('model') or '?'}, up {elapsed(now - j.get('started', now))})")
    return out


def github_usage(merged, log_text, now=None):
    """GitHub backend: merged PRs per builder lane (branch prefix) and reviews per reviewer in the last 24 hours."""
    now = now or time.time()
    built = {}
    for p in merged:
        lane = (p.get("headRefName") or "").split("/")[0] or "?"
        built[lane] = built.get(lane, 0) + 1
    reviews, year = {}, time.localtime(now).tm_year
    for line in (log_text or "").splitlines():
        m = re.match(r"(\d\d-\d\d \d\d:\d\d:\d\d) review PR #\d+ .*: \w+ by (\S+)", line)
        if not m:
            continue
        t = time.mktime(time.strptime(f"{year}-{m.group(1)}", "%Y-%m-%d %H:%M:%S"))
        if t > now + 60:
            t = time.mktime(time.strptime(f"{year - 1}-{m.group(1)}", "%Y-%m-%d %H:%M:%S"))  # a December line read in January
        if now - t <= 86400:
            reviews[m.group(2)] = reviews.get(m.group(2), 0) + 1
    fmt = lambda d: ", ".join(f"{k} {v}" for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))) or "none"
    return [f"Merged by builder, last 24 hours: {fmt(built)}", f"Reviews, last 24 hours: {fmt(reviews)}"]


def gather_github(merged):
    import review  # the lane table and state path of this project
    try:
        st = json.load(open(review.STATE))
    except (OSError, ValueError):
        st = {}
    lanes = {lane: v["job"] for lane, v in review.GITHUB_LANES.items()}
    try:
        log_text = open(os.path.join(HOME, "review.log")).read()
    except OSError:
        log_text = ""
    return github_agents(st, lanes), github_usage(merged, log_text)


def gather():
    merged, owner = prs_across_repos()
    if BACKEND == "github":
        working, usage = gather_github(merged)
        return merged, owner, working, "", "", usage
    mac_path()
    from status import agents, cwd_of, run
    working = [f"{a['issue'] or '?'} ({a['agent']}, up {a['elapsed']})"
               for a in agents(run("ps", "-axo", "pid,etime,command"), cwd_of)]
    try:
        nightly = open(os.path.join(FACTORY, "nightly.log")).read().strip().splitlines()[-1]
    except (OSError, IndexError):
        nightly = ""
    try:
        p = json.load(open(os.path.join(FACTORY, "phone.json")))
        phone = f"installed {p['sha'][:7]} at {time.strftime('%b %-d %H:%M', time.localtime(p['at']))}"
    except (OSError, ValueError, KeyError):
        phone = ""
    try:
        from cost import issue_costs, report_lines
        spend = report_lines(issue_costs(since=time.time() - 86400))
    except OSError:
        spend = []
    return merged, owner, working, nightly, phone, spend


def recipient():
    if get("REPORT_EMAIL"):  # env or factory.local.env (linuxbox has no ~/.cyrus)
        return get("REPORT_EMAIL")
    env = os.path.expanduser("~/.cyrus/.env")
    for line in open(env) if os.path.exists(env) else ():
        if line.startswith("REPORT_EMAIL="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit("REPORT_EMAIL is not set: add it to factory.local.env (or ~/.cyrus/.env on the Mac)")


def mail_ready():
    """Linux mail is optional. It is ready only when factory.local.env has all three mail settings."""
    return bool(get("REPORT_EMAIL") and get("FACTORY_MAIL_FROM") and get("FACTORY_SMTP_PASSWORD"))


FACTORY_FROM = get("FACTORY_MAIL_FROM")
SMTP_KEYCHAIN = localcfg.PRIMARY.lower() + "-factory-smtp"


def smtp_password():
    if sys.platform != "darwin":  # Linux: the Gmail app password lives in factory.local.env (gitignored, chmod 600)
        return get("FACTORY_SMTP_PASSWORD") or None
    r = subprocess.run(["security", "find-generic-password", "-s", SMTP_KEYCHAIN, "-a", FACTORY_FROM, "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def smtp_send(to, subject, body, password, smtp=None):
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = f"{localcfg.NAME} <{FACTORY_FROM}>", to, subject
    msg.set_content(body)
    with (smtp or smtplib.SMTP_SSL)("smtp.gmail.com", 465, timeout=60) as s:
        s.login(FACTORY_FROM, password)
        s.send_message(msg)


def send(to, subject, body):
    # Gmail SMTP when the app password is in the keychain: Mail.app wraps scripted mail in a quote block,
    # so it looked like a reply or forward (owner, 2026-11-22). Mail.app stays the fallback.
    password = smtp_password()
    if password:
        return smtp_send(to, subject, body, password)
    if sys.platform != "darwin":
        raise RuntimeError("no SMTP password: set FACTORY_SMTP_PASSWORD (and REPORT_EMAIL, FACTORY_MAIL_FROM) "
                           "in factory.local.env")
    # Mail.app can hang for minutes; a run killed mid-send leaves its message in Gmail Drafts
    # and the queued retry sends a fresh copy. The long timeout makes that rare.
    script = '''on run argv
  tell application "Mail"
    set m to make new outgoing message with properties {sender:item 5 of argv & " <" & item 4 of argv & ">", subject:item 2 of argv, content:item 3 of argv, visible:false}
    tell m to make new to recipient at end of to recipients with properties {address:item 1 of argv}
    send m
  end tell
end run'''
    mail_app_send(["osascript", "-e", script, to, subject, body, FACTORY_FROM, localcfg.NAME])


MAIL_RESTART = os.path.expanduser("~/.cyrus/factory/mail-restart")  # epoch of the last restart of a hung Mail


def mail_app_send(cmd, run=subprocess.run, state=MAIL_RESTART, now=time.time, sleep=time.sleep):
    """Send through Mail.app. Two timeouts and a timed-out probe mean Mail hangs (-1712, 2026-12-15):
    restart it, at most once an hour, and send again."""
    for _ in range(2):
        try:
            return run(cmd, check=True, timeout=300, capture_output=True, text=True)
        except subprocess.TimeoutExpired as e:
            timed_out = e
        except subprocess.CalledProcessError as e:
            if "-1712" not in (e.stderr or ""):  # osascript's own AppleEvent timeout is the usual hang
                raise
            timed_out = e
    try:
        probe = run(["osascript", "-e", 'tell application "Mail" to count of outgoing messages'],
                    timeout=20, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        pass
    else:
        if "-1712" not in (probe.stderr or ""):
            raise timed_out  # Mail answers: not hung
    try:
        last = float(open(state).read())
    except (OSError, ValueError):
        last = float("-inf")  # never restarted
    if now() - last < 3600:
        raise timed_out
    os.makedirs(os.path.dirname(state), exist_ok=True)
    with open(state, "w") as f:
        f.write(str(now()))
    run(["pkill", "-x", "Mail"])
    sleep(5)
    if run(["pgrep", "-x", "Mail"]).returncode == 0:
        run(["pkill", "-9", "-x", "Mail"])
    run(["open", "-g", "-a", "Mail"])
    sleep(10)
    print("heal: restarted hung Mail")
    return run(cmd, check=True, timeout=300, capture_output=True, text=True)


def deliver(subject, body, send=send, push=None):
    """Mail the report. Linux without mail (owner 2026-12-15): push it to the phone through ntfy."""
    if sys.platform != "darwin" and not mail_ready():
        import phone_push
        (push or phone_push.push)(subject, body, priority="default", limit=4000)  # ntfy takes up to 4 KB
        return
    send(recipient(), subject, body)


if __name__ == "__main__":
    subject, body = build_report(time.strftime("%b %-d"), *gather())
    if "--print" in sys.argv:
        print(subject, body, sep="\n\n")
    else:
        deliver(subject, body)
        print(f"sent: {subject}")
