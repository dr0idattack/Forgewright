#!/usr/bin/env python3
"""The factory dashboard for GitHub-backend projects: one local web page over ghstatus.py.

  python3 github/ghdash.py [port]      then open http://127.0.0.1:3458   (default port 3458)

It shows the inbox (what waits for the owner), the lanes, the stages, the PRs and the log, and it refreshes
every 20 s. The inbox buttons call ghstatus.act() and change GitHub. So the server listens on 127.0.0.1 only,
accepts only a 127.0.0.1/localhost Host header (no DNS rebinding) and needs a token that only its own page holds.
"""
import hmac
import html
import json
import os
import secrets
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ghstatus

LOGO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "img", "forgewright-logo.svg")

PORT = 3458
CSS = """body{font:14px system-ui,sans-serif;margin:0;background:#f6f9fc;color:#16202b}
header{background:#1c2631;color:#d9e3ec;padding:10px 18px;display:flex;gap:18px;align-items:center;flex-wrap:wrap}
header b{font-size:22px;font-family:Georgia,serif;color:#a9c4e0}header img{height:48px}header a{color:#a9c4e0}main{padding:0 18px 30px;max-width:1100px}
h2{color:#1f4e85;border-bottom:2px solid #4a7bb0;padding-bottom:3px;margin-top:26px}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #d5dfea;padding:5px 8px;text-align:left;vertical-align:top}
th{background:#e8eef5}.card{background:#fff;border:1px solid #d5dfea;border-left:4px solid #4a7bb0;padding:10px 12px;margin:10px 0}
.why{white-space:pre-wrap;margin:6px 0}.msg{background:#e3ecf5;border:1px solid #4a7bb0;padding:8px 12px;margin-top:14px}
.bad{color:#b3261e;font-weight:600}.ok{color:#1e7b3a}pre{background:#0e1318;color:#d9e3ec;padding:8px;overflow:auto;font-size:12px}
form{display:inline-block;margin:4px 8px 0 0}form:has(textarea){display:block;max-width:560px}textarea{width:100%;min-height:50px}img{max-width:420px;display:block;margin:6px 0}"""
RELOAD = """<script>setInterval(function(){var t=document.querySelector('textarea:focus');
var typed=[].some.call(document.querySelectorAll('textarea,input[name=text]'),function(e){return e.value});
if(!t&&!typed)location.href='/?project='+encodeURIComponent(%s)},20000)</script>"""


def e(v):
    return html.escape("" if v is None else str(v))


def form(project, token, action, number, label, text=None):
    box = (f'<textarea name="text" placeholder="{e(text)}"></textarea>' if text else "")
    return (f'<form method="post" action="/act"><input type="hidden" name="project" value="{e(project)}">'
            f'<input type="hidden" name="token" value="{e(token)}">'
            f'<input type="hidden" name="action" value="{e(action)}"><input type="hidden" name="number" value="{e(number)}">'
            f'{box}<button>{e(label)}</button></form>')


def file_url(project, branch, path):
    q = urllib.parse.urlencode({"project": project, "branch": branch, "path": path},
                               quote_via=lambda s, safe, enc, err: urllib.parse.quote(s, safe="/"))
    return e(f"/file?{q}")


def inbox_card(it, project, token):
    head = f'<b><a href="{e(it["url"])}">#{e(it["number"])}</a> {e(it["title"])}</b>'
    body = f'<div class="why">{e(it.get("why"))}</div>'
    if it["kind"] == "pr":
        body += "".join(f'<audio controls src="{file_url(project, it["branch"], s)}"></audio> {e(s)}<br>' for s in it.get("sounds", []))
        if it.get("issue"):
            body += form(project, token, "approve", it["issue"], f"Approve (issue #{it['issue']})")
        body += form(project, token, "reject", it["number"], "Reject the PR", "Why? (goes back to the planner)")
    else:
        body += "".join(f'<img src="{file_url(project, "main", p)}" alt="{e(p)}">' for p in it.get("images", []))
        if it.get("gate"):
            body += form(project, token, "approve", it["number"], "Approve the gate")
            body += form(project, token, "answer", it["number"], "Send change notes", "What to change")
        else:
            body += form(project, token, "answer", it["number"], "Send the answer", "Your answer")
    return f'<div class="card">{head} <small>{e(it.get("state", "PR"))}</small>{body}</div>'


def table(head, rows):
    return ("<table><tr>" + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>")


def render(s, projects, token, message):
    p, h = s["project"], s["host"]
    tabs = " ".join(f'<a href="/?project={e(x)}">{e(x)}</a>' for x in projects)
    state = ('<span class="bad">PAUSED</span>' if h.get("paused") else
             f'timer {e(h.get("timer"))}' + (" · pass running" if h.get("pass_running") else "")
             + ("" if h.get("last_exit") in ("", "0") else f' · <span class="bad">last exit {e(h["last_exit"])}</span>'))
    out = [f'<!doctype html><meta charset="utf-8"><title>Forgewright: {e(p)}</title><link rel="icon" href="/logo.svg"><style>{CSS}</style>',
           f'<header><img src="/logo.svg" alt="Forgewright"><b>Forgewright</b><span>{e(s["repo"])}</span><span>{state}</span><span>{tabs}</span></header><main>']
    if message:
        out.append(f'<div class="msg">{e(message)}</div>')
    out.append(f'<h2>Inbox ({len(s["inbox"])})</h2>')
    out += [inbox_card(it, p, token) for it in s["inbox"]] or ["<p>Nothing waits for you.</p>"]
    out.append("<h2>Lanes</h2>")
    out.append(table(["Lane", "Issue", "Model", "Minutes", "State"], [
        [e(l["lane"]), e(l.get("issue")), e(l.get("model")), e(l.get("minutes")),
         ("" if not l.get("busy") else '<span class="ok">running</span>' if l.get("running") else '<span class="bad">stopped</span>')
         + (f'<details><summary>log</summary><pre>{e(chr(10).join(l.get("log") or []))}</pre></details>' if l.get("log") else "")]
        for l in s["lanes"]]))
    iss = s["issues"]
    out.append("<h2>Stages</h2><p>" + " · ".join(f"{e(k)}: {v}" for k, v in iss["counts"].items() if v) + "</p>")
    out.append(table(["Stage", "Issue", "Owner"], [[e(st), f'#{e(i["number"])} {e(i["title"])}' + (" (gate)" if i.get("gate") else ""), e(i.get("owner"))]
                                                   for st, rows in iss["active"].items() for i in rows]))
    out.append("<h2>Open PRs</h2>")
    out.append(table(["PR", "Review"], [[f'<a href="{e(r.get("url"))}">#{e(r["number"])}</a> {e(r["title"])}',
                                         f'{e(r.get("review"))} {e(r.get("review_text"))}'] for r in s["prs"]]))
    out.append("<h2>Recently closed</h2>")
    out.append(table(["Issue", "Review"], [[f'#{e(i["number"])} {e(i["title"])}', e(i.get("review"))] for i in iss["closed"]]))
    b, llm = s["builders"], s.get("llm") or {}
    out.append("<h2>Models</h2>")
    out.append(table(["Role", "Who", "Model"], [[e(r["role"]), e(r["who"]), e(r["model"])] for r in s["roles"]]))
    out.append(f'<p>Local model: {e(llm.get("configured"))}, served as {e(llm.get("served_by") or "not loaded")}. '
               f'Claude up: {e(b.get("claude_up"))}. Down: {e(", ".join(b.get("model_down") or {}) or "none")}.</p>')
    learn = s.get("learning") or {}
    if learn:
        lessons = (f'Lessons file: <code>{e(learn["lessons_file"])}</code> (the daily retro updates it).'
                   if learn.get("lessons_file") else "No lessons file: set <code>lessons_file</code> in the project file.")
        out.append(f'<h2>Learning</h2><p>{e(learn.get("trend"))}</p><div class="why">{e(learn.get("scores"))}</div><p>{lessons}</p>')
    if s["alarms"]:
        out.append("<h2>Alarms</h2>" + table(["Alarm"], [[e(a["key"])] for a in s["alarms"]]))
    out.append(f'<h2>Log</h2><pre>{e(chr(10).join(s["log"][-40:]))}</pre></main>')
    out.append(RELOAD % json.dumps(p))
    return "".join(out)


def make_server(port=PORT, token=None):
    token = token or secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body=b"", kind="text/html; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            port_now = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port_now}", f"localhost:{port_now}")

        def project(self, q):
            names = ghstatus.projects()
            want = (q.get("project") or [names[0] if names else ""])[0]
            return want if want in names else None

        def page(self, project, message=""):
            snap = ghstatus.snapshot(project)
            self.send(200, render(snap, ghstatus.projects(), token, message).encode())

        def do_GET(self):
            if not self.local():
                return self.send(403)
            url = urllib.parse.urlparse(self.path)
            if url.path == "/logo.svg":
                with open(LOGO, "rb") as f:
                    return self.send(200, f.read(), "image/svg+xml")
            q = urllib.parse.parse_qs(url.query)
            project = self.project(q)
            if not project:
                return self.send(404, b"no such GitHub-backend project")
            if url.path == "/":
                return self.page(project)
            if url.path == "/api":
                return self.send(200, json.dumps(ghstatus.snapshot(project), default=str).encode(), "application/json")
            if url.path == "/file":
                data, kind = ghstatus.pr_file(project, q.get("branch", [""])[0], q.get("path", [""])[0])
                return self.send(200, data, kind) if data else self.send(404)
            self.send(404)

        def do_POST(self):
            size = min(int(self.headers.get("Content-Length") or 0), 100_000)
            q = urllib.parse.parse_qs(self.rfile.read(size).decode("utf8", "replace"))
            got = (q.get("token") or [""])[0]
            if not self.local() or self.path != "/act" or not hmac.compare_digest(got, token):
                return self.send(403)
            project = self.project(q)
            if not project:
                return self.send(404)
            one = lambda k: (q.get(k) or [""])[0]
            r = ghstatus.act(project, one("action"), one("number"), one("text"))
            self.page(project, ("" if r.get("ok") else "Failed: ") + r.get("message", ""))

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    srv = make_server(int(sys.argv[1]) if len(sys.argv) > 1 else PORT)
    print(f"factory dashboard on http://127.0.0.1:{srv.server_address[1]}", flush=True)
    srv.serve_forever()
