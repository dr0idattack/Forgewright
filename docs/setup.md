# Set up your own Forgewright

This guide tells you how to build a copy from zero. First, read [how-it-works.md](how-it-works.md).

**Start with the GitHub backend (`backend = "github"`).** This repo includes everything it needs and runs on
Linux, macOS, or other Unix hosts with Python 3.11+, `git`, and `gh`. The Linear backend (`backend = "linear"`)
adds Cyrus and a webhook tunnel (see "The Linear and Cyrus backend" at the end of this guide).

Your `backend` (`github` or `linear`) and `host` (`linux`, `mac`, or future OSes) are independent settings:
`host` only selects OS-specific helpers (such as `systemd` timers and the `adb` device guard on Linux, or
`launchd`, Mail.app, and Xcode locks on macOS).

You need:

- An always-on host (Linux, macOS, or another Unix machine) with more than 10 GB of free disk. If it has less,
  the factory does not start agents.
- A GitHub repo for the product that the factory will build.

## 1. Install the tools

| Tool | Why you need it | How to check it |
|---|---|---|
| Python 3.11 or later, and `pytest` | It runs the factory (`tomllib`) and its tests. | `python3 -m pytest --version` |
| `git` and `gh` | They clone, make branches, PRs and issues. | `gh auth status` |
| Head & builder CLIs: `claude`, `agy` (Antigravity), `codex`, `opencode`, or `cmd:<command>` | Configurable head model (`head` / `FACTORY_HEAD`), builder lanes, and cross-vendor reviewers. Install the CLIs you plan to use. | `claude -p "say ok"`, `opencode --version`, etc. |
| Optional local model server (llama.cpp or LM Studio) | Runs a local model with an OpenAI-style API for OpenCode (`owner:local`). | `curl localhost:1234/v1/models` |
| Optional scanners: `gitleaks`, `semgrep`, `osv-scanner`, `ruff`, `shellcheck`, `gdlint` | Free checks before the model review. Only gitleaks can stop a PR. | |
| The build and test tools of your product (for example, Godot or `uv`) | The acceptance checks. | |

Log in to each CLI as the user that runs the factory. `gh` must have push and merge rights on the product repo.

## 2. Get the code

```sh
git clone https://github.com/dr0idattack/Forgewright ~/dev/forgewright   # or your fork
cd ~/dev/forgewright && python3 -m pytest -q
```

macOS-only tests (such as the `xcodebuild` lock) skip automatically on non-macOS hosts.

## 3. Set the model names for your subscriptions

The model tiers are in `review.py` (`TIERS`, near the top). Change the names to models that you can use:

- `claude`: `plan`, `exec` and `easy`. The defaults are `opus`, `sonnet` and `haiku`.
- `opencode`: `easy` is the local model. Write it as `<provider>/<model>` (see step 4).
- `codex` and `antigravity`: change these only if you use them.

The provider name of a local model must start with `lmstudio/`, `bonsai/` or `linuxbox/` (`LOCAL_PREFIXES`).
Use `lmstudio`. Then the factory knows that the model is local, and it gives the model a step plan.

## 4. Connect OpenCode to the local model

Write this in `~/.config/opencode/opencode.json`:

```json
{
  "provider": {
    "lmstudio": {
      "npm": "@ai-sdk/openai-compatible",
      "options": { "baseURL": "http://localhost:1234/v1" },
      "models": { "local-model": { "id": "<the id that your server shows at /v1/models>" } }
    }
  }
}
```

To check it, run `opencode run -m lmstudio/local-model "say ok"`. Before each job, the factory checks
`<baseURL>/models`.

## 5. Write the project file

Copy `projects/demoapp.toml.example` to `projects/<project>.toml` (see `projects/demogame.toml` for a game-engine example). Then change these settings:

```toml
repo = "<you>/<product>"
source = "~/.forgewright/<project>/repo"   # the factory's own clone. Do not use your working copy.
home = "~/.forgewright/<project>"          # lock, state, logs and worktrees
backend = "github"                         # "github" or "linear"
host = "linux"                             # "linux", "mac", or another host OS (independent of backend)
key_prefix = "AB"                          # issue keys are AB-12, branches are task/AB-12-...
owner_id = "<your GitHub login>"           # the factory reads your comments as the owner's comments
owner_login = "<your GitHub login>"
bot_id = "factory"
opencode_bin = "~/.local/bin/opencode"
opencode_model = "lmstudio/local-model"
opencode_backup_model = ""                 # optional cloud OpenCode model for owner:local work while the local model is down
dashboard_url = ""                         # optional status page link for popups and the daily report
claude_model = "sonnet"
lane_timeout = "90m"
reviewers = ["claude"]                     # you can add "antigravity" and "codex". With one vendor, it reviews its own builds.
gate_command = ""                          # the main gate for each new main. Empty means no gate.
targeted_tests = "Run the checks in the issue's Acceptance section."
acceptance_default = ["<your test command>"]
display_name = "<Product>"
lessons_file = "docs/lessons.md"           # recommended: turns on the learning loop (daily retro and lessons)
# lessons_holdout = 0.2                   # optional A/B test: this share of issues gets no lessons (0 = off)
# replay_tests = "tests/test_*.py"         # optional replay benchmark: which changed files are hidden tests
# replay_check = "uv run pytest -q {tests}" # and the command that grades them (see "Replay benchmark" below)
# replay_show_tests = true                  # give the builder those tests too (default: hidden)
# replay_hide = ["~/dev/app"]               # more folders a replay builder must not see
# head = "antigravity"                     # optional: "claude", "codex[:model]", "opencode:<model>", "antigravity[:model]", or "cmd:<command>" (head.py; falls back to "claude" if omitted)
# tiers = { claude = { exec = "sonnet", plan = "opus" }, codex = { exec = "gpt-5" } }  # optional: override model names per vendor/tier without editing Python
# vendor_caps = { claude = 2, codex = 2, opencode = 2 }   # optional: override per-vendor concurrency caps
# route_pool = ["codex", "opencode", "claude"]            # optional: override general-work tie-break order
# route_specialists = { design = "claude", sound = "codex" }  # optional: override specialist kind -> vendor routing
# agy_auto_model = true                    # optional: route GitHub Antigravity cards by difficulty (Neon hard/plan/art, Helium easy/med exec)
# auto_route = true                        # optional: route untagged GitHub fx:plan issues with the shared classifier + balancer
# classifier = ""                          # optional: comma-separated classifier chain: decide, gemini-api[:model], agy[:model], haiku, local, keywords (empty = decide,haiku,local,keywords; gemini-api reads GEMINI_API_KEY from env/factory.local.env)
# lane_concurrency = { antigravity = 2, opencode = 2, claude = 1 }  # optional: concurrent build slots per GitHub lane
# promote_idle_lanes = true                # optional: promote unblocked next-milestone cards for idle GitHub lanes
# borrow_from_claude = 10                  # optional: daily cap for idle Antigravity borrowing queued owner:claude cards
# prebuild_plan = true                     # optional: write a step plan before medium/hard Linear builds
# post_gate_testflight = ""                # optional: command to upload TestFlight after a green main gate (4 h cooldown)
```

An env var `FACTORY_<KEY>` can also set each setting. The env var overrides the file.

The factory knows every setting name (`KNOWN` in `projectcfg.py`). If the file has a name it does not know, for example a typo, the factory ignores that line and alerts you once.

## 6. Write your personal settings

Write these in `~/dev/forgewright/factory.local.env`. Git ignores this file. Use one `KEY=VALUE` on each line:

```sh
FACTORY_NTFY_TOPIC=<a long random topic name>   # phone pushes through ntfy.sh. Install the ntfy app and subscribe.
REPORT_EMAIL=<you@example.com>                  # alarm mail and done mail
FACTORY_MAIL_FROM=<a Gmail address>
FACTORY_SMTP_PASSWORD=<a Gmail app password>    # without all three, mail is off (desktop popup only)
```

Name your install in the same file. The code holds no project names. Each name has a placeholder default:

```sh
FACTORY_NAME=<My Factory>                 # the factory's Linear user name
FACTORY_TITLE=<Forgewright>               # status page title and mail sender name
FACTORY_BOT_LOGIN=<myfactory>             # the factory's tracker handle (@myfactory) and branch prefix (myfactory/)
FACTORY_PRIMARY=<Shop>                    # primary project: runs the shared jobs; launchd labels com.<shop>.*
FACTORY_APP=<ShopApp>                     # primary app's Xcode name: ShopApp.xcodeproj, ShopApp/ sources
FACTORY_LOCAL_BOX=<gpubox>                # local-model host: model id gpubox/gpubox-model, reviewer name
FACTORY_TMP_PREFIXES=<shop,shopapp>       # /tmp folders agents leave, cleaned after a day
FACTORY_LINEAR_OWNER_KEYCHAIN=<factory-linear-owner>   # Mac keychain item with the owner's Linear key
FACTORY_SUPERVISE_REPOS=<shopapp:state.json,other:state-other.json>   # mac/supervise.py: repo:state-file per lane
```

A lane whose repo runs tests in its own way sets `FACTORY_TARGETED_TESTS` (or `targeted_tests` in its project file).

## 7. Put the work into GitHub Issues

Write a task board, `TASKS.md`, in the product repo. Put one row for each task under `## ` section headings:

```
| M1-07 | [ ] | L | Add the pause menu | `uv run pytest tests/test_menu.py` passes |
```

The owner column tells who does the task:

- `C`: Claude builds it.
- `L`: the local model builds it.
- `O`: you do it. The issue gets `gate:owner`.

`[x]` shows that the task is done. Then make the labels and the issues:

```sh
python3 seed.py --repo <you>/<product> --tasks ~/dev/<product>/TASKS.md --dry-run   # look at the result first
python3 seed.py --repo <you>/<product> --tasks ~/dev/<product>/TASKS.md
gh label create owner:agy --repo <you>/<product>   # only for the Antigravity lane (agy_build_lane = true)
```

If an issue needs a different issue first, add a `Depends on: #n` line to it.

The product repo must have an `AGENTS.md` file with its build and test commands. All builders, planners and
reviewers read it.

## 8. Install the timers

On Linux (`host = "linux"`), install the included `systemd --user` units:

```sh
cd ~/dev/forgewright && systemd/install.sh <project>
systemctl --user enable --now forgewright@<project>.timer forgewright-supervise@<project>.timer
systemctl --user enable --now forgewright-dash.service   # the dashboard, http://127.0.0.1:3458
loginctl enable-linger "$USER"     # the timers continue to run when you log out
```

On macOS (`host = "mac"`) or other hosts running the GitHub backend, schedule the same three commands with
`launchd` or `cron` (using the `systemd/` units as a model): `review.py` every 2 minutes,
`github/supervise_gh.py` every 15 minutes, and `github/ghdash.py` as a background service.

The live copy is `~/.forgewright/factory`. After each change to the factory, run
`git -C ~/.forgewright/factory pull`.

## 9. Start one issue and monitor it

Find a small issue. On GitHub, change its label from `fx:backlog` to `fx:plan`. Then run:

```sh
tail -f ~/.forgewright/<project>/review.log       # each pass
python3 ~/dev/forgewright/github/ghstatus.py <project>   # the status as JSON
```

Or open the dashboard: `http://127.0.0.1:3458`. If the factory runs on a different computer, connect through SSH
first: `ssh -L 3458:127.0.0.1:3458 <factory computer>`.

The issue moves through these steps: plan, plan review, `fx:ready`, `fx:building`, a PR, review, merge and
closed. When no card in an active stage can move, the factory moves the next milestone out of the backlog.

**Your tasks after this:**

- Answer the issues in `fx:needs-owner`. Use the dashboard inbox, or write a comment on the issue.
- Approve the `gate:owner` PRs (the dashboard has an Approve button).
- Read the phone pushes.

The supervisor starts the head model for all other stuck cards.

## Replay benchmark (optional)

The A/B holdout needs weeks of live issues. The replay benchmark tests a model, a lane or the lessons file on past
issues in one night. Each task is a merged PR that changed code and the tests that `replay_tests` matches. A builder
starts from the commit before the PR with only the issue text (and the PR's tests, with `replay_show_tests = true`: use it
when your issues do not name the functions the tests call). Then the PR's tests are put back and `replay_check`
grades the result. A task is kept only when its check passes at the PR and fails before it, so doing nothing scores 0.

```bash
python3 replay.py suite --count 20                                  # pick and check the tasks (no LLM)
python3 replay.py run --lane opencode --lessons on --until 05:30    # one configuration; run it while the factory sleeps
python3 replay.py run --lane opencode --lessons off --until 05:30
python3 replay.py report                                            # pass rate per configuration
```

Run it with the project's `FACTORY_PROJECT`. It needs Linux with bubblewrap (`bwrap`). Builders work in a private clone
that has no later commits and no remote, and the sandbox hides the factory home, the GitHub login, the keyring and old
sessions. List your other checkouts of the project in `replay_hide`: a builder that finds the merged PR copies it. Results go to `<home>/replay.jsonl`, and a configuration skips the tasks it already ran.

## The Linear and Cyrus backend

Use `backend = "linear"` if you want Linear as the tracker instead of GitHub Issues. You need steps 1 to 3, and also:

- A Linear workspace and a bot user. You give issues to the bot user.
- [Cyrus](https://github.com/ceedaragents/cyrus), connected to that workspace (`~/.cyrus/`). The factory reads
  `~/.cyrus/cyrus.log` and `~/.cyrus/.env`.
- Scheduled jobs (for example `launchd` on macOS or `systemd` on Linux; use the `systemd/` units as a model):
  - `review.py` every 2 minutes.
  - `mac/supervise.py` every 15 minutes.
  - `report.py` each morning.
  - A tunnel for the Linear webhook.
- Optional: an App Store Connect key (`FACTORY_ASC_*`) for `mac/status.py`.

You do not need a project file for Linear projects; `FACTORY_*` env vars can set the project (`projectcfg.py`).

## Host OS helpers (independent of backend)

`host` controls only OS-specific helpers and works with either `backend = "github"` or `backend = "linear"`:

- **macOS (`host = "mac"`):**
  - Mail.app for alarm and daily mail (optional when SMTP is configured in `factory.local.env`).
  - Xcode and Swift locks: `mac/xcodebuild` adds a lock and `mac/swift` lets one long `swift test` run at a time
    at low priority. Link them in front of the real tools:
    `ln -s ~/dev/forgewright/mac/xcodebuild ~/.local/bin/xcodebuild` and
    `ln -s ~/dev/forgewright/mac/swift ~/.local/bin/swift`.
  - Physical-device guard: link `mac/xcrun` the same way so agents never install or run on a real phone.
- **Linux (`host = "linux"`):**
  - `systemd --user` timers and dashboard service in `systemd/`.
  - Physical-device guard for Android: put `linux/` first in `PATH`, also for non-interactive SSH (the top of
    `~/.bashrc`): `export PATH="$HOME/dev/forgewright/linux:$PATH"`. Its `adb` lets device actions through only
    for emulators (`emulator-*`). `FACTORY_PHONE_OK=1` lets your own tools through.

## Troubleshooting

| Problem | What to examine |
|---|---|
| Nothing starts. | Your host timer (`systemctl --user list-timers` on Linux, `launchctl list` on macOS), `review.log`, and the issue labels (`fx:plan` or `fx:ready`, plus an `owner:*` label or `auto_route = true`). |
| A lane is "down". | Log in to that CLI again. For the local model, make sure that the server shows the model id. |
| All issues go to `fx:needs-owner`. | `review.log` and the last factory comment on the issue tell why. |
| You get no phone pushes. | Examine `FACTORY_NTFY_TOPIC`. Make sure that the ntfy app subscribes to it. |
