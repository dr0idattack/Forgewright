# Set up your own Forgewright

This guide tells you how to build a copy from zero. First, read [how-it-works.md](how-it-works.md).

**Use the GitHub path.** This repo has all the parts for it: GitHub Issues, a Linux computer and `systemd`. The
Linear path also needs Cyrus and launchd jobs. These are not in this repo (see the end of this guide).

You need:

- A Linux computer that is always on. It must have more than 10 GB of free disk. If it has less, the factory
  does not start agents.
- A GitHub repo for the product that the factory will build.

## 1. Install the tools

| Tool | Why you need it | How to check it |
|---|---|---|
| Python 3.11 or later, and `pytest` | It runs the factory (`tomllib`) and its tests. | `python3 -m pytest --version` |
| `git` and `gh` | They clone, make branches, PRs and issues. | `gh auth status` |
| `claude` (Claude Code CLI) | The head model, the Claude builder lane and the reviewer. | `claude -p "say ok"` |
| `opencode` | The builder lane for the local model. | `opencode --version` |
| A local model server (llama.cpp or LM Studio) | It runs the local model with an OpenAI-style API. | `curl localhost:1234/v1/models` |
| Optional: `codex` and `agy` (Antigravity) | More builders and reviewers from other vendors. | |
| Optional scanners: `gitleaks`, `semgrep`, `osv-scanner`, `ruff`, `shellcheck`, `gdlint` | Free checks before the model review. Only gitleaks can stop a PR. | |
| The build and test tools of your product (for example, Godot or `uv`) | The acceptance checks. | |

Log in to each CLI as the user that runs the factory. `gh` must have push and merge rights on the product repo.

## 2. Get the code

```sh
git clone https://github.com/dr0idattack/Forgewright ~/dev/forgewright   # or your fork
cd ~/dev/forgewright && python3 -m pytest -q
```

On Linux, some tests fail. They need the Mac (the xcodebuild lock) or a local opencode configuration.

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
backend = "github"
host = "linux"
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
# head = "antigravity"                     # optional: "claude", "codex[:model]", "opencode:<model>", "antigravity[:model]", or "cmd:<command>" (head.py)
# tiers = { claude = { exec = "sonnet", plan = "opus" }, codex = { exec = "gpt-5" } }  # optional: override model names per vendor/tier without editing Python
# vendor_caps = { claude = 2, codex = 2, opencode = 2 }   # optional: override per-vendor concurrency caps
# route_pool = ["codex", "opencode", "claude"]            # optional: override general-work tie-break order
# route_specialists = { design = "claude", sound = "codex" }  # optional: override specialist kind -> vendor routing
# agy_auto_model = true                    # optional: route GitHub Antigravity cards by difficulty (Neon hard/plan/art, Helium easy/med exec)
# auto_route = true                        # optional: route untagged GitHub fx:plan issues with the shared classifier + balancer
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

```sh
cd ~/dev/forgewright && systemd/install.sh <project>
systemctl --user enable --now forgewright@<project>.timer forgewright-supervise@<project>.timer
systemctl --user enable --now forgewright-dash.service   # the dashboard, http://127.0.0.1:3458
loginctl enable-linger "$USER"     # the timers continue to run when you log out
```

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

## The Linear and Cyrus path (Mac)

Use this path only if you want Linear as the tracker. You need steps 1 to 3, and also:

- A Linear workspace and a bot user. You give issues to the bot user.
- [Cyrus](https://github.com/ceedaragents/cyrus), connected to that workspace (`~/.cyrus/`). The factory reads
  `~/.cyrus/cyrus.log` and `~/.cyrus/.env`.
- launchd jobs. These are not in this repo. Use the `systemd/` units as a model:
  - `review.py` every 2 minutes.
  - `mac/supervise.py` every 15 minutes.
  - `report.py` each morning.
  - A tunnel for the Linear webhook.
- Mail.app for mail.
- Xcode for Swift projects. `mac/xcodebuild` adds a lock. Link it in front of the real one:
  `ln -s ~/dev/forgewright/mac/xcodebuild ~/.local/bin/xcodebuild`.
  `mac/swift` lets one long `swift test` run at a time, at low priority. Link it in the same way:
  `ln -s ~/dev/forgewright/mac/swift ~/.local/bin/swift`.
- Physical devices: agents never install or run on a real phone. On the Mac, link `mac/xcrun` the same way.
  On a Linux host with the Android SDK, put `linux/` first in PATH, also for non-interactive SSH
  (the top of `~/.bashrc`): `export PATH="$HOME/dev/forgewright/linux:$PATH"`. Its `adb` lets device actions
  through only for emulators (`emulator-*`). `FACTORY_PHONE_OK=1` lets your own tools through.
- Optional: an App Store Connect key (`FACTORY_ASC_*`) for the status page.

You do not need a project file. The `FACTORY_*` env vars set the project (`projectcfg.py`).

## Troubleshooting

| Problem | What to examine |
|---|---|
| Nothing starts. | `systemctl --user list-timers`, `review.log` and the labels of the issue (`fx:plan` or `fx:ready`, an `owner:*` label). |
| A lane is "down". | Log in to that CLI again. For the local model, make sure that the server shows the model id. |
| All issues go to `fx:needs-owner`. | `review.log` and the last factory comment on the issue tell why. |
| You get no phone pushes. | Examine `FACTORY_NTFY_TOPIC`. Make sure that the ntfy app subscribes to it. |
