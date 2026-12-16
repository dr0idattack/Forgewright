import subprocess

import pytest

import report


class FakeMail:
    """Fake subprocess.run: every osascript call times out while Mail hangs; after a restart, sends work."""

    def __init__(self):
        self.hung, self.calls = True, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[0] == "osascript" and self.hung:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        if cmd[:3] == ["open", "-g", "-a"]:
            self.hung = False
        return subprocess.CompletedProcess(cmd, 0)


def restarts(fake):
    return [c for c in fake.calls if c[:3] == ["open", "-g", "-a"]]


def test_two_timeouts_and_a_failed_probe_restart_mail_once_and_send_again(tmp_path, capsys):
    fake = FakeMail()
    report.mail_app_send(["osascript", "-e", "send"], run=fake, state=tmp_path / "restart", now=lambda: 1000.0, sleep=lambda s: None)
    assert len(restarts(fake)) == 1
    assert ["pkill", "-x", "Mail"] in fake.calls
    assert fake.calls[-1] == ["osascript", "-e", "send"]  # the queued mail goes again
    assert "heal: restarted hung Mail" in capsys.readouterr().out


def test_second_hang_in_the_same_hour_does_not_restart(tmp_path):
    state = tmp_path / "restart"
    report.mail_app_send(["osascript", "-e", "send"], run=FakeMail(), state=state, now=lambda: 1000.0, sleep=lambda s: None)
    fake = FakeMail()
    with pytest.raises(subprocess.TimeoutExpired):
        report.mail_app_send(["osascript", "-e", "send"], run=fake, state=state, now=lambda: 1000.0 + 1800, sleep=lambda s: None)
    assert restarts(fake) == []


def test_responsive_mail_is_not_restarted(tmp_path):
    fake = FakeMail()

    def run(cmd, **kw):
        if "count of outgoing messages" in " ".join(cmd):
            fake.calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0)
        return fake(cmd, **kw)

    with pytest.raises(subprocess.TimeoutExpired):
        report.mail_app_send(["osascript", "-e", "send"], run=run, state=tmp_path / "restart", now=lambda: 1000.0, sleep=lambda s: None)
    assert restarts(fake) == []


class AppleEventTimeout(FakeMail):
    """The real hang: osascript exits 1 after its own 2-minute AppleEvent timeout with error -1712."""

    def __call__(self, cmd, **kw):
        if cmd[0] == "osascript" and self.hung:
            self.calls.append(cmd)
            if kw.get("check"):
                raise subprocess.CalledProcessError(1, cmd, stderr="execution error: Mail got an error: AppleEvent timed out. (-1712)")
            return subprocess.CompletedProcess(cmd, 1, stderr="AppleEvent timed out. (-1712)")
        return super().__call__(cmd, **kw)


def test_applescript_timeout_error_counts_as_a_hang(tmp_path):
    fake = AppleEventTimeout()
    report.mail_app_send(["osascript", "-e", "send"], run=fake, state=tmp_path / "restart", now=lambda: 1000.0, sleep=lambda s: None)
    assert len(restarts(fake)) == 1


def test_other_send_errors_are_not_a_hang(tmp_path):
    def run(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd, stderr="Mail got an error: bad address")
    with pytest.raises(subprocess.CalledProcessError):
        report.mail_app_send(["osascript", "-e", "send"], run=run, state=tmp_path / "restart", now=lambda: 1000.0, sleep=lambda s: None)
