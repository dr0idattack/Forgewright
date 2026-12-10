# Set up your own grayfactory (Forgewright)

A step-by-step guide to build a copy from zero. Read [how-it-works.md](how-it-works.md) first for the big picture.

**Pick the GitHub path.** Everything it needs is in this repo: GitHub Issues, a Linux box, `systemd`. The Linear
path also needs Cyrus and launchd jobs that are not in this repo (see the end).

Time: about 2 hours. You need a Linux machine that stays on, and a GitHub repo for the product you want built.

## 1. Install the tools

| Tool | Why | Check |
|---|---|---|
| Python 3.11+ | runs the factory (`tomllib`) | `python3 --version` |
| `git`, `gh` | clone, branches, PRs, issues | `gh auth status` |
| `claude` (Claude Code CLI) | head model + Claude builder lane + reviewer | `claude -p "say ok"` |
| `opencode` | local-model builder lane | `opencode --version` |
| a local model server (llama.cpp or LM Studio) | the local model, OpenAI-style API | `curl localhost:1234/v1/models` |
| Optional: `codex`, `agy` (Antigravity) | more builders and reviewers from other vendors | |
| Optional scanners: `gitleaks`, `semgrep`, `osv-scanner`, `ruff`, `shellcheck`, `gdlint` | free checks before the LLM review | |
| Your product's build/test tools (e.g. Godot, `uv`) | the acceptance checks | |

Log in to every CLI as the user that will run the factory. `gh` needs push and merge rights on the product repo.

## 2. Get the code

```sh
git clone https://github.com/dr0idattack/Forgewright ~/dev/grayfactory   # or your fork of it
cd ~/dev/grayfactory && python3 -m pytest -q   # on Linux a few Mac/host-only tests fail (xcodebuild lock, local opencode config)
```

## 3. Fit the model names to your subscriptions

The model tiers are in `review.py` (`TIERS`, near the top). Change the names to models you can use:

- `claude`: `plan` / `exec` / `easy` (default `opus` / `sonnet` / `haiku`).
- `opencode`: `easy` is the local model, as `<provider>/<model>` from step 4.
- `codex`, `antigravity`: only if you use them.

A local model's provider name must start with `lmstudio/`, `bonsai/` or `linuxbox/` (`LOCAL_PREFIXES`). Use
`lmstudio`: then the factory knows the model is local and gives it a Claude step plan.

## 4. Connect OpenCode to the local model

`~/.config/opencode/opencode.json`:

```json
{
  "provider": {
    "lmstudio": {
      "npm": "@ai-sdk/openai-compatible",
      "options": { "baseURL": "http://localhost:1234/v1" },
      "models": { "local-model": { "id": "<the id your server lists under /v1/models>" } }
    }
  }
}
```

Check: `opencode run -m lmstudio/local-model "say ok"`. The factory probes `<baseURL>/models` before it starts a job.

## 5. Write the project file

`projects/<project>.toml` (copy `projects/demogame.toml` and change it). The settings that matter:

```toml
repo = "<you>/<product>"
source = "~/.grayfactory/<project>/repo"   # the factory's own clone; never your working copy
home = "~/.grayfactory/<project>"          # lock, state, logs, worktrees
backend = "github"
host = "linux"
key_prefix = "AB"                          # issue keys AB-12, branches task/AB-12-...
owner_id = "<your GitHub login>"           # your comments count as the owner's
owner_login = "<your GitHub login>"
bot_id = "factory"
opencode_bin = "~/.local/bin/opencode"
opencode_model = "lmstudio/local-model"
claude_model = "sonnet"
lane_timeout = "90m"
reviewers = ["claude"]                     # add "antigravity" / "codex" for cross-vendor review
gate_command = ""                          # main gate on every new main; empty = none yet
targeted_tests = "Run the checks in the issue's Acceptance section."
acceptance_default = ["<your test command>"]
display_name = "<Product>"
lessons_file = "docs/lessons.md"           # optional: the daily retro keeps lessons here
# head = "codex"                           # optional: another head model (head.py)
```

Any setting can also come from an env var `FACTORY_<KEY>`; env vars win.

## 6. Personal settings

`~/dev/grayfactory/factory.local.env` (gitignored, `KEY=VALUE`):

```sh
FACTORY_NTFY_TOPIC=<a long random topic name>   # phone pushes via ntfy.sh; install the ntfy app and subscribe
REPORT_EMAIL=<you@example.com>                  # alarms and done mail
FACTORY_MAIL_FROM=<a Gmail address>
FACTORY_SMTP_PASSWORD=<a Gmail app password>    # without it, mail stays queued in mail-queue.json
```

## 7. Put work into GitHub Issues

Write a task board in the product repo, `TASKS.md`. One row per task, under `## ` section headings:

```
| M1-07 | [ ] | L | Add the pause menu | `uv run pytest tests/test_menu.py` passes |
```

Owner column: `C` Claude builds, `L` local model builds, `O` you do it (gets `gate:owner`). `[x]` = done.
Then create the labels and issues:

```sh
python3 seed.py --repo <you>/<product> --tasks ~/dev/<product>/TASKS.md --dry-run   # look first
python3 seed.py --repo <you>/<product> --tasks ~/dev/<product>/TASKS.md
gh label create owner:agy --repo <you>/<product>   # only if you use the Antigravity lane (agy_build_lane = true)
```

Add `Depends on: #n` lines to issues that need others first. The product repo needs an `AGENTS.md` with its build
and test commands: every builder, planner and reviewer reads it.

## 8. Install the timers

```sh
cd ~/dev/grayfactory && systemd/install.sh <project>
systemctl --user enable --now grayfactory@<project>.timer grayfactory-supervise@<project>.timer
loginctl enable-linger "$USER"     # keep the timers running when you are logged out
```

The live copy is `~/.grayfactory/factory`. After each change to the factory: `git -C ~/.grayfactory/factory pull`.

## 9. Start one issue and watch it

Move one small issue from `fx:backlog` to `fx:plan` (edit its labels on GitHub). Then:

```sh
tail -f ~/.grayfactory/<project>/review.log       # each pass
python3 ~/dev/grayfactory/ghstatus.py <project>   # snapshot as JSON
```

You should see: plan → plan review → `fx:ready` → `fx:building` → a PR → review → merge → issue closed.
When nothing in an active stage can move, the factory moves the next milestone out of the backlog by itself.

**What you do from then on:** answer issues in `fx:needs-owner` (a comment from you is the answer), approve
`gate:owner` PRs, and read the phone pushes. The supervisor wakes the head model for anything else that is stuck.

## Linear + Cyrus path (Mac)

Only if you want Linear as the tracker. You need, besides steps 1–3:
- A Linear workspace, a bot user to delegate issues to, and [Cyrus](https://github.com/ceedaragents/cyrus) running
  with that workspace (`~/.cyrus/`). The factory reads `~/.cyrus/cyrus.log` and `~/.cyrus/.env`.
- launchd jobs (not in this repo): `review.py` every 120 s, `supervise.py` every 15 min, `report.py` each morning,
  `phone.py` hourly (iPhone builds), and a tunnel for the Linear webhook. Model them on the `systemd/` units.
- Mail.app for mail, Xcode for Swift projects (`bin/xcodebuild` adds a lock).
- No project file is needed: the `FACTORY_*` env vars set the project (`projectcfg.py`).

## When something is wrong

| Sign | Look at |
|---|---|
| Nothing starts | `systemctl --user list-timers`, `review.log`, the issue's labels (`fx:plan`/`fx:ready`, an `owner:*` label) |
| A lane is "down" | log in to that CLI again; for the local model, check the server lists the model id |
| Everything goes to `fx:needs-owner` | `review.log` and the issue's last factory comment say why |
| No phone pushes | `FACTORY_NTFY_TOPIC`, and that the ntfy app subscribes to it |
