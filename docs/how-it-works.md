# How Forgewright works

This document tells how the factory works. [setup.md](setup.md) tells how to set it up.
[Forgewright-blueprint.pdf](Forgewright-blueprint.pdf) has the two documents in one file.
[loops.html](loops.html) shows the factory as nested loops, from the owner loop down to the fix rounds inside each pass.

Issues go in. Merged PRs come out. One codebase supports two **backends** (`github` and `linear`) and
multiple **host OSes** (`linux`, `mac`, or other Unix hosts) as independent choices:

| | **GitHub backend** (`backend = "github"`) | **Linear backend** (`backend = "linear"`) |
|---|---|---|
| Tracker | GitHub Issues. The `fx:*` labels show the state. | Linear issues |
| Starts the builders | The factory (`lanes.py`). Each lane runs one job (or up to `lane_concurrency` slots). | Cyrus, when an issue mentions `@factory` (plus side lanes) |
| Typical live copy | `~/.forgewright/factory` | `~/.cyrus/factory` |
| Status page | `github/ghdash.py` (local web page, port 3458) | `mac/status.py` (local web page) |
| Supervisor | `github/supervise_gh.py` | `mac/supervise.py` |

Two independent settings in `projects/<project>.toml` select the backend and the host OS (`FACTORY_PROJECT`
selects the file):

- `backend`: `github` or `linear` (falls back to `linear` if omitted). Controls the issue tracker, how builders
  are launched, the supervisor, and the status page. Any host OS (Linux, macOS, or other hosts with Python 3.11+,
  `git`, and `gh`) can run the GitHub backend.
- `host`: `linux`, `mac`, or future OSes (falls back to `mac` if omitted). Controls only OS-specific helpers
  and scheduling: for example, `launchd`, Mail.app, and `xcodebuild`/`swift`/`xcrun` guards on macOS vs
  `systemd --user` timers and the `adb` physical-device guard on Linux.

## Orchestration

No process runs all the time. A timer starts `review.py` every 2 minutes. One pass does one step for each card.
Then it saves `state.json` and stops.

- **State.** The factory keeps state in three places: the tracker (Linear states or `fx:*` labels), the PR commit
  status (`factory/review`) and `<home>/state*.json` (jobs, fix-round counts and alarms).
- **Builders run in the background.** On Linear, Cyrus runs them (with side lanes for Antigravity and Grok).
  On GitHub, the lanes run them directly (`lanes.py`). A GitHub lane runs one job by default, or up to
  `lane_concurrency` concurrent slots (slot 0 in `st[job]`, overflow slots in `st[f"{job}_extra"]`). The next
  pass finds the result (a PR, a fix push, a refreshed report-only fix, or no commit) and moves the card.
  With `promote_idle_lanes = true`, an idle lane pulls unblocked work from the next milestone; with
  `borrow_from_claude`, an idle Antigravity lane borrows queued `owner:claude` work while Claude is busy.
  On Linear, `prebuild_plan = true` writes a step plan before medium/hard builds, and `post_gate_testflight`
  runs an optional TestFlight upload after a green main gate (4 h cooldown).
- **One pass at a time.** A lock file in `home` stops a second pass for the same project.
- **Reviews run in the background.** A pass starts one review job per lane (`review.py --review-job`) and does
  not wait for it. The job never writes `state.json`: it writes its state changes to `review-job*.json.done`, and
  the next pass merges them. A job past `REVIEW_JOB_LIMIT` (4 h) is stopped and its PR is reviewed again; after
  2 stops on one head the owner decides. `FACTORY_INLINE_REVIEW=1` (env or `factory.local.env`) reviews inside the pass.
- **One process for each project.** Each project has its own timer. Set `secondary = true` in all instances
  but one. This stops the shared jobs (cleanup, mail and archive) in those instances.
- **A supervisor timer** runs every 15 minutes. It examines the passes from the outside (see section 3).
- **The head model** writes plans, checks plans, decides stalled reviews, and supervises. It is model-agnostic
  and configurable via `head` in `projects/<project>.toml` (or `FACTORY_HEAD`): `claude`, `antigravity[:model]`
  (default `gemini-4-neon`), `codex[:model]`, `opencode:<model>`, or `cmd:<command>` (split with `shlex`,
  supporting `{prompt}` and `{mode}`, see `head.py`; falls back to `claude` if `head` is omitted).
  You can also override `tiers`, `vendor_caps`, `route_pool`, and `route_specialists` in `projects/<project>.toml`
  without editing Python.

## Routing

Both backends share pure routing and tier rules in `routing.py` (with `lanes.py` for lane registries/slots and
`prompts.py` for prompt and capability helpers). A model labels each issue, and fixed rules in code select the
builder and model tier. Thus a wrong label sends only one issue to the wrong builder, and the rules are easy to
test.

**Step 1: Label the issue (a model).** The label has a kind (art, sound, writing, design or code) and a difficulty
(easy, medium or hard). `classify_issue` follows the project's `classifier` chain (default `""` ->
`decide,haiku,local,keywords`). Supported entries are `decide` (the local `/decide` endpoint, used when kind
confidence is at least `DECIDE_SURE`, 80%), `gemini-api[:model]` (default `gemini-2.5-flash-lite`, structured JSON
via `GEMINI_API_KEY`), `agy[:model]` (default `gemini-helium`), `haiku` (through the `claude` CLI), `local` (chat
mode), and `keywords` (always-available deterministic fallback).

The factory keeps each label. It labels the issue again only when the title or the description changes.

**Step 2: Select the builder (fixed rules).** `route_agent` uses these rules:

- A tag in the issue (`agent=`, `builder=` or `model=`) or an `owner:*` label on GitHub overrides the rules.
- Design and sound go to Antigravity.
- Writing that is not hard goes to OpenCode.
- All other work goes to the load balancer.

**Step 3: Balance the load and pick the tier (fixed rules).** `balance` spreads general work to the least busy
builder that is up and has quota, preferring Antigravity on ties, then OpenCode, then Codex. Art and hard work
never go to OpenCode. On GitHub, set `auto_route = true` to route untagged `fx:plan` issues through the same
balancer restricted to the project's enabled lanes (otherwise untagged issues default to `owner:local`).

Difficulty selects the model tier (`TIERS` in `review.py`, resolved by `routing.agent_config`):

- **Antigravity:** Helium (`gemini-helium`) for easy and medium execution; Neon (`gemini-4-neon`) for hard
  execution, medium and hard planning, art, and `head.py`. Set `agy_auto_model = true` to use this tier split
  on GitHub Antigravity lanes as well.
- **Claude:** Haiku (easy), Sonnet (medium execution and review), Opus (hard, planning, arbiter and red main).
- **OpenCode:** local model for easy/planned work, with optional `opencode_backup_model` when the local server is down.

`router_eval.py` measures the accuracy of each label step on a fixed set of issues.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart LR
    I[New issue] --> T{Tag or owner label?}
    T -- yes --> TB[The builder<br/>from the tag/label]
    T -- no --> L[Label: kind and difficulty<br/>decide, Haiku, local chat<br/>or keywords]
    L --> K{Kind?}
    K -- design, sound --> A[Antigravity]
    K -- writing, not hard --> O[OpenCode]
    K -- all other --> BAL[balance: least busy up builder<br/>Antigravity -> OpenCode -> Codex]
    TB --> TR[Difficulty selects<br/>the model tier]
    A --> TR
    O --> TR
    BAL --> TR
```

## Dashboard (GitHub backend)

`github/ghdash.py` shows one local web page at `http://127.0.0.1:3458`. It shows all GitHub-backend projects. The page
refreshes every 20 seconds, but not while you write in a text box.

![The dashboard](img/dashboard.png)

The page has these parts:

- **Inbox.** All items that wait for you: PRs with `needs-owner`, and issues in `fx:needs-owner` or `fx:blocked`.
  Each item shows the reason from the factory, and the images or sounds to examine.
- **Lanes.** The job in each lane, its model, its time and the end of its log. When `lane_concurrency` is
  greater than 1, `github/ghstatus.py` also lists overflow slots (`Name #2`, etc.) from `st[f"{job}_extra"]`.
- **Stages.** The number of issues in each `fx:*` stage, and the active issues.
- **Open PRs** and **Recently closed**, with the review result.
- **Models.** Which model does which job, and which builders are down.
- **Learning.** The review fail rate for this week and last week, and the lessons file.
- **Log.** The end of `review.log`.

The inbox buttons change GitHub:

| Button | What it does |
|---|---|
| Approve | Writes `approved` on the issue. The factory merges the PR on the next pass. |
| Reject the PR | Closes the PR. The issue goes back to `fx:plan` with your reason. |
| Send the answer | Adds your answer to the issue body, releases `owner:human` and title playtest holds, applies explicit builder/model hints (such as `owner:agy` + `[model=gemini-4-neon]`), and moves the issue back to `fx:plan`. |
| Send change notes | On an owner gate: files a new issue with your notes. The gate comes back after that merge. |

`github/ghstatus.py` collects the data. It reads the state file, the log, the host timer (when `systemd` is
present) and GitHub (60 s cache). `ghdash.py` only shows the data and sends the button actions.

Security: the server listens on `127.0.0.1` only. It accepts only the host names `127.0.0.1` and `localhost`.
Each button sends a secret token that the server makes when it starts. Thus a different web page cannot use
the buttons.

## Learning from failed reviews (both backends)

Set `lessons_file` in the project file (for example `docs/lessons.md`). Then the factory learns from its
failed reviews on both GitHub (`github/supervise_gh.py`) and Linear (`mac/supervise.py`):

1. **Record.** Each review verdict (pass or fail, with reviewer and builder) goes into the state file. The
   factory keeps 4 weeks and shows 7-day reviewer/builder pass rates (`Health 7d` on `mac/status.py`, daily retro
   summary).
2. **Retro.** One time each day, the supervisor (`github/supervise_gh.py` or `mac/supervise.py`) starts the head
   model. It reads the failed reviews, the plan-review notes and the cards that moved to a stronger builder. It
   also gets the review fail rate for this week and last week.
3. **Lessons.** A cause that comes back on 2 or more cards, or costs 3 or more review rounds, becomes a lesson.
   The retro writes it in the lessons file, in one of 4 sections: for card writers, planners, builders or
   reviewers. It removes lessons that did not come back in 30 days.
4. **Use.** Each role gets only its own sections:

   | Role | Gets the sections |
   |---|---|
   | Planner and plan checker | For planners, For builders |
   | Builder | For builders |
   | Reviewer | For reviewers |

5. **Code.** When a lesson is better as a check in code, the retro patches the factory (test first) or files
   a card for the product.
6. **Measure.** If the fail rate did not go down, the retro makes the lessons sharper. The dashboard shows the
   same fail rate.
7. **Score each version (A/B test).** Each verdict also keeps the version of the lessons file (its git hash).
   An issue counts under the version that was live at its first review. For each version the factory shows:
   issues, the share that passed the first review, and the average review rounds until the pass. When the
   newest and the version before each have 5 finished issues, it compares them. If the newest is worse, the
   retro must revert that lessons change. Tests in `tests/test_learning.py` (ScoreMath) check the math against
   a hand-worked case and a second, plain implementation on random data.
8. **Fixed and broken kinds.** Each failed review also keeps its fail kinds: tests, ui, sound, security, docs,
   build, pre-check or other. Fixed words in the blocker and major findings give the kind, so no model runs.
   For each kind, the factory compares its share of reviews under the newest lessons version with the version
   before. A rise of 10 points or more (with at least 3 fails) is "broken"; a drop like that is "fixed". The
   retro removes or narrows the lesson behind each broken kind, and keeps the lessons behind fixed kinds.
   This is the reflection step of AutoSaddler (Microsoft research), without the cost of replays.
9. **Cost.** Each builder and reviewer run keeps its agent time, and its tokens when the tool prints them
   (Codex prints "tokens used"; JSON logs give `input_tokens` and `output_tokens`). Each lessons version shows
   agent minutes and tokens per finished issue. More passes for 25% more agent time is "costly", not
   "better"; the same passes for 20% less time is "better". This idea is from HarnessMM (success and cost
   together).
10. **Holdout (true A/B test).** Step 7 compares versions one after the other, so a new model or a different
   card mix in the same days also changes the score. Set `lessons_holdout = 0.2` in the project file to
   measure the lessons themselves. Then 20% of issues get no planner or builder lessons. A hash of the issue key
   picks the arm, so an issue stays in its arm on every run. Reviewers keep their lessons in both arms, so both
   arms are judged the same way. Each review records the arm. The retro and the status page compare the arms
   over the same days, models and queue. An issue that has not passed yet counts too. The factory gives the
   difference in first-review pass rate, with a 95% range. When the range is above 0, the lessons help. When
   it is below 0, they hurt, and the retro must cut or rewrite them. Each arm needs 30 reviewed issues first.
   Holdout reviews never score a lessons version (step 7) or a fail kind (step 8). The default is 0 (off).

## 1. One pass (`review.py main()`)



```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart TD
    T[Timer: host scheduler, every 2 min<br/>systemd, launchd, or cron] --> L{Is the lock free?}
    L -- no --> X[Stop]
    L -- yes --> C[Clean up worktrees and held mail]
    C --> I[Read the open PRs and issues]
    I --> B{Which backend?}
    B -- linear --> D[dispatch: send each issue to a builder.<br/>Cyrus starts the session.]
    B -- github --> P[promote_backlog, then plan_github.<br/>The head model writes a plan. A second call checks it.]
    D --> S[Side lanes: run_side]
    P --> S
    S --> O[Read the owner comments]
    O --> G[Run the main gate on a new main]
    G --> R[Collect the ended review job.<br/>Start one job for a new PR head.]
    R --> M[Merge the PRs that passed review]
    M --> H[Heal and look for stalls]
    H --> W[Write state.json. End the pass.]
```

## 2. The life of one issue

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart TD
    A[Issue in<br/>Linear or GitHub] --> PL[Plan<br/>GitHub: the head model writes a plan.<br/>A second call approves or changes it.]
    PL --> RT[Route<br/>by kind, difficulty and quota]
    RT --> BU[Build<br/>Claude, Codex, OpenCode local<br/>or Antigravity]
    BU --> PR[The builder opens a PR]
    PR --> SC[Free scanners<br/>gitleaks can stop the PR.<br/>The others only add notes.]
    SC --> RV[Review<br/>by a different vendor than the builder]
    RV -- pass --> MG[Merge when main is green]
    RV -- fail --> FX[Fix round<br/>by the same builder]
    FX --> RV
    FX -- no progress --> AR[Arbiter: the head model, read-only.<br/>Merge and file follow-ups, or send back.]
    AR --> MG
    AR --> FX
    MG --> GT[Main gate on the new main]
    GT -- red --> RED[Urgent issue for a builder:<br/>main is red]
    GT -- green --> OK[Done. Close the red-main issue.]
    PR -. local build fails .-> RP[Make a smaller plan.<br/>Then send to a stronger model.]
    RP --> BU
```

GitHub label states: `fx:backlog` → `fx:plan` → `fx:plan-review` → `fx:ready` → `fx:building` → `fx:review` →
`fx:merged`. Other states: `fx:needs-owner`, `fx:blocked` and `fx:paused`. The factory never merges an issue
with `gate:owner` by itself. A clean 0-commit fix round with a fresh `BEGIN PR REPORT` / `END PR REPORT` refreshes
the PR body and factory checks once per head SHA and re-queues review (`report_only_fix_ready`). Follow-up issues
extract `--` test flags into `## Acceptance`. A merged `Refs` or `BLOCKED` PR moves its issue to `fx:needs-owner`
(without `owner:human`) so `github/supervise_gh.py` evaluates it on the next 15-minute pass and clears resolved
problem keys once fixed.

## 3. Nothing stays stuck

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart TD
    ST[Supervisor timer<br/>every 15 min] --> CK[mac/supervise.py or github/supervise_gh.py<br/>Script checks. No model tokens.]
    CK -- all cards move --> Q[Do nothing]
    CK -- a card is stuck --> CL[Start a new head-model<br/>session to repair it]
    CK -- the owner must act --> PH[phone_push.py<br/>sends an ntfy push to the owner]
    RL[review.py heal] --> FIX[Restart stalled sessions.<br/>Retry a model error one time.<br/>Restart dead fix rounds.]
    RL --> AL[Alarm: mail, popup and phone push]
```

Other jobs:

- `report.py` sends a daily mail.
- `mac/cost.py` shows the Claude cost for each Linear issue.
- `seed.py` makes labels and issues from a task board.
- `pr_lint.py` checks the PR rules, including hidden scratch directories (`.bench*`, `.baseline*`, `.worktree*`,
  `.tmp*`, `.godot*`, capped at 10 lines).
- `stop_lint.py` is a Claude Code Stop hook: a Claude builder with a ready PR cannot finish while `pr_lint.py` has
  findings (3 times at most). Add it once, under `hooks.Stop` in `~/.claude/settings.json`:
  `{"hooks": [{"type": "command", "command": "python3 ~/.forgewright/factory/stop_lint.py", "timeout": 120}]}`
  (or `~/.cyrus/factory/stop_lint.py` for Cyrus installs).
- `router_eval.py` checks the routing.
- `bench/` compares models.

## Prerequisites and setup

See [setup.md](setup.md).
