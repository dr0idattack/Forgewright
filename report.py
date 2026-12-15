#!/usr/bin/env python3
"""Daily Example Factory report, sent by email through Mail.app (the owner's Gmail account).
launchd runs it each morning. Recipient: REPORT_EMAIL in ~/.cyrus/.env. `--print` shows it without sending."""
import json
import os
import subprocess
import sys
import time

import localcfg
from localcfg import get

REPO = get("FACTORY_REPO", "owner/repo")
REPOS = get("FACTORY_REPORT_REPOS", REPO).split(",")  # the daily digest covers every factory project
FACTORY = os.path.expanduser("~/.cyrus/factory")


def build_report(day, merged, owner, working, nightly, phone="", spend=()):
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
    out += ["", "Live status: http://127.0.0.1:3457"]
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
        merged += [tag(p) for p in gh_json("pr", "list", "--state", "merged", "--search", f"merged:>={since}",
                                           "--limit", "100", "--json", "number,title,url,additions,deletions", repo=repo)]
        owner += [tag(p) for p in gh_json("pr", "list", "--label", "needs-owner", "--json", "number,title,url", repo=repo)]
    return merged, owner


def mac_path():
    """status.py and cost.py are Mac-only scripts in mac/."""
    mac = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac")
    if mac not in sys.path:
        sys.path.insert(0, mac)


def gather():
    merged, owner = prs_across_repos()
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
    subprocess.run(["osascript", "-e", script, to, subject, body, FACTORY_FROM, localcfg.NAME], check=True, timeout=300)


def deliver(subject, body, send=send, push=None):
    """Mail the report. Linux without mail (brainiac, owner 2026-12-15): push it to the phone through ntfy."""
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
