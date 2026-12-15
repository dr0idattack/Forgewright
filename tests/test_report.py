import unittest
import os
from unittest import mock
from report import build_report

class ReportTests(unittest.TestCase):
    def test_report_lists_merged_work_and_what_needs_owner(self):
        merged = [{"number": 31, "title": "PLA-42: creature sound", "url": "u31", "additions": 80, "deletions": 4}]
        owner = [{"number": 33, "title": "PLA-44: store copy", "url": "u33"}]
        working = ["PLA-43 (claude)"]
        subject, body = build_report("Nov 10", merged, owner, working, "nightly gate passed on abc123")
        self.assertEqual(subject, "Appone factory, Nov 10: 1 merged, 1 needs you")
        self.assertIn("#31 PLA-42: creature sound (+80/-4)\n  u31", body)
        self.assertIn("#33 PLA-44: store copy\n  u33", body)
        self.assertIn("PLA-43 (claude)", body)
        self.assertIn("nightly gate passed on abc123", body)

    def test_phone_line(self):
        _, body = build_report("Nov 10", [], [], [], "", phone="installed abc1234 at 07:15")
        self.assertIn("Phone build: installed abc1234 at 07:15", body)

    def test_quiet_day(self):
        subject, body = build_report("Nov 11", [], [], [], "")
        self.assertEqual(subject, "Appone factory, Nov 11: 0 merged")
        self.assertIn("Nothing merged", body)

class DigestReposTests(unittest.TestCase):
    def test_digest_covers_every_report_repo(self):
        """The daily digest lists needs-owner PRs of Appone and Appfive (owner 2026-11-26)."""
        import report
        seen = []
        def fake(*args, repo=None):
            seen.append(repo)
            return [{"number": 1, "title": "t", "url": "u", "additions": 0, "deletions": 0}]
        with mock.patch.object(report, "REPOS", ["o/a", "o/b"]), mock.patch.object(report, "gh_json", fake):
            merged, owner = report.prs_across_repos()
        self.assertEqual(sorted(set(seen)), ["o/a", "o/b"])
        self.assertEqual([p["title"] for p in owner], ["a: t", "b: t"])
        self.assertEqual(len(merged), 2)


class SmtpSendTests(unittest.TestCase):
    """Mail.app wraps scripted mail in a quote block (owner saw a bar and indent, 2026-11-22), so mail goes
    through Gmail SMTP when the app password is in the keychain."""

    def test_plain_mail_from_the_factory_through_gmail(self):
        import report
        sent = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                sent.append(("connect", host, port))
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def login(self, user, pw): sent.append(("login", user, pw))
            def send_message(self, msg): sent.append(("send", msg))

        with mock.patch.object(report, "FACTORY_FROM", "factory@example.com"):
            report.smtp_send("owner@example.com", "Hi", "Line one\nLine two", "pw", smtp=FakeSMTP)
        self.assertEqual(sent[0], ("connect", "smtp.gmail.com", 465))
        self.assertEqual(sent[1], ("login", "factory@example.com", "pw"))
        msg = sent[2][1]
        self.assertEqual(msg["From"], "Example Factory <factory@example.com>")
        self.assertEqual(msg["To"], "owner@example.com")
        self.assertEqual(msg.get_content_type(), "text/plain")
        self.assertEqual(msg.get_content().strip(), "Line one\nLine two")


if __name__ == "__main__":
    unittest.main()


def test_report_shows_agent_spend_lines():
    _, body = build_report("Dec 9", [], [], [], "", spend=["Claude agent spend: $4.50", "- PLA-2: $3.00"])
    assert "Claude agent spend: $4.50\n- PLA-2: $3.00" in body


class MailReadyTests(unittest.TestCase):
    def test_ready_needs_all_three_settings(self):
        import report
        keys = ("REPORT_EMAIL", "FACTORY_MAIL_FROM", "FACTORY_SMTP_PASSWORD")
        saved = report.get
        try:
            report.get = lambda k, *a, **kw: "x" if k in keys else ""
            self.assertTrue(report.mail_ready())
            report.get = lambda k, *a, **kw: "x" if k in keys[:2] else ""
            self.assertFalse(report.mail_ready())
        finally:
            report.get = saved

    def test_recipient_without_any_setup_names_the_local_file(self):
        import report, tempfile
        saved = report.get, os.environ.get("HOME")
        report.get = lambda k, *a, **kw: ""
        os.environ["HOME"] = tempfile.mkdtemp()
        try:
            with self.assertRaises(SystemExit) as e:
                report.recipient()
            self.assertIn("factory.local.env", str(e.exception))
        finally:
            report.get = saved[0]
            os.environ["HOME"] = saved[1]


def test_linux_without_mail_pushes_the_report_to_the_phone():
    """The Linux host has no mail (owner 2026-12-15): the daily report goes to ntfy instead of failing."""
    import report
    sent, pushed = [], []
    with mock.patch.object(report, "mail_ready", return_value=False), mock.patch.object(report.sys, "platform", "linux"):
        report.deliver("Appone factory, Dec 15: 2 merged", "Merged:\n- #1 a", send=lambda *a: sent.append(a),
                       push=lambda *a, **kw: pushed.append(a))
    assert sent == []
    assert pushed == [("Appone factory, Dec 15: 2 merged", "Merged:\n- #1 a")]


def test_mac_still_mails_the_report():
    import report
    sent, pushed = [], []
    with mock.patch.object(report.sys, "platform", "darwin"), mock.patch.object(report, "recipient", return_value="o@x"):
        report.deliver("S", "B", send=lambda *a: sent.append(a), push=lambda *a, **kw: pushed.append(a))
    assert sent == [("o@x", "S", "B")] and pushed == []
