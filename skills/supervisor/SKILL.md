---
name: supervisor
description: Use when the owner asks to supervise a Forgewright factory, run the hourly factory check, or "check things are running", or when a lane, card, PR or main gate looks stuck.
---

# Factory supervisor

Supervise this install's Forgewright factory. Act, do not only report: repair a red main, move stuck cards, restart dead fix rounds, merge PRs that passed. Ask the owner only for what is the owner's (see Rules).

Keep tokens low: use `tail` and `grep`, never whole logs. If nothing needed action, reply "Factory check: all running." Else reply in one or two lines: what was stuck and what you did.

## 1. Learn the install

Never assume a project name, path or label. Find them:

1. **Live copy** (`<live>`): `~/.forgewright/factory` or `~/.cyrus/factory`. A host can have both: check each.
2. **Local rules:** read `<live>/supervisor.local.md` if it exists. It holds this owner's rules and extra checks. It wins over this file, but not over the owner's words in chat.
3. **Lanes.** Each project is one lane. Read only the settings you need, by name; never print a key, token, topic or password.

| | `backend = "github"` | Linear backend |
|---|---|---|
| Lanes | each `<live>/projects/*.toml` with this backend that has a timer | `FACTORY_SUPERVISE_REPOS` in `<live>/factory.local.env`: `repo:state-file` pairs |
| Repo | `repo` in the project file | the pair's repo, under `FACTORY_OWNER_LOGIN` |
| Log | `review.log` in the project's `home` | the state file's name with `review` for `state`, and `.log`, in `<live>` |
| State | `state-<project>.json` in `home` | the state file, in `<live>` |
| Supervisor | `github/supervise_gh.py`, log `supervise.log` in `home` | `mac/supervise.py`, log `<live>/supervise.log` |
| Live builder | `lanes` in the status JSON: `running` is true | a process with its folder in `~/.cyrus/*worktrees` (`lsof -d cwd`), or a new event in `~/.cyrus/cyrus.log` |
| Lock | `review-<project>.lock` in `home` | `review*.lock` in `<live>` |

4. **Timers:** on Linux `systemctl --user list-timers 'forgewright*'`; on macOS `launchctl list | grep factory`; else `crontab -l`. A lane with only one of the two, a timer or a setting, is a finding: tell the owner. A sample file from the Forgewright repo is not a lane.

## 2. Check each lane

Check all lanes, in parallel where you can. The supervisor timer already checks every 15 minutes: read its newest log entries first and do not redo its work. An old last entry is normal: it logs only when it finds a problem.

1. **Loop:** the timer's last run ended with 0, the log has no traceback since your last check (first check: the last 24 hours), and Cyrus runs (Linear backend only). For the GitHub backend, `python3 <live>/github/ghstatus.py <project>` prints the timer, lanes, inbox, issues and PRs as JSON. If it shows `paused`, the owner stopped the lane: leave it.
2. **Work:** list the open PRs and the cards in an active stage (GitHub: `fx:plan` to `fx:review`; Linear: In Progress and In Review). These are stuck:
   - a draft PR with a failed review and no live builder for 20 minutes;
   - a fix round that ended with no commit;
   - a card in a build or review stage with no live builder and no change for 3 hours;
   - a PR that passed review, with a green main, that no rule holds.
3. **Main gate:** the commit status `factory/main-gate` on the newest main (`gh api repos/<repo>/commits/<default branch>/status`). No status is normal when the lane has no `gate_command`.
4. **Local checks:** the extra checks in `supervisor.local.md`.

## 3. Act

Find the root cause in the log before you act. Then:

- **Stuck card:** restart it as the factory does. GitHub: replace its stage label with `fx:ready` if the issue has a step plan or needs none, else with `fx:plan`. Linear: post a comment that starts with the factory's handle (`@` + `FACTORY_BOT_LOGIN`) and says exactly what to do, then check `cyrus.log` for the new session.
- **Passed PR that no rule holds:** merge it, pinned to the reviewed commit (`gh pr merge --squash --match-head-commit <sha>`).
- **Your own PR** (a version bump, a hot fix): run the tests that read the files it changes before you merge it; a version bump merged untested turned a main red.
- **Red main:** repair it. If the host's tools are at fault (a missing SDK, a full disk), it is not a code fault: tell the owner the exact command once.
- **Fault in the factory:** fix it in the Forgewright source, not in the product repo: a failing test first, a PR, then `git pull --ff-only` in each live copy while you hold the lane's lock (`fcntl.lockf`). Add a `DECISIONS.md` entry.
- **After a repair by hand:** write the lesson in the lane's `lessons_file` (a path in the product repo), by the repo's normal way to change main. No `lessons_file`: skip this.
- **To reach the owner:** say it in this session. If the owner is away, also use `push()` in `phone_push.py`; it sends nothing without `FACTORY_NTFY_TOPIC`. Check the log or the card first, so that you do not tell the owner twice.
- **Queue:** a card that waits for a free builder is not stuck. Do not start it by hand.

Edit a state file only while you hold the lane's lock.

## Rules

- **Only the owner decides these.** Leave them, and tell the owner once what to decide:
  - cards with `gate:owner` or `owner:human`, or a title that starts with "Owner:" or ends with "(owner)";
  - new or changed sound or art that the owner has not approved;
  - money, credentials, data loss, a public release, and product rules (`AGENTS.md`, the PRD);
  - checks on a real device.
- **`fx:needs-owner` is not always the owner's.** Read the reason. Answer a plan question or a wrong review yourself; leave only the items above.
- **An approval stays approved.** Do not ask again. But approve only with the owner's own words: never write an approval that the owner did not give.
- **A comment you post on GitHub starts with `<!-- factory -->`.** Without it, the factory reads the comment as the owner's.
- **A check that cannot run is a finding.** Say so; do not report it as passed.
- **One heavy test at a time** on the factory host.
- Forgewright is public. Put no private name, repo, host or email in its code, tests, commits or PRs.
