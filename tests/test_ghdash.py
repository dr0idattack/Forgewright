import json
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

import ghdash

SNAP = {
    "project": "demo", "repo": "o/r", "at": 0,
    "host": {"timer": "active", "enabled": "enabled", "pass_running": False, "last_exit": "0", "last_pass": "", "paused": False},
    "builders": {"local_model": "lmstudio/m", "claude_model": "sonnet", "claude_up": True, "model_down": {}},
    "now": None,
    "inbox": [
        {"kind": "pr", "number": 7, "issue": 3, "title": "Add <b>beep</b>", "url": "https://x/7", "why": "Waits.",
         "play": "", "branch": "opencode/ab-3", "sounds": ["assets/a.wav"]},
        {"kind": "issue", "state": "fx:needs-owner", "number": 4, "title": "Which color?", "url": "https://x/4",
         "why": "<script>alert(1)</script>", "gate": False, "images": []},
        {"kind": "issue", "state": "fx:needs-owner", "number": 5, "title": "Art gate", "url": "https://x/5",
         "why": "Look.", "gate": True, "images": ["docs/review/a.png"]},
    ],
    "llm": {"configured": "lmstudio/m", "served_by": "m", "loaded": ["m"], "recent": []},
    "roles": [{"role": "Builder (default)", "who": "OpenCode", "model": "lmstudio/m"}],
    "lanes": [{"lane": "Claude", "busy": True, "issue": "AB-3", "model": "sonnet", "running": True, "minutes": 4,
               "log": ["line"]}, {"lane": "OpenCode (local)", "busy": False}],
    "issues": {"counts": {"fx:plan": 1, "fx:backlog": 2}, "active": {"fx:plan": [{"number": 9, "title": "Plan me",
               "owner": "local", "gate": False, "updated": ""}]}, "closed": [{"number": 1, "title": "Done one", "review": "pass by codex"}]},
    "prs": [{"number": 7, "title": "Add beep", "review": "success", "review_text": "pass", "url": "https://x/7"}],
    "alarms": [], "log": ["pass ok"],
}


class Render(unittest.TestCase):
    def page(self):
        return ghdash.render(SNAP, ["demo"], "TOKEN", "")

    def test_text_from_github_is_escaped(self):
        page = self.page()
        self.assertNotIn("<script>alert(1)", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<b>beep</b>", page)

    def test_inbox_buttons_carry_the_token_and_the_right_numbers(self):
        page = self.page()
        self.assertIn('name="token" value="TOKEN"', page)
        self.assertIn('name="action" value="approve"><input type="hidden" name="number" value="3"', page)  # the PR's issue
        self.assertIn('name="action" value="reject"><input type="hidden" name="number" value="7"', page)
        self.assertIn('name="action" value="answer"><input type="hidden" name="number" value="4"', page)
        self.assertIn('/file?project=demo&amp;branch=main&amp;path=docs/review/a.png', page)
        self.assertIn('/file?project=demo&amp;branch=opencode/ab-3&amp;path=assets/a.wav', page)

    def test_header_has_the_forgewright_logo(self):
        page = self.page()
        self.assertIn('<img src="/logo.svg" alt="Forgewright"', page)
        self.assertIn('<link rel="icon" href="/logo.svg">', page)

    def test_shows_lanes_stages_and_prs(self):
        page = self.page()
        for text in ("AB-3", "Plan me", "fx:plan", "Add beep", "Done one", "pass ok"):
            self.assertIn(text, page)


class Server(unittest.TestCase):
    def setUp(self):
        self.acts = []
        patches = [mock.patch.object(ghdash.ghstatus, "snapshot", lambda p: SNAP),
                   mock.patch.object(ghdash.ghstatus, "projects", lambda: ["demo"]),
                   mock.patch.object(ghdash.ghstatus, "act", lambda *a: self.acts.append(a) or {"ok": True, "message": "done"}),
                   mock.patch.object(ghdash.ghstatus, "pr_file", lambda *a: (None, None))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.srv = ghdash.make_server(0, token="T0K")
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def post(self, fields, headers=None):
        req = urllib.request.Request(self.base + "/act", data=urllib.parse.urlencode(fields).encode(), headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""

    def test_page_and_json(self):
        with urllib.request.urlopen(self.base + "/?project=demo") as r:
            self.assertIn("Which color?", r.read().decode())
        with urllib.request.urlopen(self.base + "/api?project=demo") as r:
            self.assertEqual(json.load(r)["repo"], "o/r")

    def test_unknown_project_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.base + "/api?project=../../etc")
        self.assertEqual(e.exception.code, 404)

    def test_action_needs_the_token(self):
        self.assertEqual(self.post({"project": "demo", "action": "approve", "number": "3", "token": "bad"})[0], 403)
        self.assertEqual(self.acts, [])

    def test_action_from_another_host_name_is_refused(self):  # DNS rebinding: a web page that renames itself
        code, _ = self.post({"project": "demo", "action": "approve", "number": "3", "token": "T0K"},
                            {"Host": "evil.example:80"})
        self.assertEqual(code, 403)
        self.assertEqual(self.acts, [])

    def test_action_with_the_token_runs_and_shows_the_result(self):
        code, page = self.post({"project": "demo", "action": "answer", "number": "4", "text": "Blue", "token": "T0K"})
        self.assertEqual(code, 200)
        self.assertEqual(self.acts, [("demo", "answer", "4", "Blue")])
        self.assertIn("done", page)

    def test_logo_is_served(self):
        with urllib.request.urlopen(self.base + "/logo.svg") as r:
            self.assertEqual(r.headers["Content-Type"], "image/svg+xml")
            self.assertIn(b"<svg", r.read())

    def test_missing_file_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.base + "/file?project=demo&branch=main&path=docs/x.png")
        self.assertEqual(e.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
